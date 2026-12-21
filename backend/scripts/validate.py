"""Validate an uploaded script: parse, map, gate, orphan check and a rolled-back dry run (spec 2.6).

validate(script, mapping) never changes any managed schema: the dry run runs the generated operations through
schema.executor with dry_run=True (one transaction, always rolled back, sequences restored).

Pipeline (each step stops the pipeline when it finds errors, except that the gate and the orphan
check both run so the report shows both):
  read (checksum) -> parse_script -> apply_mapping (mapping None: suggest_mapping) -> bind_script
  -> gate.check.run(allow_bulk=True) -> orphan check in Python -> dry run (only when all clean)

Report (JSON-serializable, bounded; saved on script.report):
  {"ok": bool, "script_id": int, "statements": int,
   "mapping_used": "given" | "suggested" | None,              # None: stopped before mapping
   "errors": [{"kind": "storage"|"parse"|"mapping"|"rows"|"access", "line", "statement", "message"}],
   "errors_truncated": int,                                   # errors beyond MAX_ERRORS
   "ignored": [{"line", "statement"}], "ignored_truncated": int,
   "skipped": [{"line", "statement", "reason", "kind"}], "skipped_truncated": int,
   "ops_summary": {"total": int, "by_op": {op: count}, "tables": [table, ...]},
   "gate": {"errors": [str], "blocked": [violation], "warnings": [violation], "truncated": int,
            "groups": [{"rule", "severity", "count", "example", "suggestion"}]},
   "adjusted": [{"rule", "count", "change"}],               # changes made by scripts.autoFix, never silent
   "summary": str,                                            # one plain line for a failed check; "" when ok
   "tables": [{"name", "source", "rows", "orphans", "sample_orphans": [
                {"line", "row", "column", "value", "parent": "<table>.<key>"}]}],
   "dry_run": {"ok": bool, "skipped": bool, "error": str | None, "rows_loaded": {table: rows},
               "safe_error": str | None}}      # the error without any cell value (ApplyError.safe)

ok = no errors, no gate errors or blocking violations, no orphans, and the dry run succeeded.
scripts that are "submitted" or "expired" are refused. script.status becomes "validated" only when ok;
a failing re-validation never downgrades a validated script. The mapping used is stored on script.mapping.

Orphans: a child row whose ref key (non-NULL, non-empty) is not among the parent's keys. Parent keys
come from the parent's rows in the script plus, when the parent table already exists in the target schema, its
current rows. Integer / numeric keys are compared as numbers (like the executor's cast); others as text.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation

from django.db import transaction
from psycopg import sql

from config.siconfig import get_config
from gate import check, sqlgen
from schema import executor, introspect
from schema.conn import ro_connection
from settings_app import services as rule_service

from . import autofix, hints, storage
from .copyparse import RowStreamError
from .mapping import apply_mapping, bind_script, suggest_mapping
from .models import Script
from .progress import as_progress, count_rows
from .rowsource import make_row_source
from .sqlparse import parse_script

MAX_ERRORS = 200
MAX_FIXES = 20   # errors that carry a `fix` text (an MCP client sees 20 errors)
MAX_IGNORED = 100
MAX_VIOLATIONS = 200
MAX_SAMPLES = 10
MAX_MESSAGE = 2000
INT_TYPES = {"smallint", "integer", "bigint"}
CHAR_TYPES = {"char", "character", "bpchar"}  # char(n): Postgres strips trailing blanks to text


def _clip(s, n: int = MAX_MESSAGE) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 3] + "..."


def _new_report(script: Script) -> dict:
    return {
        "ok": False, "script_id": script.pk, "statements": 0, "mapping_used": None,
        "errors": [], "errors_truncated": 0, "ignored": [], "ignored_truncated": 0,
        "skipped": [], "skipped_truncated": 0, "adjusted": [],
        "ops_summary": {"total": 0, "by_op": {}, "tables": []},
        "gate": {"errors": [], "blocked": [], "warnings": [], "groups": [], "truncated": 0},
        "tables": [],
        "dry_run": {"ok": False, "skipped": True, "error": None, "rows_loaded": {}},
    }


def _add_error(report: dict, kind: str, line: int, statement: str, message: str) -> None:
    if len(report["errors"]) >= MAX_ERRORS:
        report["errors_truncated"] += 1
        return
    entry = {"kind": kind, "line": line, "statement": _clip(statement, 200), "message": _clip(message)}
    fix = hints.fix_for(message) if len(report["errors"]) < MAX_FIXES else None   # keeps the stored report small
    if fix:
        entry["fix"] = fix
    report["errors"].append(entry)


def _ignored(report: dict, entries: list[str]) -> None:
    for e in entries:
        if len(report["ignored"]) >= MAX_IGNORED:
            report["ignored_truncated"] += 1
            continue
        head, _, rest = e.partition(": ")
        try:
            line = int(head.removeprefix("line "))
        except ValueError:
            line, rest = 0, e
        report["ignored"].append({"line": line, "statement": rest})


def _summary(ops: list[dict]) -> dict:
    from gate.operations import affected_tables
    try:
        names = sorted(set(affected_tables(ops)))
    except (KeyError, TypeError):
        names = []
    return {"total": len(ops), "by_op": dict(Counter(o.get("op") for o in ops)), "tables": names}


# ---------------------------------------------------------------- orphans

def _normalizer(type_: str | None):
    base = (type_ or "").split("(")[0].strip().lower()
    if base in INT_TYPES:
        def norm(v):
            try:
                return int(v.strip())
            except ValueError:
                return v
        return norm
    if base == "numeric":
        def norm(v):
            try:
                return Decimal(v.strip()).normalize()
            except InvalidOperation:
                return v
        return norm
    if base in CHAR_TYPES:  # char(n) semantics: trailing blanks are not significant
        return lambda v: str(v).rstrip()
    if base == "uuid":  # uuid input is case-insensitive and ignores surrounding blanks
        return lambda v: str(v).strip().lower()
    return lambda v: v


def _key_type(ops: list[dict], state: dict, table: str, column: str) -> str | None:
    for o in ops:
        if o.get("op") == "create_table" and o.get("name") == table:
            for c in o.get("columns", []):
                if c.get("name") == column:
                    return c.get("type")
    return (state.get(table, {}).get("columns", {}).get(column) or {}).get("type")


def _parent_keys(parent: str, key: str, ops, bulks, parsed, state, norm, schema: str = "master") -> set:
    keys: set = set()
    if key in state.get(parent, {}).get("columns", {}):
        with ro_connection() as conn:
            # a ref may name its parent as the SQL does ("crm.district"); it is read from the script's own schema
            q = sql.SQL("SELECT {}::text AS k FROM {} WHERE {} IS NOT NULL").format(
                sql.Identifier(key), sqlgen.tbl(parent.rsplit(".", 1)[-1], schema), sql.Identifier(key))
            for r in conn.execute(q):
                keys.add(norm(r["k"]))
    for b in bulks:
        if b["table"] == parent and key in b["columns"]:
            stream = parsed.streams[b["source"]["stream"]]
            i = stream.columns.index(b["source"]["columns"][b["columns"].index(key)])
            for row in stream.rows():
                v = row[i]
                if v is not None and v != "":
                    keys.add(norm(v))
    return keys


def _orphans(report: dict, ops: list[dict], parsed, state: dict, schema: str = "master") -> None:
    bulks = [o for o in ops if o.get("op") == "bulk_insert"]
    cache: dict[tuple[str, str], set] = {}
    for b in bulks:
        entry = {"name": b["table"], "source": b["source"]["stream"], "rows": b["expected_rows"],
                 "orphans": 0, "sample_orphans": []}
        report["tables"].append(entry)
        stream = parsed.streams[b["source"]["stream"]]
        checks = []
        for r in b.get("refs", []):
            col = b["source"]["columns"][b["columns"].index(r["source_column"])]
            norm = _normalizer(_key_type(ops, state, r["parent_table"], r["parent_key"]))
            ck = (r["parent_table"], r["parent_key"])
            if ck not in cache:
                cache[ck] = _parent_keys(*ck, ops, bulks, parsed, state, norm, schema)
            checks.append((stream.columns.index(col), col, cache[ck], norm, f"{ck[0]}.{ck[1]}"))
        if not checks:
            continue
        for n, (line, row) in enumerate(stream.numbered_rows(), 1):
            for i, col, keys, norm, parent in checks:
                v = row[i]
                if v is None or v == "" or norm(v) in keys:
                    continue
                entry["orphans"] += 1
                if len(entry["sample_orphans"]) < MAX_SAMPLES:
                    entry["sample_orphans"].append(
                        {"line": line, "row": n, "column": col, "value": _clip(v, 200), "parent": parent})


# ---------------------------------------------------------------- main

def validate(script: Script, mapping: dict | None, schema: str | None = None, progress=None, *, user=None) -> dict:
    """`progress` is a scripts.progress.Progress, or a callable told reading, parsing, checking, dry_run.

    `schema=None` means "the one the file names, if it is a database here, else master" (see `_resolve_schema`);
    a schema the person gave always wins. The report says which was used and why (`schema_source`).

    With `user` (the person validating), a database the file names that they cannot reach counts as one that does
    not exist here, and they need editor on the database used: checked right after parsing, before anything of
    that database is read (structure, rows, dry run). Without it the run is not access-checked (callers that
    have already checked, such as an import run's Critic)."""
    if schema is not None:
        if user is not None:
            from accounts import access

            access.require(user, schema, "editor")
        introspect.require_managed(schema)
    report = _new_report(script)
    report["schema"] = schema or "master"
    report["schema_source"] = "chosen" if schema is not None else "default"
    report["detected_schema"] = None
    kept = (script.mapping, (script.report or {}).get("validated_schema", "master"))
    if script.status in (Script.Status.SUBMITTED, Script.Status.EXPIRED):
        _add_error(report, "storage", 0, "",
                   f"script #{script.pk} is {script.status}; only uploaded or validated scripts can be validated")
        report["ok"] = False
        _save(script, report, kept)
        return report
    try:
        _run(report, script, mapping, schema, as_progress(progress), user=user)
    except Exception as exc:  # last resort: never crash, report a failed run instead
        _add_error(report, "rows", 0, "", f"unexpected error: {_clip(exc)}")
        report["dry_run"] = {"ok": False, "skipped": report["dry_run"]["skipped"],
                             "error": f"unexpected: {type(exc).__name__}: {exc}", "rows_loaded": {}}
    report["gate"]["groups"] = _group_gate(report["gate"])
    report["ok"] = (not report["errors"] and not report["errors_truncated"] and not report["gate"]["errors"]
                    and not report["gate"]["blocked"] and all(t["orphans"] == 0 for t in report["tables"])
                    and report["dry_run"]["ok"])
    report["summary"] = _summary_line(report)
    _save(script, report, kept)
    return report


def _save(script: Script, report: dict, kept: tuple) -> None:
    fields = ["report", "mapping"]
    if report["ok"]:
        report["validated_schema"] = report["schema"]
    elif script.status == Script.Status.VALIDATED:
        # a failed run never replaces what passed: keep the validated mapping and schema for submit
        script.mapping, report["validated_schema"] = kept
    # a submit may have committed while this check ran: never write over a script that is no longer open
    with transaction.atomic():
        now = Script.objects.select_for_update().filter(pk=script.pk).values("status", "report").first()
        if now is None or now["status"] in (Script.Status.SUBMITTED, Script.Status.EXPIRED):
            return
        script.report = report
        # validated -> uploaded on failure was reverted by review: never downgrade a validated script
        if script.status == Script.Status.UPLOADED or (script.status == Script.Status.VALIDATED and report["ok"]):
            script.status = Script.Status.VALIDATED if report["ok"] else Script.Status.UPLOADED
            fields.append("status")
        script.save(update_fields=fields)


def _resolve_schema(report: dict, parsed, requested: str | None, user=None) -> str:
    """Which database to check against: the person's choice, else the one the file names (when it is managed
    and, with `user`, one they can read: a database they cannot reach is treated like one that does not exist)."""
    report["detected_schema"] = parsed.schema
    if requested is not None:
        return requested
    if parsed.schema and parsed.schema in {m["name"] for m in introspect.managed_schemas()}:
        from accounts import access

        if user is None or access.can(user, parsed.schema, "viewer"):
            report["schema"], report["schema_source"] = parsed.schema, "detected"
            return parsed.schema
    return "master"


def _may_use(report: dict, user, schema: str) -> bool:
    """With `user`: editor on `schema`, or an error in the report (the role text, or the unknown-database text
    when even master is out of reach). Called before anything of that database is read."""
    if user is None:
        return True
    from accounts import access

    try:
        access.require(user, schema, "editor")
    except (access.AccessDenied, introspect.UnknownSchema) as exc:
        _add_error(report, "access", 0, "", str(exc))
        return False
    return True


def _views_reach(report: dict, user, ops: list[dict], schema: str) -> bool:
    """With `user`: every view query may name or read only databases where they are editor, else an "access"
    error (the unknown-database text for one they cannot reach, the same as for a missing one). Before the
    gate and the dry run."""
    if user is None:
        return True
    from schema import isolation

    for where, q in isolation.view_queries(ops):
        problem = isolation.reach_problem(user, q, "editor", schema=schema)
        if problem:
            _add_error(report, "access", 0, q, f"{where}: {problem[1]}")
            return False
    return True


def _run(report: dict, script: Script, mapping: dict | None, schema: str | None, track,
         *, user=None) -> None:
    if mapping is not None:
        script.mapping = mapping
        report["mapping_used"] = "given"
    track.stage("reading", total=script.size)
    try:
        text = storage.read_text(script, on_bytes=track.advance)
    except storage.ScriptError as exc:
        _add_error(report, "storage", 0, "", str(exc))
        return

    track.stage("parsing", total=len(text.removeprefix("\ufeff").replace("\r\n", "\n")))
    parsed = parse_script(text, on_pos=lambda done, total: track.advance(done))
    track.log(f"Parsed {parsed.statements:,} statements" if parsed.statements else "Parsed the file")
    count_rows(parsed, track, verb="Checked")
    report["statements"] = parsed.statements
    _ignored(report, parsed.ignored)
    report["skipped"] = parsed.skipped[:MAX_IGNORED]
    report["skipped_truncated"] = max(0, len(parsed.skipped) - MAX_IGNORED)
    if not parsed.errors and not parsed.ops and not parsed.streams:
        _add_error(report, "parse", 0, "", "Nothing to import: the file has no tables or rows.")
        return
    if parsed.errors:
        for e in parsed.errors:
            _add_error(report, "parse", e.line, e.statement, e.message)
        return

    schema = _resolve_schema(report, parsed, schema, user)
    if not _may_use(report, user, schema):
        return
    track.stage("checking")
    state = introspect.snapshot(schema)
    external = introspect.external_state(state, schema)  # tables the script does not create (external refs)
    if mapping is None:
        mapping = suggest_mapping(parsed)
        script.mapping = mapping
        report["mapping_used"] = "suggested"
    mapped = apply_mapping(parsed, mapping, external)
    if mapped.issues:
        for i in mapped.issues:
            # line 0 = a mapping problem (statement is the mapping path); otherwise a bad data row
            _add_error(report, "mapping" if i.line == 0 else "rows", i.line, i.statement, i.message)
        return
    ops = bind_script(mapped.ops, script.pk)
    report["ops_summary"] = _summary(ops)
    if not _views_reach(report, user, ops, schema):
        return

    limits = get_config()["limits"]
    max_ops = limits["maxOpsPerScript"]
    if len(ops) > max_ops:
        _add_error(report, "rows", 0, "",
                   f"script has {len(ops)} operations, above the limit maxOpsPerScript ({max_ops})")
        return
    rules = rule_service.active_rules()
    res, ops, adjusted = autofix.run_gate(
        ops, state, rules, bool(get_config().get("scripts", {}).get("autoFix", True)),
        actor=script.owner.email, max_ops=max_ops, allow_bulk=True, schema=schema)
    report["adjusted"] = adjusted
    gate = report["gate"]
    for e in res.errors:
        _gate_add(gate, "errors", _clip(e))
    for v in res.violations:
        _gate_add(gate, "blocked" if v["severity"] == "block" else "warnings", v)

    track.stage("linking")
    try:
        # external parents are in `external`, keyed "<schema>.<table>": merge so their live rows count
        _orphans(report, ops, parsed, {**state, **external}, schema)
    except RowStreamError as exc:  # apply_mapping already read every stream, so this is unexpected
        _add_error(report, "rows", exc.issue.line, exc.issue.statement, exc.issue.message)
        return

    if res.blocked or any(t["orphans"] for t in report["tables"]):
        return
    track.stage("dry_run", total=sum(o["expected_rows"] for o in res.operations if o["op"] == "bulk_insert"))
    dry = report["dry_run"]
    dry["skipped"] = False
    try:
        executor.execute(res.operations, state, script.owner.email, max_rows=limits["maxRowsPerDataOp"],
                         rules=rules, row_source=make_row_source(script, parsed=parsed), dry_run=True,
                         schema=schema)
    except executor.ApplyError as exc:
        dry["error"] = _clip(exc)
        dry["safe_error"] = _clip(getattr(exc, "safe", None) or "the dry run failed")
        return
    dry["ok"] = True
    dry["rows_loaded"] = {o["table"]: o["expected_rows"] for o in res.operations if o["op"] == "bulk_insert"}


def _group_gate(gate: dict) -> list[dict]:
    """One entry per (rule, severity): how many hits, one example message and the rule's suggestion."""
    groups: dict[tuple, dict] = {}
    for key, severity in (("blocked", "block"), ("warnings", "warn")):
        for v in gate[key]:
            g = groups.setdefault((v.get("rule"), severity), {
                "rule": v.get("rule"), "severity": severity, "count": 0,
                "example": _clip(v.get("message", ""), 300), "suggestion": v.get("suggestion")})
            g["count"] += 1
    return list(groups.values())


def _summary_line(report: dict) -> str:
    """One plain line for a failed check: the first stage that failed and how much. Empty when ok."""
    if report["ok"]:
        return ""
    errs = report["errors"]
    if errs:
        kinds = sorted({e["kind"] for e in errs})
        more = f" (+{report['errors_truncated']} more)" if report["errors_truncated"] else ""
        return f"{len(errs)} problem(s) in the file ({', '.join(kinds)}); first: line {errs[0]['line']}: {errs[0]['message']}{more}"
    gate = report["gate"]
    if gate["errors"]:
        return f"{len(gate['errors'])} gate error(s); first: {gate['errors'][0]}"
    blocked = [g for g in gate.get("groups", []) if g["severity"] == "block"]
    if blocked:
        names = ", ".join(f"{g['rule']} x{g['count']}" for g in blocked[:5])
        return f"Blocked by {sum(g['count'] for g in blocked)} rule hit(s): {names}"
    orphans = sum(t["orphans"] for t in report["tables"])
    if orphans:
        return f"{orphans} row(s) point at a parent row that does not exist"
    dry = report["dry_run"]
    if not dry["ok"] and dry.get("error"):
        return f"The trial load failed: {dry.get('safe_error') or dry['error']}"
    return "The check failed without a reason; run it again"


def _gate_add(gate: dict, key: str, item) -> None:
    if len(gate["errors"]) + len(gate["blocked"]) + len(gate["warnings"]) >= MAX_VIOLATIONS:
        gate["truncated"] += 1
        return
    gate[key].append(item)
