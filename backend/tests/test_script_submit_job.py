"""Submit as a background job: no request waits for it, and one script never makes two changes."""
import json
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from accounts.models import Role, User
from approvals.models import Change
from scripts import jobs, service, storage, validate as validate_mod
from scripts.models import Script
from tests.bigdump import PROBE

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master", "script_dir")]


@pytest.fixture
def script_dir(settings, tmp_path):
    settings.SCRIPT_DIR = str(tmp_path / "scripts")


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs.subprocess, "Popen", lambda argv, **kw: calls.append(argv))
    return calls


def validated(n="ed"):
    u = User.objects.get_or_create(username=f"{n}@x.io", defaults={"email": f"{n}@x.io", "role": Role.EDITOR})[0]
    s = storage.save(u, "p.sql", PROBE.encode())
    assert validate_mod.validate(s, None, "master")["ok"]
    s.refresh_from_db()
    return u, s


def fresh(s):
    return Script.objects.get(pk=s.pk)


def test_two_starts_spawn_one_process(spawned):
    u, s = validated()
    assert jobs.start_submit(u, s.pk, "note") == {"state": "running"}
    assert jobs.start_submit(u, s.pk, "note") == {"state": "running"}
    assert [a[1:4] for a in spawned] == [["manage.py", "submit_script_job", str(s.pk)]]
    r = fresh(s).report
    assert r["ok"]
    assert r["submit"]["state"] == "running" and r["submit"]["phase"] == "queued"


def test_running_the_job_twice_makes_one_change_and_records_the_stages(spawned, monkeypatch):
    u, s = validated()
    writes = []
    real = jobs._write
    monkeypatch.setattr(jobs, "_write", lambda i, key, d: (writes.append((key, d["phase"])), real(i, key, d)))
    jobs.start_submit(u, s.pk, "my note")
    call_command("submit_script_job", s.pk)
    call_command("submit_script_job", s.pk)
    s = fresh(s)
    assert s.status == "submitted" and Change.objects.count() == 1 and s.change.prompt == "my note"
    assert s.report["submit"]["state"] == "done" and s.report["ok"]
    assert list(dict.fromkeys(p for _, p in writes)) == ["reading", "parsing", "checking", "proposing"]
    assert {k for k, _ in writes} == {"submit"}
    assert jobs.start_submit(u, s.pk, "") == {"change_id": s.change_id}


def test_a_check_is_refused_while_a_submit_runs(spawned):
    u, s = validated()
    jobs.start_submit(u, s.pk, "")
    with pytest.raises(jobs.Busy, match="submitted"):
        jobs.start(u, s.pk, None, "master")


def test_running_submits_count_toward_the_limit(spawned):
    u = None
    for _ in range(jobs.MAX_RUNNING):
        u, s = validated()
        jobs.start_submit(u, s.pk, "")
    u, s = validated()
    with pytest.raises(jobs.Busy, match="other"):
        jobs.start_submit(u, s.pk, "")


def test_a_mapping_changed_while_building_fails_and_leaves_the_script_validated(spawned, monkeypatch):
    u, s = validated()
    jobs.start_submit(u, s.pk, "")
    real = service._bound_ops

    def meanwhile(script, track):
        ops = real(script, track)
        Script.objects.filter(pk=script.pk).update(mapping={"tables": {}})
        return ops
    monkeypatch.setattr(service, "_bound_ops", meanwhile)
    jobs.run_submit(s.pk)
    s = fresh(s)
    assert s.status == "validated" and Change.objects.count() == 0
    assert s.report["submit"]["state"] == "failed" and "changed" in s.report["submit"]["message"]


def test_a_stale_submit_reads_as_failed_and_can_start_again(spawned):
    u, s = validated()
    jobs.start_submit(u, s.pk, "")
    r = fresh(s).report
    r["submit"]["heartbeat"] = (timezone.now() - timedelta(minutes=3)).isoformat()
    Script.objects.filter(pk=s.pk).update(report=r)
    c = Client()
    c.force_login(u)
    assert c.get(f"/api/scripts/{s.pk}").json()["report"]["submit"]["state"] == "failed"
    assert jobs.start_submit(u, s.pk, "") == {"state": "running"}
    assert len(spawned) == 2


def test_the_api(spawned):
    u, s = validated()
    c = Client()
    c.force_login(u)
    url = f"/api/scripts/{s.pk}/submit?async=1"
    r = c.post(url, json.dumps({"note": "n"}), content_type="application/json")
    assert (r.status_code, r.json()) == (202, {"state": "running"})
    jobs.run_submit(s.pk)
    r = c.post(url, "{}", content_type="application/json")
    assert (r.status_code, r.json()) == (200, {"change_id": fresh(s).change_id})


def test_the_api_refuses_an_unchecked_script_at_once(spawned):
    u = User.objects.create(username="e2@x.io", email="e2@x.io", role=Role.EDITOR)
    s = storage.save(u, "p.sql", PROBE.encode())
    c = Client()
    c.force_login(u)
    r = c.post(f"/api/scripts/{s.pk}/submit?async=1", "{}", content_type="application/json")
    assert r.status_code == 409 and "not validated" in r.json()["error"] and not spawned


def test_a_check_that_ends_after_the_submit_does_not_reopen_the_script(spawned):
    u, s = validated()
    loaded_before = fresh(s)                       # a check that started before the submit
    jobs.start_submit(u, s.pk, "")
    jobs.run_submit(s.pk)
    validate_mod.validate(loaded_before, None, "master")
    s = fresh(s)
    assert s.status == "submitted" and s.report["submit"]["state"] == "done" and Change.objects.count() == 1


def test_a_background_check_that_ends_late_leaves_a_submitted_script_alone(spawned, monkeypatch):
    u, s = validated()
    jobs.start(u, s.pk, None, "master")

    def late(script, *a, **k):
        Script.objects.filter(pk=script.pk).update(status="submitted", report={"submit": {"state": "done"}})
        return {"ok": True}
    monkeypatch.setattr(validate_mod, "validate", late)
    jobs.run(s.pk)
    assert fresh(s).report == {"submit": {"state": "done"}}


def test_the_waiting_check_is_refused_while_a_submit_runs(spawned):
    u, s = validated()
    jobs.start_submit(u, s.pk, "")
    with pytest.raises(storage.ScriptError, match="submitted"):
        service.validate(u, s.pk, None, "master")


def test_one_failed_heartbeat_does_not_end_the_beating(monkeypatch):
    import time
    beats = []

    def beat(script_id, key=None):
        beats.append(1)
        if len(beats) == 1:
            raise RuntimeError("connection lost")
    monkeypatch.setattr(jobs, "_beat", beat)
    monkeypatch.setattr(jobs.connection, "close", lambda: None)
    with jobs._beating(1, 0.01):
        time.sleep(0.2)
    assert len(beats) > 2
