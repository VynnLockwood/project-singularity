"""Approve as a background job: one apply per change, real stages, and the file is parsed before the load."""
import json

import pytest
from django.test import Client

from accounts.models import Role, User
from approvals import service as approvals
from approvals.models import Change
from runner import service as runner
from runner.models import Job
from schema import executor
from scripts import jobs as script_jobs, rowsource, storage, validate as validate_mod
from tests.bigdump import PROBE

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master", "script_dir")]


@pytest.fixture
def script_dir(settings, tmp_path):
    settings.SCRIPT_DIR = str(tmp_path / "scripts")


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "_spawn", lambda job_id: calls.append(job_id))
    monkeypatch.setattr(script_jobs, "_spawn", lambda *a, **k: None)
    return calls


@pytest.fixture
def boss():
    return User.objects.create(username="boss@x.io", email="boss@x.io", role=Role.ADMIN)


@pytest.fixture
def pending(spawned, boss):
    """A script change waiting for approval."""
    s = storage.save(boss, "p.sql", PROBE.encode())
    assert validate_mod.validate(s, None, "master")["ok"]
    script_jobs.start_submit(boss, s.pk, "")
    script_jobs.run_submit(s.pk)
    s.refresh_from_db()
    return Change.objects.get(pk=s.change_id)


def post(user, change, action="approve", async_=True):
    c = Client()
    c.force_login(user)
    return c.post(f"/api/changes/{change.pk}/{action}" + ("?async=1" if async_ else ""), "{}",
                  content_type="application/json")


def test_two_async_approves_make_one_job_and_one_apply(pending, boss, spawned):
    a, b = post(boss, pending), post(boss, pending)
    assert a.status_code == b.status_code == 202 and a.json()["id"] == b.json()["id"]
    assert Job.objects.count() == 1 and len(spawned) == 1
    runner.run(a.json()["id"])
    pending.refresh_from_db()
    job = Job.objects.get()
    assert pending.status == Change.Status.APPLIED and job.state == "done" and job.result["status"] == "applied"


def test_the_stages_come_in_order_and_loading_ends_at_its_total(pending, boss, spawned, monkeypatch):
    phases, real = [], runner._write
    monkeypatch.setattr(runner, "_write", lambda i, d: (phases.append(d["phase"]), real(i, d)))
    runner.run(post(boss, pending).json()["id"])
    assert list(dict.fromkeys(phases)) == ["backup", "reading", "parsing", "loading"]
    job = Job.objects.get()
    assert job.phase == "loading" and job.total and job.done == job.total
    assert any(a["text"].startswith("Loaded ") for a in job.activity)


def test_the_file_is_parsed_before_the_load_connection_opens(pending, boss, spawned, monkeypatch):
    order = []
    real_parse, real_conn = rowsource.parse_script, executor.rw_connection
    monkeypatch.setattr(rowsource, "parse_script", lambda *a, **k: (order.append("parse"), real_parse(*a, **k))[1])
    monkeypatch.setattr(executor, "rw_connection", lambda *a, **k: (order.append("connect"), real_conn(*a, **k))[1])
    runner.run(post(boss, pending).json()["id"])
    assert order and order[0] == "parse" and "connect" in order and order.index("parse") < order.index("connect")


def test_reject_and_a_second_approve_are_refused_while_it_runs(pending, boss, spawned):
    post(boss, pending)
    r = post(boss, pending, "reject")
    assert r.status_code == 409 and "being approved" in r.json()["error"]
    with pytest.raises(approvals.ChangeError, match="being approved"):
        approvals.approve(boss, pending.pk)
    pending.refresh_from_db()
    assert pending.status == Change.Status.PENDING


def test_a_job_that_died_leaves_the_change_pending_and_can_start_again(pending, boss, spawned):
    from datetime import timedelta

    from django.utils import timezone
    first = post(boss, pending).json()["id"]
    Job.objects.filter(pk=first).update(heartbeat=timezone.now() - timedelta(minutes=3))
    again = post(boss, pending)
    assert again.status_code == 202 and again.json()["id"] != first
    pending.refresh_from_db()
    assert pending.status == Change.Status.PENDING


def test_a_refusal_comes_back_in_the_request(pending, spawned):
    viewer = User.objects.create(username="v@x.io", email="v@x.io", role=Role.VIEWER)
    r = post(viewer, pending)
    assert r.status_code == 403 and not spawned and Job.objects.count() == 0
    pending.status = Change.Status.APPLIED
    pending.save()
    boss = User.objects.get(username="boss@x.io")
    r = post(boss, pending)
    assert r.status_code == 409 and "not pending" in r.json()["error"] and Job.objects.count() == 0
