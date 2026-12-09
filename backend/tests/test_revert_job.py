"""Revert as a background job: one per change, stages and a result, refusals in the request, restartable."""
import pytest
from django.test import Client

from accounts.models import Role, User
from approvals import service
from approvals.models import Change
from runner import service as runner
from runner.models import Job
from .test_changes import make_customer

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master")]


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "_spawn", lambda job_id: calls.append(job_id))
    return calls


@pytest.fixture
def boss():
    return User.objects.create(username="boss@x.io", email="boss@x.io", role=Role.APPROVER)


@pytest.fixture
def applied(boss):
    return make_customer(boss)


def post(user, change, async_=True):
    c = Client()
    c.force_login(user)
    return c.post(f"/api/changes/{change.pk}/revert" + ("?async=1" if async_ else ""), "{}", content_type="application/json")


def test_two_async_reverts_make_one_job_and_one_revert(applied, boss, spawned):
    a, b = post(boss, applied), post(boss, applied)
    assert a.status_code == b.status_code == 202 and a.json()["id"] == b.json()["id"]
    assert Job.objects.count() == 1 and len(spawned) == 1
    runner.run(a.json()["id"])
    job = Job.objects.get()
    assert job.state == "done" and job.result["status"] == "applied"
    assert Change.objects.filter(reverts=applied).count() == 1
    assert Change.objects.get(pk=job.result["change"]).status == "applied"
    assert job.phase == "loading" and any(a["text"].startswith("Backed up") for a in job.activity)


def test_a_refused_revert_comes_back_in_the_request(applied, boss, spawned):
    runner_user = User.objects.create(username="ed@x.io", email="ed@x.io", role=Role.EDITOR)
    assert post(runner_user, applied).status_code == 403
    service.revert(boss, applied.pk)
    r = post(boss, applied)
    assert r.status_code == 409 and "reverted" in r.json()["error"]
    assert Job.objects.count() == 0 and not spawned


def test_a_revert_that_stopped_can_start_again_and_makes_no_second_revert(applied, boss, spawned, monkeypatch):
    real = service.approve
    monkeypatch.setattr(service, "approve", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the process was killed")))
    first = post(boss, applied).json()["id"]
    runner.run(first)
    failed = Job.objects.get(pk=first)
    assert failed.state == "failed" and "killed" in failed.error
    assert Change.objects.filter(reverts=applied, status="pending").count() == 1   # proposed, not applied

    monkeypatch.setattr(service, "approve", real)
    again = post(boss, applied)
    assert again.status_code == 202 and again.json()["id"] != first
    runner.run(again.json()["id"])
    assert Job.objects.get(pk=again.json()["id"]).result["status"] == "applied"
    assert Change.objects.filter(reverts=applied).count() == 1


def test_a_sync_revert_is_refused_while_the_job_runs(applied, boss, spawned):
    post(boss, applied)
    with pytest.raises(service.ChangeError, match="being reverted"):
        service.revert(boss, applied.pk)
    assert Change.objects.filter(reverts=applied).count() == 0
