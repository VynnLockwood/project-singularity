"""Search reindex as a background job: the page starts it, a child process embeds, the page watches the stages."""
from django.conf import settings

from audit.models import record
from runner import registry

from . import indexer
from .embedder import SearchError


def check(user, target: str, args: dict) -> None:
    if not settings.EMBED_URL:
        raise SearchError("search is not configured: EMBED_URL is not set")


def run(job, track) -> dict:
    result = indexer.reindex(rebuild=job.args["rebuild"], progress=track)
    record(job.user, "search.reindexed", details=result)
    return result


registry.register("reindex", check=check, run=run)
