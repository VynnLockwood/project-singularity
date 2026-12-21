"""Script service layer: upload, validate, submit (spec section 2, script intake)."""
from __future__ import annotations

import copy

from django.db import transaction
from django.utils import timezone

from approvals import service as approvals_service
from schema import introspect

from . import autofix, storage, validate as validate_mod
from .mapping import apply_mapping
from .models import Script
from .progress import as_progress, count_rows
from .sqlparse import parse_script


def _require_edit(user) -> None:
    if not user.can_edit:
        raise PermissionError("your role cannot manage scripts")


def upload(user, name: str, data: bytes) -> Script:
    _require_edit(user)
    return storage.save(user, name, data)


IMPORT_ONLY = "script #{} belongs to an import; check and submit it from the Import tab"
NOT_FOUND = "script #{} does not exist"
SOMEONE_ELSE = "this script belongs to someone else"


# every place a script's stored report names a database: the one it passed for, the one the last check used,
# the one the file names, and the one a queued or running check was asked for
# (`detected_schema`, the name the file itself gives, is not one of them: when the owner could reach it, `schema`
# already holds it; when they could not, it decides nothing, and others get it redacted, see `report_for`)
REPORT_DATABASE_KEYS = (("validated_schema",), ("schema",), ("job", "schema"))


def _at(report, path):
    cur = report
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def script_databases(script: Script) -> set[str] | None:
    """Every database a script's stored data names (see REPORT_DATABASE_KEYS). None when it cannot be told: no
    validation has passed yet (no `validated_schema`), or a stored name is not a non-empty string."""
    report = script.report if isinstance(script.report, dict) else {}
    if not isinstance(report.get("validated_schema"), str) or not report["validated_schema"]:
        return None
    out = set()
    for path in REPORT_DATABASE_KEYS:
        v = _at(report, path)
        if v is None:
            continue
        if not isinstance(v, str) or not v:
            return None
        out.add(v)
    return out


def _approver_dbs(user) -> list[str]:
    """The existing databases where `user` is approver (admins: all of them)."""
    from accounts import access
    from accounts.models import ADMIN_ROLES, Role

    return [e["name"] for e in access.effective_schemas(user) if e["role"] in (Role.APPROVER, *ADMIN_ROLES)]


def report_for(user, script: Script, report: dict | None = None) -> dict | None:
    """The report as `user` may see it. Someone else's report loses `detected_schema` (the database the file
    names) unless it is an existing database where the viewer is approver: a hidden one and one that does not
    exist read the same (null). Owners and admins see it as stored."""
    from accounts.models import ADMIN_ROLES, Role

    report = script.report if report is None else report
    if not isinstance(report, dict) or script.owner_id == user.pk or (user.is_active and user.role in ADMIN_ROLES):
        return report
    if "detected_schema" not in report:
        return report
    named = report["detected_schema"]
    if isinstance(named, str) and named in _approver_dbs(user):
        return report
    return {**report, "detected_schema": None}


def hidden_from(user, script: Script | None) -> bool:
    """True when `user` must be told the script does not exist: it is someone else's and the databases its
    report names are not known, or include one they cannot read. A person's own scripts are always theirs."""
    from accounts import access

    if script is None:
        return True
    if script.owner_id == user.pk:
        return False
    dbs = script_databases(script)
    return dbs is None or not all(access.can(user, db, "viewer") for db in dbs)


def check_reach(user, script: Script) -> None:
    """Someone else's script whose databases they can read: a global approver who is approver on every one of
    them may act on it. Anyone else gets the old refusal (PermissionError); an approver below approver on one of
    them gets the role text. Call after `hidden_from`."""
    from accounts import access

    if script.owner_id == user.pk:
        return
    if not user.can_approve:
        raise PermissionError(SOMEONE_ELSE)
    for db in sorted(script_databases(script) or ()):
        access.require(user, db, "approver")


def visible(user):
    """The scripts `user` may list or open (without import runs' scripts): their own, and for a global approver
    others' scripts whose report names only databases where they are approver (`validated_schema` required).
    Filtered in the query, like `hidden_from` and `check_reach` decide one script."""
    from django.db.models import Q

    from accounts.models import ADMIN_ROLES, Role

    qs = Script.objects.exclude(kind="import")
    if user.is_active and user.role in ADMIN_ROLES:
        return qs
    if not user.can_approve:
        return qs.filter(owner=user)
    dbs = _approver_dbs(user)
    others = Q(report__validated_schema__in=dbs)
    for path in REPORT_DATABASE_KEYS[1:]:
        key = "report__" + "__".join(path)
        others &= Q(**{f"{key}__isnull": True}) | Q(**{key: None}) | Q(**{f"{key}__in": dbs})
    return qs.filter(Q(owner=user) | others)


def validate(user, script_id: int, mapping: dict | None, schema: str | None = None) -> dict:
    """Validate a script for `schema` (None: the one the file names if the user can reach it, else master).
    The user needs editor on the database used, checked before any of its data is read."""
    from accounts import access

    _require_edit(user)
    script = Script.objects.filter(pk=script_id).first()
    if hidden_from(user, script):
        raise storage.ScriptError(NOT_FOUND.format(script_id))
    if script.kind == "import":
        raise storage.ScriptError(IMPORT_ONLY.format(script.pk))
    check_reach(user, script)
    if schema is not None:
        access.require(user, schema, "editor")
    from . import jobs

    if jobs._running((script.report or {}).get("submit")):
        raise storage.ScriptError(f"script #{script.pk} is being submitted")
    return validate_mod.validate(script, mapping, schema, user=user)


