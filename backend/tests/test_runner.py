"""The shared runner for long actions: one live job per target, real progress, stale and queue handling."""
import time
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from accounts.models import Role, User
from runner import registry, service
from runner.models import Job

pytestmark = pytest.mark.django_db


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_spawn", lambda job_id: calls.append(job_id))
    return calls


@pytest.fixture
def kind():
    seen = {"checked": [], "ran": []}

    def check(user, target, args):
        if args.get("refuse"):
            raise service.Refused("not allowed")
        seen["checked"].append(target)

    def run(job, track):
        seen["ran"].append(job.pk)
        track.stage("loading", total=3)
        for n in (1, 2, 3):
            track.advance(n, "person")
        track.log("Loaded person: 3 rows")
        if job.args.get("boom"):
            raise RuntimeError("database said no")
        return {"rows": 3}

    registry.register("test", check, run)
    yield seen
    registry.unregister("test")


@pytest.fixture
def ed():
    return User.objects.create(username="ed@x.io", email="ed@x.io", role=Role.EDITOR)


def test_two_starts_for_one_target_make_one_job_and_one_process(spawned, kind, ed):
    a = service.start(ed, "test", "change:1")
    b = service.start(ed, "test", "change:1")
    assert a.pk == b.pk and Job.objects.count() == 1 and spawned == [a.pk]
    assert a.state == "running"


def test_run_records_progress_and_ends_done_with_a_result(spawned, kind, ed):
    j = service.start(ed, "test", "change:1")
    service.run(j.pk)
    j.refresh_from_db()
    assert j.state == "done" and j.result == {"rows": 3} and j.finished_at
    assert (j.phase, j.done, j.total, j.item) == ("loading", 3, 3, "person")
    assert [a["text"] for a in j.activity] == ["Loaded person: 3 rows"]
    assert service.start(ed, "test", "change:1").pk != j.pk   # a finished job does not block a new one


def test_an_error_ends_the_job_failed_with_a_short_message(spawned, kind, ed):
    j = service.start(ed, "test", "change:2", boom=True)
    service.run(j.pk)
    j.refresh_from_db()
    assert j.state == "failed" and j.error == "database said no"


def test_a_refused_check_raises_in_the_request_and_creates_nothing(spawned, kind, ed):
    with pytest.raises(service.Refused, match="not allowed"):
        service.start(ed, "test", "change:3", refuse=True)
    assert Job.objects.count() == 0 and not spawned


def test_a_job_without_a_heartbeat_reads_as_failed_and_can_start_again(spawned, kind, ed):
    j = service.start(ed, "test", "change:4")
    Job.objects.filter(pk=j.pk).update(heartbeat=timezone.now() - timedelta(minutes=3))
    assert service.view(Job.objects.get(pk=j.pk))["state"] == "failed"
    assert service.start(ed, "test", "change:4").pk != j.pk and len(spawned) == 2


def test_one_failed_heartbeat_does_not_end_the_beating(monkeypatch):
    beats = []

    def beat(job_id):
        beats.append(1)
        if len(beats) == 1:
            raise RuntimeError("connection lost")
    monkeypatch.setattr(service, "_beat", beat)
    monkeypatch.setattr(service.connection, "close", lambda: None)
    with service._beating(1, 0.01):
        time.sleep(0.2)
    assert len(beats) > 2


def test_only_three_run_at_once_and_a_finished_one_starts_the_next(spawned, kind, ed):
    jobs = [service.start(ed, "test", f"change:{n}") for n in range(10, 14)]
    assert [j.state for j in jobs] == ["running"] * 3 + ["queued"] and spawned == [j.pk for j in jobs[:3]]
    service.run(jobs[0].pk)
    assert spawned[-1] == jobs[3].pk and Job.objects.get(pk=jobs[3].pk).state == "running"


