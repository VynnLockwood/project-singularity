"""Start, run and read background jobs. One live job per target; at most MAX_RUNNING run at once."""
from __future__ import annotations

import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import timedelta

from django.conf import settings
from django.db import connection, connections, transaction
from django.utils import timezone

from scripts.progress import Progress

from . import registry
from .models import Job

MAX_RUNNING = 3
STALE_SECONDS = 120
PROGRESS_DB = "progress"   # its own connection: see settings.DATABASES
BEAT_SECONDS = 5
STOPPED = "The job stopped unexpectedly. Try again."
LOCK = 7_001_001   # advisory lock: starting and draining decide who runs, one at a time


class Refused(Exception):
    """An action's check refused: shown to the person as it is, in the request."""


def _live(qs):
    """Jobs that run or wait: a running job needs a recent heartbeat."""
    fresh = timezone.now() - timedelta(seconds=STALE_SECONDS)
    return qs.filter(state=Job.State.QUEUED) | qs.filter(state=Job.State.RUNNING, heartbeat__gte=fresh)


def is_live(kind: str, target: str) -> bool:
    """True while a job of this kind runs or waits for this target."""
    return _live(Job.objects.filter(kind=kind, target=target)).exists()


def _spawn(job_id: int) -> None:
    proc = subprocess.Popen([sys.executable, "manage.py", "run_job", str(job_id)], cwd=settings.BASE_DIR,
                            start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc is not None and hasattr(proc, "wait"):
        threading.Thread(target=proc.wait, daemon=True).start()   # reap the child when it ends


def _lock() -> None:
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", [LOCK])


def _launch(job: Job) -> None:
    Job.objects.filter(pk=job.pk).update(state=Job.State.RUNNING, phase="starting", heartbeat=timezone.now())
    job.state = Job.State.RUNNING
    try:
        _spawn(job.pk)
    except OSError as exc:
        Job.objects.filter(pk=job.pk).update(state=Job.State.FAILED, error=f"Could not start: {exc}"[:500],
                                             finished_at=timezone.now())
        job.state = Job.State.FAILED


def start(user, kind: str, target: str, **args) -> Job:
    """Check in the request, then queue or launch. Returns the live job for this target when there is one."""
    spec = registry.get(kind)
    spec.check(user, target, args)
    with transaction.atomic():
        _lock()
        live = _live(Job.objects.filter(kind=kind, target=target)).first()
        if live is not None:
            return live
        job = Job.objects.create(kind=kind, target=target, user=user, args=args)
        _launch_waiting()   # also wakes jobs left queued by a runner that died
    job.refresh_from_db()
    return job


def _launch_waiting() -> None:
    """Start queued jobs, oldest first, while fewer than MAX_RUNNING run. Call with the lock held."""
    room = MAX_RUNNING - _live(Job.objects.filter(state=Job.State.RUNNING)).count()
    for job in Job.objects.filter(state=Job.State.QUEUED).order_by("id")[:max(room, 0)]:
        _launch(job)


def _drain() -> None:
    with transaction.atomic():
        _lock()
        _launch_waiting()


def _write(job_id: int, data: dict) -> None:
    Job.objects.using(PROGRESS_DB).filter(pk=job_id, state=Job.State.RUNNING).update(
        phase=data["phase"], done=data["done"], total=data["total"], item=data["item"],
        stage_started=data["stage_started"], activity=data["activity"], heartbeat=timezone.now())


def _beat(job_id: int) -> None:
    Job.objects.using(PROGRESS_DB).filter(pk=job_id, state=Job.State.RUNNING).update(heartbeat=timezone.now())


@contextmanager
def _beating(job_id: int, seconds: float = BEAT_SECONDS):
    stop = threading.Event()

    def beater():
        try:
            while not stop.wait(seconds):
                try:
                    _beat(job_id)
                except Exception:  # noqa: BLE001 - one lost connection must not make a live job read as stopped
                    connections[PROGRESS_DB].close()   # the next beat opens a new one
        finally:
            connections[PROGRESS_DB].close()

    t = threading.Thread(target=beater, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join()


def run(job_id: int) -> None:
    """The body of the run_job command."""
    job = Job.objects.select_related("user").filter(pk=job_id, state=Job.State.RUNNING).first()
    if job is None:
        return
    track = Progress(lambda data: _write(job_id, data))
    result, error = None, ""
    with _beating(job_id):
        try:
            result = registry.get(job.kind).run(job, track)
        except Exception as exc:  # noqa: BLE001 - the page must see a failed state, not a hang
            error = (str(exc) or exc.__class__.__name__)[:500]
    Job.objects.filter(pk=job_id, state=Job.State.RUNNING).update(
        state=Job.State.FAILED if error else Job.State.DONE, error=error, result=result,
        activity=track.activity, finished_at=timezone.now())
    _drain()


def view(job: Job) -> dict:
    """What the page sees. A running job without a recent heartbeat reads as failed."""
    state, error = job.state, job.error
    if state == Job.State.RUNNING and job.heartbeat < timezone.now() - timedelta(seconds=STALE_SECONDS):
        state, error = Job.State.FAILED, STOPPED
    return {
        "id": job.pk, "kind": job.kind, "target": job.target, "state": state, "error": error,
        "phase": job.phase, "done": job.done, "total": job.total, "item": job.item,
        "stage_started": job.stage_started.isoformat() if job.stage_started else None,
        "activity": job.activity, "result": job.result,
        "created_at": job.created_at.isoformat(),
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


SHARED_KINDS = ("dup_scan", "reindex")   # one live job per target: a second editor follows the first one's


def can_see(user, job: Job) -> bool:
    return job.user_id == user.pk or user.can_approve or (job.kind in SHARED_KINDS and user.can_edit)
