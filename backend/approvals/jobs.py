"""Approve as a background job: the page starts it, a child process applies it, the page watches its progress."""
from runner import registry

from . import service


def check(user, target: str, args: dict) -> None:
    service.preflight_approve(user, args["change_id"])


def run(job, track) -> dict:
    change = service.approve(job.user, job.args["change_id"], progress=track)
    return {"status": change.status, "error": change.error}


registry.register("approve", check=check, run=run)


def check_revert(user, target: str, args: dict) -> None:
    service.preflight_revert(user, args["change_id"])


def run_revert(job, track) -> dict:
    rev = service.revert(job.user, job.args["change_id"], progress=track)
    return {"status": rev.status, "error": rev.error, "change": rev.pk}


registry.register("revert", check=check_revert, run=run_revert)
