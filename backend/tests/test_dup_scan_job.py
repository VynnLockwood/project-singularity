"""Duplicate scan as a background job: one per table, real stages, the same result as the sync scan."""
import json

import pytest
from django.test import Client

from accounts.models import Role, User
from audit.models import AuditLog
from duplicates import service as dup
from duplicates.models import DuplicateGroup
from runner import service as runner
from runner.models import Job
from .test_duplicates import approver, data, member_sets  # noqa: F401  (fixtures)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master")]


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "_spawn", lambda job_id: calls.append(job_id))
    return calls


def post(role=Role.EDITOR, **body):
    u, _ = User.objects.get_or_create(username=f"{role}@z.com", defaults={"email": f"{role}@z.com", "role": role})
    c = Client()
    c.force_login(u)
    return c.post("/api/duplicates/scan?async=1", json.dumps({"table": "customer", **body}), content_type="application/json")


def test_two_async_scans_make_one_job_and_the_same_groups_as_the_sync_scan(data, spawned):
    a, b = post(), post()
    assert a.status_code == b.status_code == 202 and a.json()["id"] == b.json()["id"]
    assert Job.objects.count() == 1 and len(spawned) == 1
    runner.run(a.json()["id"])
    job = Job.objects.get()
    assert job.state == "done" and job.result["table"] == "customer" and job.result["scanned"] == 7
    asynchronous = member_sets()
    DuplicateGroup.objects.all().delete()
    sync = dup.scan("customer", User.objects.first())
    assert asynchronous == member_sets() and job.result["groups"] == sync["groups"]
    assert AuditLog.objects.filter(action="duplicates.scanned").exists()


def test_the_stages_come_in_order_and_saving_ends_at_the_group_count(data, spawned, monkeypatch):
    phases, real = [], runner._write
    monkeypatch.setattr(runner, "_write", lambda i, d: (phases.append(d["phase"]), real(i, d)))
    runner.run(post().json()["id"])
    assert list(dict.fromkeys(phases)) == ["reading", "comparing", "saving"]
    job = Job.objects.get()
    assert job.phase == "saving" and job.total == job.result["groups"] and job.done == job.total


def test_a_refusal_comes_back_in_the_request_and_starts_nothing(data, spawned):
    assert post(table="nope").status_code == 404
    assert post(threshold=0.1).status_code == 400
    assert post(role=Role.VIEWER).status_code == 403
    assert Job.objects.count() == 0 and not spawned


def test_a_scan_that_failed_leaves_no_groups_and_can_start_again(data, spawned, monkeypatch):
    real = dup._engine
    monkeypatch.setattr(dup, "_engine", lambda: (_ for _ in ()).throw(dup.DuplicateError("the engine stopped")))
    first = post().json()["id"]
    runner.run(first)
    assert Job.objects.get(pk=first).state == "failed" and "engine stopped" in Job.objects.get(pk=first).error
    assert DuplicateGroup.objects.count() == 0
    monkeypatch.setattr(dup, "_engine", real)
    again = post()
    assert again.status_code == 202 and again.json()["id"] != first
    runner.run(again.json()["id"])
    assert Job.objects.get(pk=again.json()["id"]).state == "done" and DuplicateGroup.objects.count() > 0