def submit(user, script_id: int, note: str = "", schema: str | None = None, *, _import_run: bool = False,
           progress=None):
    """Turn a validated script into a pending Change.

    The slow part (reading, parsing and mapping the file) happens with nothing locked, so `progress` can be
    written and seen; the script row is then locked, checked again and the change proposed.
    The change targets the schema the script was validated against; a different `schema` is refused.
    Import scripts (kind "import") are refused unless the import run submits them (`_import_run=True`)."""
    _require_edit(user)
    track = as_progress(progress)
    before = _submittable(user, Script.objects.filter(pk=script_id).first(), script_id, schema, _import_run)
    ops = _bound_ops(before, track)
    track.stage("proposing")
    with transaction.atomic():
        locked = Script.objects.select_for_update().filter(pk=script_id).first()
        script = _submittable(user, locked, script_id, schema, _import_run)
        if (script.sha256, script.mapping, _validated_schema(script)) != (
                before.sha256, before.mapping, _validated_schema(before)):
            raise storage.ScriptError(f"script #{script_id} changed while it was being submitted; try again")
        change = approvals_service.propose(user, ops, source="script", prompt=note, schema=_validated_schema(script))
        script.status = Script.Status.SUBMITTED
        script.change = change
        script.save(update_fields=["status", "change"])
        return change


def _validated_schema(script: Script) -> str:
    return (script.report or {}).get("validated_schema", "master")


def _submittable(user, script: Script | None, script_id: int, schema: str | None, _import_run: bool) -> Script:
    """`script` if `user` may submit it now, else the refusal."""
    from accounts import access

    if script is None or (not _import_run and hidden_from(user, script)):
        raise storage.ScriptError(NOT_FOUND.format(script_id))
    if script.kind == "import" and not _import_run:
        raise storage.ScriptError(IMPORT_ONLY.format(script.pk))
    if not _import_run:
        check_reach(user, script)   # the same reach as reading it: owner, or approver on its databases
    if script.expires_at and script.expires_at <= timezone.now():
        raise storage.ScriptError(f"script #{script_id} has expired")
    if script.status != Script.Status.VALIDATED:
        raise storage.ScriptError(f"script #{script.pk} is {script.status}, not validated; validate it first")
    validated = _validated_schema(script)
    if schema is not None and schema != validated:
        raise storage.ScriptError(
            f"script #{script.pk} was validated for schema {validated!r}, not {schema!r}; validate it again")
    access.require(user, validated, "editor")   # before the database is read for the ops
    return script


def _bound_ops(script: Script, track) -> list[dict]:
    """The script's stored mapping -> ops bound to the stored script; reads (and checksums) the file."""
    track.stage("reading", total=script.size)
    text = storage.read_text(script, on_bytes=track.advance)
    track.stage("parsing", total=len(text.removeprefix("\ufeff").replace("\r\n", "\n")))
    parsed = parse_script(text, on_pos=lambda done, total: track.advance(done))
    count_rows(parsed, track, verb="Mapped")
    track.stage("checking")
    mapped = apply_mapping(parsed, script.mapping, introspect.external_state(schema=_validated_schema(script)))
    if mapped.issues:
        raise storage.ScriptError(f"script #{script.pk} no longer maps cleanly: {mapped.issues[0].message}")
    out = copy.deepcopy(mapped.ops)
    if (script.report or {}).get("adjusted"):   # validation adjusted the ops: submit the same ones
        from config.siconfig import get_config
        from settings_app import services as rule_service
        schema = _validated_schema(script)
        res, out, _ = autofix.run_gate(out, introspect.snapshot(schema), rule_service.active_rules(), True,
                                       actor=script.owner.email, allow_bulk=True, schema=schema,
                                       max_ops=get_config()["limits"]["maxOpsPerScript"])
    for o in out:
        if o.get("op") == "bulk_insert":
            o["source"]["script_id"] = script.pk
    return out


def trim_report(report: dict) -> dict:
    """A validation report small enough for an AI client: at most 20 errors, 20 skipped statements, 20 blocked and 20 warning hits (gate.groups keep the counts)
    and 10 sample orphans per table."""
    out = dict(report)
    out["errors"] = report.get("errors", [])[:20]
    skipped = report.get("skipped", [])
    out["skipped"] = skipped[:20]
    out["skipped_truncated"] = report.get("skipped_truncated", 0) + max(0, len(skipped) - 20)
    gate = report.get("gate")
    if isinstance(gate, dict):   # the groups carry the counts, so the raw hits can be cut
        out["gate"] = {**gate, "blocked": gate.get("blocked", [])[:20], "warnings": gate.get("warnings", [])[:20]}
    out["tables"] = [{**t, "sample_orphans": t.get("sample_orphans", [])[:10]} for t in out.get("tables", [])]
    return out
