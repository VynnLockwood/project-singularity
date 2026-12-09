"""Search reindex as a background job: one at a time, real stages, the same result as the sync call."""
import json

import pytest
from django.test import Client

from accounts.models import Role, User
from audit.models import AuditLog
from runner import service as runner
from runner.models import Job
from search import embedder, indexer
from search.models import SchemaEmbedding
from .test_search import approver, schema  # noqa: F401  (fixtures)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("master")]


@pytest.fixture
def spawned(monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "_spawn", lambda job_id: calls.append(job_id))
    return calls


def post(role=Role.APPROVER, **body):
    u, _ = User.objects.get_or_create(username=f"{role}@z.com", defaults={"email": f"{role}@z.com", "role": role})
    c = Client()
    c.force_login(u)
    return c.post("/api/search/reindex?async=1", json.dumps(body), content_type="application/json")


def test_two_async_reindexes_make_one_job_with_the_sync_result(embed, schema, spawned):
    a, b = post(), post()
    assert a.status_code == b.status_code == 202 and a.json()["id"] == b.json()["id"]
    assert Job.objects.count() == 1 and len(spawned) == 1
    runner.run(a.json()["id"])
    job = Job.objects.get()
    assert job.state == "done" and job.result == {"embedded": 5, "unchanged": 0, "removed": 0}
    assert SchemaEmbedding.objects.count() == 5 and AuditLog.objects.filter(action="search.reindexed").exists()
    assert indexer.reindex() == {"embedded": 0, "unchanged": 5, "removed": 0}


def test_the_stages_come_in_order_and_embedding_ends_at_its_total(embed, schema, spawned, monkeypatch):
    phases, real = [], runner._write
    monkeypatch.setattr(runner, "_write", lambda i, d: (phases.append(d["phase"]), real(i, d)))
    runner.run(post().json()["id"])
    assert list(dict.fromkeys(phases)) == ["reading", "embedding", "saving"]
    assert any(a["text"].startswith("Embedded ") for a in Job.objects.get().activity)


def test_the_texts_go_to_the_service_in_batches_and_the_count_ends_at_the_total(embed, schema, spawned, monkeypatch):
    monkeypatch.setattr(embedder, "BATCH", 2)
    runner.run(post().json()["id"])
    assert [len(texts) for _, texts in embed] == [2, 2, 1]
    job = Job.objects.get()
    assert job.phase == "saving" and job.done == job.total == 5
    assert indexer.reindex() == {"embedded": 0, "unchanged": 5, "removed": 0}


def test_a_refusal_comes_back_in_the_request_and_starts_nothing(embed, schema, spawned, settings):
    assert post(role=Role.EDITOR).status_code == 403
    settings.EMBED_URL = ""
    r = post()
    assert r.status_code == 503 and "not configured" in r.json()["error"]
    assert Job.objects.count() == 0 and not spawned


def test_a_failed_embedding_ends_failed_leaves_the_index_alone_and_can_start_again(embed, schema, spawned, monkeypatch):
    indexer.reindex()
    before = list(SchemaEmbedding.objects.values_list("content_hash", flat=True).order_by("pk"))
    real = embedder.embed
    monkeypatch.setattr(embedder, "embed", lambda *a, **k: (_ for _ in ()).throw(embedder.SearchError("the embedding service is unreachable")))
    first = post(rebuild=True).json()["id"]
    runner.run(first)
    failed = Job.objects.get(pk=first)
    assert failed.state == "failed" and "unreachable" in failed.error
    assert list(SchemaEmbedding.objects.values_list("content_hash", flat=True).order_by("pk")) == before
    monkeypatch.setattr(embedder, "embed", real)
    again = post(rebuild=True)
    assert again.status_code == 202 and again.json()["id"] != first
    runner.run(again.json()["id"])
    assert Job.objects.get(pk=again.json()["id"]).result["embedded"] == 5