def test_the_api_shows_a_job_to_its_user_and_approvers_only(spawned, kind, ed):
    j = service.start(ed, "test", "change:5")
    service.run(j.pk)
    other = User.objects.create(username="o@x.io", email="o@x.io", role=Role.EDITOR)
    boss = User.objects.create(username="b@x.io", email="b@x.io", role=Role.APPROVER)
    for user, code in ((ed, 200), (boss, 200), (other, 404)):
        c = Client()
        c.force_login(user)
        assert c.get(f"/api/jobs/{j.pk}").status_code == code
    c = Client()
    c.force_login(ed)
    body = c.get(f"/api/jobs/{j.pk}").json()
    assert (body["state"], body["phase"], body["done"], body["total"], body["result"]) == ("done", "loading", 3, 3, {"rows": 3})
    assert [x["id"] for x in c.get("/api/jobs?target=change:5").json()["jobs"]] == [j.pk]


def test_live_lists_only_jobs_that_run_or_wait(spawned, kind, ed):
    done = service.start(ed, "test", "change:1")
    service.run(done.pk)
    running = service.start(ed, "test", "change:2")
    stale = service.start(ed, "test", "change:3")
    Job.objects.filter(pk=stale.pk).update(heartbeat=timezone.now() - timedelta(minutes=5))
    c = Client()
    c.force_login(ed)
    ids = [x["id"] for x in c.get("/api/jobs?live=1").json()["jobs"]]
    assert ids == [running.pk]


@pytest.mark.django_db(transaction=True, databases=["default", "progress"])
def test_progress_is_visible_from_outside_while_a_transaction_is_still_open(monkeypatch, ed):
    """An approve runs in one long transaction: its progress must not wait for that transaction to end."""
    from django.db import connection, connections, transaction
    monkeypatch.setattr(service, "PROGRESS_DB", "progress")
    seen = {}

    def run(job, track):
        with transaction.atomic():
            track.stage("loading", total=3)
            track.advance(3, "person")
            seen["from_outside"] = Job.objects.using("progress").values_list("phase", "done").get(pk=job.pk)
        return {}

    monkeypatch.setattr(service, "_spawn", lambda job_id: None)
    registry.register("held", lambda u, t, a: None, run)
    try:
        j = service.start(ed, "held", "change:1")
        service.run(j.pk)
    finally:
        registry.unregister("held")
        connections["progress"].close()
    assert seen["from_outside"] == ("loading", 3)


def test_a_failed_heartbeat_closes_the_progress_connection_not_the_default_one(monkeypatch):
    closed = []

    class Conn:
        def __init__(self, name): self.name = name
        def close(self): closed.append(self.name)

    monkeypatch.setattr(service, "connections", {"progress": Conn("progress")})
    monkeypatch.setattr(service, "PROGRESS_DB", "progress")
    monkeypatch.setattr(service, "connection", Conn("default"))
    n = []
    monkeypatch.setattr(service, "_beat", lambda job_id: (n.append(1), 1 / 0)[1] if len(n) == 0 else None)
    with service._beating(1, 0.01):
        time.sleep(0.15)
    assert "default" not in closed and closed.count("progress") >= 2   # after the failure and when the beating ends


def test_a_queued_job_starts_when_the_running_ones_are_all_dead(spawned, kind, ed):
    old = timezone.now() - timedelta(seconds=600)
    for n in range(service.MAX_RUNNING):
        Job.objects.create(kind="test", target=f"change:{n + 10}", user=ed, state="running", heartbeat=old)
    waiting = Job.objects.create(kind="test", target="change:50", user=ed, state="queued")
    fresh = service.start(ed, "test", "change:60")
    waiting.refresh_from_db()
    assert waiting.state == "running" and spawned[0] == waiting.pk   # oldest waiter first
    assert fresh.pk != waiting.pk


def test_an_editor_sees_the_scan_another_editor_started(ed):
    other = User.objects.create(username="b@x.io", email="b@x.io", role=Role.EDITOR)
    scan = Job.objects.create(kind="dup_scan", target="scan:master.t", user=other, state="running", heartbeat=timezone.now())
    approve = Job.objects.create(kind="approve", target="change:1", user=other, state="running", heartbeat=timezone.now())
    assert service.can_see(ed, scan) and not service.can_see(ed, approve)
    c = Client(); c.force_login(ed)
    got = [j["id"] for j in c.get("/api/jobs?live=1").json()["jobs"]]
    assert scan.pk in got and approve.pk not in got
