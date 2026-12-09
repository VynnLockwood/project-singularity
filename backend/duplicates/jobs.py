"""Duplicate scan as a background job: the page starts it, a child process scans, the page watches the stages."""
from audit.models import record
from runner import registry

from . import service


def check(user, target: str, args: dict) -> None:
    service.plan(args["table"], fields=args["fields"], threshold=args["threshold"], schema=args["schema"])


def run(job, track) -> dict:
    a = job.args
    result = service.scan(a["table"], job.user, fields=a["fields"], threshold=a["threshold"], schema=a["schema"],
                          progress=track)
    record(job.user, "duplicates.scanned", target=result["table"], details=result)
    return result


registry.register("dup_scan", check=check, run=run)
