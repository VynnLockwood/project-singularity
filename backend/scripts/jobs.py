"""Checking and submitting as background jobs: a child process runs `manage.py validate_script <id>` (progress in
the script's report) or `submit_script_job <id>` (progress in report["submit"]); the page polls. A heartbeat older than STALE_SECONDS reads as failed."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from . import storage, validate as validate_mod
from .models import Script
from .progress import Progress
from .storage import ScriptError

STALE_SECONDS = 120
BEAT_SECONDS = 5
MAX_RUNNING = 2   # checks and submits running at once, system-wide: each holds the whole file as text in memory
STOPPED = {"state": "failed", "message": "The check stopped unexpectedly. Try again."}
SUBMIT_STOPPED = {"state": "failed", "message": "The submit stopped unexpectedly. Try again."}


class Busy(ScriptError):
    """A check of this script is already running (HTTP 409)."""


class Forbidden(ScriptError):
    """The script belongs to someone else (HTTP 403)."""


def _now() -> str:
    return timezone.now().isoformat()


def is_stale(report: dict | None) -> bool:
    """True for a `running` report whose heartbeat is missing or older than STALE_SECONDS."""
    if not report or report.get("state") != "running":
        return False
    try:
        beat = datetime.fromisoformat(report["heartbeat"])
    except (KeyError, TypeError, ValueError):
        return True
    return timezone.now() - beat > timedelta(seconds=STALE_SECONDS)


def _carry(report: dict | None) -> dict:
    """What must survive a running or failed report: the schema the script last passed for (submit needs it)."""
    v = (report or {}).get("validated_schema")
    return {"validated_schema": v} if v else {}


def start(user, script_id: int, mapping: dict | None, schema: str | None = None) -> dict:
    """Queue a check. The same access as `service.validate`: a script the user may not see does not exist, and a
    chosen `schema` needs editor there (the one the file names is checked by the child, before it reads it)."""
    from accounts import access

    from . import service

    if not user.can_edit:
        raise Forbidden("your role cannot manage scripts")
    with transaction.atomic():
        script = Script.objects.select_for_update().filter(pk=script_id).first()
        if service.hidden_from(user, script):
            raise ScriptError(service.NOT_FOUND.format(script_id))
        try:
            service.check_reach(user, script)
        except PermissionError as exc:
            raise Forbidden(str(exc)) from None
        if schema is not None:
            access.require(user, schema, "editor")
        if script.kind == "import":
            raise ScriptError(f"script #{script.pk} belongs to an import; check and submit it from the Import tab")
        if script.status in (Script.Status.SUBMITTED, Script.Status.EXPIRED):
            raise ScriptError(f"script #{script.pk} is {script.status}; only uploaded or validated scripts can be "
                              "validated")
        current = script.report or {}
        if current.get("state") == "running" and not is_stale(current):
            raise Busy("A check of this script is already running.")
        if _running(current.get("submit")):
            raise Busy("This script is being submitted.")
        if _live_others(script.pk) >= MAX_RUNNING:
            raise Busy("Two other checks are running. Wait for one to finish, then try again.")
        script.report = {"state": "running", "phase": "queued", "heartbeat": _now(),
                         "job": {"mapping": mapping, "schema": schema, "user": user.pk}, **_carry(current)}
        script.save(update_fields=["report"])
    try:
        _spawn("validate_script", script_id)
    except OSError as exc:
        _fail(script_id, f"Could not start the check: {exc}")
        raise ScriptError("Could not start the check. Try again.") from exc
    return {"state": "running"}


def _spawn(command: str, script_id: int) -> None:
    proc = subprocess.Popen([sys.executable, "manage.py", command, str(script_id)],
                            cwd=settings.BASE_DIR, start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc is not None and hasattr(proc, "wait"):
        threading.Thread(target=proc.wait, daemon=True).start()  # reap the child when it ends


def _running(job: dict | None) -> bool:
    return bool(job) and job.get("state") == "running" and not is_stale(job)


def _live_others(script_id: int) -> int:
    checks = Script.objects.filter(report__state="running").exclude(pk=script_id).values_list("report", flat=True)
    submits = Script.objects.filter(report__submit__state="running").exclude(pk=script_id) \
        .values_list("report__submit", flat=True)
    return sum(1 for job in [*checks, *submits] if _running(job))


def start_submit(user, script_id: int, note: str = "") -> dict:
    """Start submitting in a child process. Refusals are raised here, as `service.submit` would raise them.

    Returns {"state": "running"} (also when it is already running) or {"change_id"} when already submitted."""
    from . import service

    service._require_edit(user)
    with transaction.atomic():
        script = Script.objects.select_for_update().filter(pk=script_id).first()
        if script is not None and script.status == Script.Status.SUBMITTED and script.kind != "import" \
                and not service.hidden_from(user, script):
            service.check_reach(user, script)
            return {"change_id": script.change_id}
        script = service._submittable(user, script, script_id, None, False)
        report = script.report or {}
        if _running(report.get("submit")):
            return {"state": "running"}
        if _running(report):
            raise Busy("A check of this script is running. Wait for it to finish.")
        if _live_others(script.pk) >= MAX_RUNNING:
            raise Busy("Two other jobs are running. Wait for one to finish, then try again.")
        script.report = {**report, "submit": {"state": "running", "phase": "queued", "heartbeat": _now(),
                                              "job": {"note": note, "user": user.pk}}}
        script.save(update_fields=["report"])
    try:
        _spawn("submit_script_job", script_id)
    except OSError as exc:
        _finish_submit(script_id, {"state": "failed", "message": f"Could not start the submit: {exc}"[:500]})
        raise ScriptError("Could not start the submit. Try again.") from exc
    return {"state": "running"}


def _finish_submit(script_id: int, result: dict) -> None:
    with connection.cursor() as cur:
        cur.execute("UPDATE scripts_script SET report = jsonb_set(report, '{submit}', %s::jsonb) WHERE id = %s",
                    [json.dumps(result), script_id])


def run_submit(script_id: int, beat_seconds: float = BEAT_SECONDS) -> None:
    """The body of the submit_script_job command."""
    from accounts.models import User

    from . import service

    script = Script.objects.filter(pk=script_id).first()
    asked = ((script.report or {}).get("submit") or {}) if script else {}
    if asked.get("state") != "running":
        return
    job = asked.get("job") or {}
    user = User.objects.filter(pk=job.get("user")).first()
    track = Progress(lambda data: _write(script_id, "submit", data))
    with _beating(script_id, beat_seconds, "submit"):
        try:
            if user is None:
                raise ScriptError("The person who asked for this no longer exists.")
            service.submit(user, script_id, str(job.get("note", "")), progress=track)
            result = {"state": "done"}
        except Exception as exc:  # noqa: BLE001 - the page must see a failed state, not a hang
            result = {"state": "failed", "message": str(exc)[:500]}
    _finish_submit(script_id, {**result, "activity": track.activity})


def _fail(script_id: int, message: str) -> None:
    script = Script.objects.filter(pk=script_id).first()
    if script is not None:
        Script.objects.filter(pk=script_id).update(report={"state": "failed", "message": message[:500],
                                                           **_carry(script.report)})


def _beat(script_id: int, key: str | None = None) -> None:
    """Move only the heartbeat, and only while that job still says running (never clobbers a finished one)."""
    path = [key] if key else []
    with connection.cursor() as cur:
        cur.execute("UPDATE scripts_script SET report = jsonb_set(report, %s, to_jsonb(%s::text)) "
                    "WHERE id = %s AND report #>> %s = 'running'",
                    [[*path, "heartbeat"], _now(), script_id, [*path, "state"]])


@contextmanager
def _beating(script_id: int, seconds: float, key: str | None = None):
    stop = threading.Event()

    def beater():
        try:
            while not stop.wait(seconds):
                try:
                    _beat(script_id, key)
                except Exception:  # noqa: BLE001 - one lost connection must not make a live job read as stopped
                    connection.close()   # the next beat opens a new one
        finally:
            connection.close()

    t = threading.Thread(target=beater, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join()


def _write(script_id: int, key: str | None, data: dict) -> None:
    """Merge progress into the report (or into report[key]), only while that job still says running."""
    data = json.dumps({**data, "heartbeat": _now()})
    with connection.cursor() as cur:
        if key is None:
            cur.execute("UPDATE scripts_script SET report = report || %s::jsonb "
                        "WHERE id = %s AND report->>'state' = 'running'", [data, script_id])
        else:
            cur.execute("UPDATE scripts_script SET report = jsonb_set(report, ARRAY[%s], (report->%s) || %s::jsonb) "
                        "WHERE id = %s AND report->%s->>'state' = 'running'", [key, key, data, script_id, key])


def run(script_id: int, beat_seconds: float = BEAT_SECONDS) -> None:
    """The body of the validate_script command."""
    script = Script.objects.filter(pk=script_id).first()
    if script is None:
        return
    job = (script.report or {}).get("job") or {}
    from accounts.models import User

    # the person who asked for the check (their access decides which database may be read), else the owner
    user = User.objects.filter(pk=job.get("user")).first() if isinstance(job.get("user"), int) else None
    user = user or script.owner
    track = Progress(lambda data: _write(script_id, None, data))
    try:
        with _beating(script_id, beat_seconds):
            report = validate_mod.validate(script, job.get("mapping"), job.get("schema") or None, progress=track,
                                           user=user)
        report["state"] = "done"
        report["activity"] = track.activity
        Script.objects.filter(pk=script_id, status__in=[Script.Status.UPLOADED, Script.Status.VALIDATED]) \
            .update(report=report)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the page must see a failed state, not a hang
        _fail(script_id, f"The check failed: {exc}")
