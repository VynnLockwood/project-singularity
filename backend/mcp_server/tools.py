"""MCP tool logic as plain functions: (user, ...) -> JSON-able dict.

Kept apart from the MCP SDK on purpose: every rule (roles, the gate, approvals)
lives in the shared services, and this file only shapes inputs and outputs for
an AI client. The SDK adapter is in `app.py`.
"""
from __future__ import annotations

from approvals import service
from approvals.models import Change
from scripts import service as script_service, storage
from config.siconfig import get_config
from schema import introspect, query
from settings_app import services as rule_services
from settings_app import tunables

# Minimum role for each tool. Tools above a user's role are hidden from their client.
TOOL_ROLES = {
    "get_rules": "viewer",
    "get_rule_history": "viewer",
    "list_schemas": "viewer",
    "list_tables": "viewer",
    "describe_table": "viewer",
    "query": "viewer",
    "search_schema": "viewer",
    "suggest_query": "viewer",
    "match_data": "editor",          # for loading data (an editor's job); also bounds who drives the matcher
    "get_import_recipe": "editor",
    "propose_change": "editor",
    "propose_sql": "editor",
    "get_settings": "viewer",
    "propose_config_change": "editor",
    "list_users": "approver",
    "get_change": "editor",
    "whoami": "viewer",
    "approve_change": "editor",     # editors decide their own data changes; service.can_decide has the rules
    "reject_change": "editor",
    "list_pending": "editor",
    "submit_script": "editor",
    "validate_script": "editor",
    "get_script_syntax": "editor",
    "get_script": "editor",
    "list_changes": "viewer",
    "read_rows": "viewer",
    "export_schema": "viewer",     # with data: editor, checked in the tool like the REST endpoint
    "find_duplicates": "editor",
    "list_duplicates": "viewer",
    "get_duplicate": "viewer",
    "merge_duplicates": "editor",
    "dismiss_duplicate": "editor",
    "reopen_duplicate": "editor",
    "profile_column": "viewer",
    "lookup_options": "viewer",
    "create_backup": "approver",
    "list_backups": "approver",
    "revert_change": "approver",
    "reindex_search": "approver",
    "recheck_change": "editor",
    "begin_load": "editor",
    "append_rows": "editor",
    "finish_load": "editor",
    "get_load": "editor",
    "cancel_load": "editor",
    "get_audit_log": "approver",   # audit details can hold other people's prompts and emails
    "get_user_access": "admin",    # who can reach which database is an admin's to see and decide
    "set_user_access": "admin",
}

RANK = {"viewer": 0, "editor": 1, "approver": 2, "admin": 3, "owner": 4}

# What each newer tool is for, in the words an AI client reads. One text, used by both the MCP
# server (mcp_server/app.py) and the web chat (chat/toolspecs.py), so the two cannot drift apart.
# The operations the gate understands, as one text for every client that proposes changes (the MCP server's
# propose_change and the web chat's). Edit it here only.
OPERATIONS_HELP = (
    "Each operation is an object with an 'op': "
    "create_table{name,columns[{name,type,nullable?,unique?,default?,comment?,references?{table,column?}}],comment?}, "
    "add_column{table,column}, rename_table{table,new_name}, rename_column{table,column,new_name}, "
    "alter_column_type{table,column,type}, set_column_comment{table,column,comment}, add_index{table,columns,unique?}, "
    "add_unique{table,columns}, add_foreign_key{table,column,ref_table,ref_column?,on_delete?(restrict|cascade|set null|no action)}, "
    "add_check{table,name,expression}, set_table_comment{table,comment}, "
    "set_column_default{table,column,default}, drop_column_default{table,column}, "
    "set_not_null{table,column} (refused while the column holds NULLs), drop_not_null{table,column}, "
    "create_view{name,query,comment?} (one read-only SELECT over this database's tables), drop_view{name,reason}, "
    "create_enum{name,values[]} (then use the name as a column type), add_enum_value{name,value}, drop_enum{name,reason}, "
    "drop_column{table,column,reason}, drop_table{table,reason}, drop_index{name,reason}, drop_constraint{table,name,reason}, "
    "insert_rows{table,rows[]} (a few hundred rows at most: for more use begin_load, append_rows, finish_load), update_rows{table,where{},set{}}, deactivate_rows{table,where{}}, "
    "delete_rows{table,where{},reason} (real deletion; prefer deactivate_rows), "
    "upsert_rows{table,key[],columns[],rows[]} (insert, or overwrite 'columns' when the key exists; the key must be a unique key). "
    "Database-level operations: create_schema{name,comment?}, rename_schema{schema,new_name}, drop_schema{schema,reason}, "
    "move_table{table,from_schema,to_schema}. These go alone, in their own change; a 'database' is a Postgres schema. "
    "Every other operation acts on the `schema` argument (default master). "
    "(bulk_insert exists but is produced by script intake only; never write it yourself, the gate refuses it.) "
    "Types: text, integer, bigint, smallint, boolean, date, timestamptz, timestamp, uuid, jsonb, real, "
    "double precision, numeric, numeric(p,s), varchar(n), or the name of an enum made with create_enum. "
    "Audit columns are added automatically."
)

# One example per newer operation, returned by get_rules so a client can copy the exact shape.
OPERATION_EXAMPLES = {
    "set_column_default": {"op": "set_column_default", "table": "customer", "column": "status", "default": "new"},
    "drop_column_default": {"op": "drop_column_default", "table": "customer", "column": "status"},
    "set_not_null": {"op": "set_not_null", "table": "customer", "column": "name"},
    "drop_not_null": {"op": "drop_not_null", "table": "customer", "column": "name"},
    "create_view": {"op": "create_view", "name": "active_customer", "query": "SELECT id, name FROM customer WHERE is_active",
                    "comment": "customers still active"},
    "drop_view": {"op": "drop_view", "name": "active_customer", "reason": "replaced by a report"},
    "create_enum": {"op": "create_enum", "name": "customer_status", "values": ["new", "active", "closed"]},
    "add_enum_value": {"op": "add_enum_value", "name": "customer_status", "value": "paused"},
    "drop_enum": {"op": "drop_enum", "name": "customer_status", "reason": "no column uses it"},
    "delete_rows": {"op": "delete_rows", "table": "customer", "where": {"code": ["C-9"]}, "reason": "created by mistake"},
    "upsert_rows": {"op": "upsert_rows", "table": "customer", "key": ["code"], "columns": ["name"],
                    "rows": [{"code": "C-1", "name": "Acme"}]},
    "move_table": {"op": "move_table", "table": "customer", "from_schema": "master", "to_schema": "crm"},
}


DESCRIPTIONS = {
    "propose_sql": (
        "Propose raw SQL for one database (schema, default master) when no propose_change operation fits "
        "(functions, triggers, grants, bulk updates, anything else). Minimum role: editor. The rules are NOT checked, "
        "the SQL is dry-run (nothing changes) and waits for an approver, who approves it in the web app: you cannot "
        "approve it, even for an approver. It runs in one transaction after a backup and cannot be undone automatically. "
        "Qualify table names with the database name. Give a clear 'reason' (at least 10 characters): the approver reads it. "
        "Not allowed: transaction control, SET ROLE, COPY, schema and role DDL, CONCURRENTLY, VACUUM, extensions."
    ),
    "list_changes": (
        "History of proposed changes, newest first: pending, applied, rejected, failed or stale. Filter by status, "
        "kind (schema, data, config), schema, or mine=true for your own. Summaries only; call get_change for the diff."
    ),
    "get_user_access": (
        "Admins only. Which databases one person (by email) can reach: their stored grants ({schema, role}; schema "
        "'*' means all databases, role 'none' on a database denies it under '*'; 'stale' marks a grant for a "
        "database that no longer exists), their global role (cap: no grant takes effect above it) and 'databases', "
        "each database they reach with their effective level. Admins reach every database without grants."
    ),
    "set_user_access": (
        "Admins only. Replace ALL of one person's database grants with 'grants', a list of {schema, role}: schema is "
        "a database name or '*' for all databases (present and future); role is viewer, editor or approver, or none "
        "to deny one database under '*' ('*' itself cannot be none). Never above their global role; admins need no "
        "grants. Send the full list (call get_user_access first and edit it): anything left out is removed; [] "
        "removes all access. Applied at once, an admin's decision like on the web Users page, and audited as "
        "access.changed (via mcp); the person's open sessions reconnect with the new access. Returns the grants "
        "before and after. To widen someone beyond their global role, change the role first (propose_config_change "
        "set_user_role): a promotion raises a '*' grant that matched the old role, recorded as access_star_raised "
        "on the user.role_changed audit entry, not as access.changed. Confirm with the person before calling."
    ),
    "get_audit_log": (
        "Who did what and when (approvers only): sign-ins, proposals, decisions, exports, settings changes. "
        "Filter by action or by actor email."
    ),
    "read_rows": (
        "Read rows of one table, a page at a time, without writing SQL: offset, limit (max 200), sort, direction "
        "(asc or desc), filters {column: text contained}, include_inactive. Returns the total and whether more "
        "rows remain. For joins or aggregates use query."
    ),
    "export_schema": (
        "A database (schema) as Postgres SQL: the structure, and the data too with include_data=true (editors). "
        "Returned inline up to a size limit; when 'truncated' is true, tell the user to download the full file in "
        "the web app. A bad row never stops the export: it is left out, listed as a '-- ROW ERROR' comment, and the "
        "result carries rows_exported, rows_failed and errors (table, row, reason)."
    ),
    "find_duplicates": (
        "Scan one table for records that look like the same thing (fuzzy match on its text columns, or on the "
        "'fields' you name). Returns the scan summary and the open groups."
    ),
    "list_duplicates": (
        "Duplicate groups already found, by table and status: open (the default), dismissed, merge_pending or merged. "
        "Pass status=null for all."
    ),
    "get_duplicate": "The records of one duplicate group side by side, and the tables that reference them.",
    "merge_duplicates": (
        "Propose merging a group into one surviving record: references move to the survivor and the other records "
        "are deactivated. This is a data change and goes through approval. Show the user the records first "
        "(get_duplicate) and ask which one to keep."
    ),
    "get_rule_history": (
        "Version history of one gate rule, newest first: version, action, the rule as it was, who changed it and when. "
        "To undo a rule change, call propose_config_change with {\"op\":\"rollback_rule\",\"name\":<rule>,\"version\":<n>}."
    ),
    "dismiss_duplicate": "Mark a group as not duplicates, so a scan does not bring it back.",
    "profile_column": (
        "What is in one column: total rows (active only), null count, distinct count, min and max (for numbers, text, dates), "
        "and the 10 most common values with counts (cut at 80 characters). Look before you add a constraint, a type change or a "
        "reference, so the data you are about to constrain does not surprise the change."
    ),
    "lookup_options": (
        "id and label pairs of a table you want to reference, optionally filtered by text in the label (q, default all, "
        "limit default 100). Use it to find the id to write into a foreign key column instead of guessing."
    ),
    "create_backup": (
        "Take a backup (pg_dump, custom format) of one database (schema, default master) into the server's backup folder. "
        "Minimum role: approver. It blocks until pg_dump finishes (up to 10 minutes for a big database). Old backups are "
        "pruned by the configured retention. There is no restore tool: a person restores in the web app or with pg_restore."
    ),
    "list_backups": "The backups in the server's backup folder, newest first (approvers only). Optional: only one database's.",
    "reopen_duplicate": (
        "Bring a dismissed duplicate group back to open, for when it was dismissed by mistake. Only dismissed groups "
        "can be reopened; a merged or merge-pending group cannot."
    ),
    "revert_change": (
        "Undo an applied change by applying its stored reverse (approvers only). Changes that dropped something "
        "cannot be undone this way; the error says so."
    ),
    "reindex_search": (
        "Refresh the schema search index (approvers). It runs by itself after schema changes; use rebuild=true only "
        "when search results look wrong."
    ),
    "begin_load": (
        "Start loading MORE ROWS than propose_change takes (thousands to 100,000) into an EXISTING table, yourself, "
        "from this chat: begin_load, then append_rows once per chunk, then finish_load. Never ask the person to run the "
        "insert. begin_load(table, columns, schema?, refs?) returns a load_id and the limits. columns are the CSV "
        "columns in order. Optional refs fill a foreign key from a parent business key: [{column: 'province_id', "
        "parent_table: 'province', parent_key: 'code', source_column: 'province_code'}] (source_column is a CSV column "
        "that is not a real column). Minimum role: editor."
    ),
    "append_rows": (
        "Send one chunk of rows for a load (about 2,000 rows per call; see the limits from begin_load). csv is "
        "header-less RFC 4180 text, columns in the begin_load order; an unquoted empty field is NULL, a quoted empty "
        "field \"\" is the empty string. seq starts at 1 and goes up by one per accepted chunk; if a call fails or "
        "times out, resend the SAME seq with the SAME content: it is safe. A bad chunk is refused whole with "
        "problems [{row, column, value, message}] (row counts from the first row of the whole load): fix it and "
        "resend the same seq. Nothing is written to the database until finish_load."
    ),
    "finish_load": (
        "Close a load and submit it as ONE approvable change (the same checks as submit_script: rules gate, foreign "
        "keys, a rolled-back dry run). Returns change_id and next steps. If ok is false the report lists problems with "
        "row numbers and the load stays open: you can cancel_load and start again, or fix the table and finish again. "
        "Calling it twice returns the same change."
    ),
    "get_load": "Status of a load: open, finished, cancelled or expired, the next seq expected, rows so far, and the change id once finished.",
    "cancel_load": "Throw away an open load and its staged rows. Nothing was written to the database.",
    "recheck_change": "Run the gate again on a stale change, after the schema or the rules moved.",
    "match_data": (
        "Before you design how a spreadsheet you already have loads into a database: send one sheet's headers and "
        "rows (a sample: at most 5,000 rows and 100,000 cells, no row wider than the headers; cells as text, numbers "
        "or null, each cut to 500 characters) and get the local services' view. 'sheet' names the sheet (default "
        "data); 'max_rows' only lowers the row cap. Returns per column the profile (type, share, pattern, up to 5 "
        "samples, notes, convert hint, empty and distinct counts), the Matcher's best 3 tables and best 3 columns per "
        "header (scores), parent-table refs, and with row_match (default true, and only when the operator allows it) "
        "which rows already exist (exact business key) or may exist (name match). Row numbers: the first data row you "
        "sent is 1 (the header is not counted). Also the saved recipe for this one-sheet file shape, re-keyed to "
        "'sheet' (for a workbook call get_import_recipe with sheets), and searchOffline when columns were matched by "
        "name only. Read-only: nothing is stored. Then design the mapping yourself and load with submit_script or "
        "begin_load (editor role, like this tool)."
    ),
    "get_import_recipe": (
        "The approved mapping and filters saved for a file with these headers (order and case do not matter) in "
        "one database, or null, plus the headers' fingerprint. Send each sheet's header row as the file's first "
        "non-empty row, without empty trailing columns; for a workbook pass sheets: one header list per sheet. The "
        "recipe is keyed by the sheet names of the file it was approved for (match_data re-keys it to the sheet you send)."
    ),
}

IMPORTING = {
    "when": "You have a person's spreadsheet (you read it) and must load it into tables.",
    "steps": [
        ("match_data(schema, headers, rows: a sample) and get_import_recipe: what exists, which tables and columns "
         "fit, which rows are already there, and a saved mapping if there is one"),
        "design the mapping yourself (target tables, columns, conversions, refs, which rows to skip)",
        ("submit it through the gate: begin_load, append_rows, finish_load for many rows, or submit_script or "
         "propose_change for a few; show the person the change before approve_change"),
    ],
}


class ToolFailure(Exception):
    """An error the AI should see and can act on."""


def allowed(user, tool: str) -> bool:
    need = TOOL_ROLES.get(tool)
    if tool == "propose_sql" and not get_config()["sql"]["enabled"]:
        return False
    return need is not None and user is not None and user.rank >= RANK[need]


def clamp(value, default: int, maximum: int) -> int:
    """A list size an AI asked for, made safe: nonsense and anything below 1 give `default`, too much gives `maximum`."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return default
    return min(value, maximum)


BULK_LOADING = {
    "when": "More rows than insert_rows should carry (more than a few hundred): load them yourself with these tools. "
            "Do not hand the insert to the person.",
    "steps": [
        "begin_load(table, columns) -> load_id and limits",
        "append_rows(load_id, seq=1, csv) ... seq=2, 3, ... about 2,000 rows each",
        "finish_load(load_id) -> change_id; show the person the change and ask before approve_change",
    ],
    "csv": "No header row. Columns in begin_load order. Quote a field with \" when it holds a comma, quote or newline; "
           "double a quote inside as \"\". An unquoted empty field is NULL; \"\" is the empty string.",
    "retry": "If a call fails or times out, resend the same seq and same content: it is safe.",
    "example": {"begin_load": {"table": "customer", "columns": ["code", "name_en"]},
                "append_rows": {"load_id": 7, "seq": 1, "csv": "C-1,Acme\nC-2,\"Smith, Jones\"\n"}},
}


def get_rules(user) -> dict:
    return {
        "instructions": (
            "Follow these rules when you design tables and columns. Rules with severity 'block' reject a "
            "change; 'warn' rules are shown to the reviewer. The gate checks every proposal again."
        ),
        "operations": OPERATION_EXAMPLES,
        "bulk_loading": BULK_LOADING,
        "importing_a_spreadsheet": IMPORTING,
        "rules": [
            {k: r[k] for k in ("name", "type", "severity", "description", "params")}
            for r in rule_services.active_rules() if r["enabled"]
        ],
    }


def get_rule_history(user, rule: str) -> dict:
    from settings_app.models import Rule

    r = Rule.objects.filter(name=rule).first() if isinstance(rule, str) else None
    if r is None:
        raise ToolFailure(f"No rule named {rule!r}. Call get_rules or get_settings to see the rules.")
    return {
        "rule": r.name, "current_version": r.version,
        "versions": [
            {"version": v.version, "action": v.action, "snapshot": v.snapshot,
             "changed_by": v.changed_by.email if v.changed_by_id else None, "created_at": v.created_at.isoformat()}
            for v in r.versions.select_related("changed_by")
        ],
    }


def get_settings(user) -> dict:
    """The quality settings, every rule (including switched-off ones) and how to change them."""
    return {
        "instructions": (
            "These are the important knobs. To change any of them call propose_config_change; the change waits for an "
            "approver in the approval queue, so tell the user it is pending and who can approve it."
        ),
        "settings": [{k: t[k] for k in ("key", "label", "help", "kind", "min", "max", "default", "value", "overridden", "options") if k in t}
                     for t in tunables.describe()],
        "rules": [{k: r[k] for k in ("name", "type", "severity", "enabled", "description", "params")} for r in rule_services.active_rules()],
    }


def list_users(user) -> dict:
    from accounts.models import User

    return {"users": [{"email": u.email, "name": f"{u.first_name} {u.last_name}".strip(), "role": u.role, "active": u.is_active}
                      for u in User.objects.order_by("email")]}


def _access_target(user, email):
    """The user an admin's access tool acts on. Refuses a non-admin first, so nobody else can probe emails."""
    from accounts import services as account_services

    if not (user is not None and user.is_active and user.can_admin):
        raise ToolFailure("only admins can manage users")
    try:
        canon = account_services.normalize_email(email)
    except account_services.UserManagementDenied:
        canon = None
    target = account_services.find_user_by_email(canon) if canon else None
    if target is None:
        raise ToolFailure(f"no user with email {email!r}")  # the same text as set_user_role's lookup
    return target


def _access_view(target, stored: dict) -> dict:
    from accounts import access

    return {"email": target.email, "role": str(target.role), "cap": stored["cap"], "grants": stored["grants"],
            "databases": access.effective_schemas(target)}


def get_user_access(user, email: str) -> dict:
    """A person's database grants (as stored, `*` first) and the databases they reach with the level on each."""
    from accounts import services as account_services

    target = _access_target(user, email)
    return _access_view(target, account_services.user_access(target))


def set_user_access(user, email: str, grants: list) -> dict:
    """Replace all of a person's grants at once (an admin's decision, applied directly, audited as access.changed
    with via mcp). Returns the grants before and after and the databases they now reach."""
    from accounts import services as account_services

    target = _access_target(user, email)
    before = account_services.user_access(target)["grants"]
    try:
        after = account_services.set_user_access(user, target, grants, via="mcp")
    except account_services.UserManagementDenied as exc:
        raise ToolFailure(str(exc)) from exc
    strip = [{k: g[k] for k in ("schema", "role")} for g in before]
    out = _access_view(target, after)
    return {"email": out["email"], "role": out["role"], "cap": out["cap"], "before": before,
            "after": out["grants"], "changed": strip != out["grants"], "databases": out["databases"]}


def propose_config_change(user, operations: list, prompt: str = "", *, source: str = "mcp",
                          conversation_id: int | None = None) -> dict:
    from approvals import config_ops

    if not config_ops.is_config(operations):
        raise ToolFailure(f"operations must all be configuration operations: {sorted(config_ops.CONFIG_OPS)}")
    return propose_change(user, operations, prompt, source=source, conversation_id=conversation_id)


UNKNOWN_HINT = " Call list_schemas to see the databases."


def _reach(user, schema, level: str = "viewer", *, hint: str = UNKNOWN_HINT) -> str:
    """`access.require` for a tool's `schema` argument, first thing in the tool.

    A database the user cannot reach fails with the very text of a database that does not exist (plus `hint`,
    the tool's usual one); a readable database below `level` fails with the role refusal.
    """
    from accounts import access

    try:
        return access.require(user, schema, level)
    except introspect.UnknownSchema as exc:
        raise ToolFailure(f"{exc}{hint}") from exc
    except access.AccessDenied as exc:
        raise ToolFailure(str(exc)) from exc


def list_schemas(user) -> dict:
    """The databases (Postgres schemas) this user can read, `master` first; others are left out entirely."""
    from accounts import access

    schemas = access.readable_managed(user)
    if schemas or not user.is_active:
        return {"schemas": schemas}
    return {"schemas": [], "note": NO_DATABASES.format(role=user.role)}


NO_DATABASES = ("Your role is {role}, but you have no database access yet, which is a separate setting. Do not ask "
                "for a role change: ask an admin to open Users > Databases for your account (or call set_user_access).")


def whoami(user) -> dict:
    """The caller's role and databases as stored right now (not as the client's tool list remembers them)."""
    from accounts import access

    databases = access.effective_schemas(user)
    out = {"email": user.email, "role": str(user.role), "databases": databases,
           "can_approve_in": [d["name"] for d in databases if d["role"] in ("approver", "admin", "owner")],
           "note": "If a tool your role allows is missing, reconnect this MCP server: clients cache the tool list."}
    if not databases:
        out["note"] = NO_DATABASES.format(role=user.role)
    return out


def list_tables(user, schema: str = "master") -> dict:
    _reach(user, schema)
    try:
        return {"tables": introspect.list_tables(schema), "views": introspect.list_views(schema),
                "enums": introspect.list_enums(schema)}
    except introspect.UnknownSchema as exc:
        raise ToolFailure(f"{exc} Call list_schemas to see the databases.") from exc


def describe_table(user, table: str, schema: str = "master") -> dict:
    _reach(user, schema)
    try:
        d = introspect.describe_table(table, schema)
    except introspect.UnknownSchema as exc:
        raise ToolFailure(f"{exc} Call list_schemas to see the databases.") from exc
    if d is None:
        raise ToolFailure(f"table {table!r} does not exist in {schema!r}. Call list_tables to see what exists.")
    return d


def run_query(user, sql: str, limit: int | None = None, schema: str = "master") -> dict:
    _reach(user, schema, hint="")   # query's unknown-schema text has never carried the hint
    limits = get_config()["limits"]
    cap = limits["maxQueryRows"]
    try:
        return query.run_select(sql, user=user, limit=min(limit or cap, cap), timeout_ms=limits["queryTimeoutMs"],
                                schema=schema)
    except (query.QueryError, introspect.UnknownSchema) as exc:
        raise ToolFailure(str(exc)) from exc


def read_rows(user, table: str, schema: str = "master", offset: int = 0, limit: int | None = None,
              sort: str | None = None, direction: str = "asc", filters: dict | None = None,
              include_inactive: bool = False) -> dict:
    """One page of one table. `truncated` says whether rows remain after this page."""
    from schema import rows as rows_mod

    _reach(user, schema)
    if filters is not None and not isinstance(filters, dict):
        raise ToolFailure("filters must be an object of {column: text to look for}, for example {\"name_en\": \"buri\"}.")
    start = offset if isinstance(offset, int) and not isinstance(offset, bool) and offset > 0 else 0
    try:
        out = rows_mod.read_rows(table, offset=start, limit=clamp(limit, 50, rows_mod.MAX_PAGE), sort=sort or None,
                                 direction=direction, filters=filters, include_inactive=bool(include_inactive),
                                 schema=schema)
    except introspect.UnknownSchema as exc:
        raise ToolFailure(f"{exc} Call list_schemas to see the databases.") from exc
    except rows_mod.RowsError as exc:
        if exc.status == 404:
            raise ToolFailure(f"table {table!r} does not exist in {schema!r}. Call list_tables to see what exists.") from exc
        hint = " Call describe_table to see the columns." if "unknown column" in str(exc) else ""
        raise ToolFailure(f"{exc}.{hint}") from exc
    return {**out, "truncated": out["offset"] + len(out["rows"]) < out["total"]}


def _read_failure(exc, table: str, schema: str):
    if isinstance(exc, introspect.UnknownSchema):
        return ToolFailure(f"{exc} Call list_schemas to see the databases.")
    if exc.status == 404:
        return ToolFailure(f"table {table!r} does not exist in {schema!r}. Call list_tables to see what exists.")
    hint = " Call describe_table to see the columns." if "unknown column" in str(exc) else ""
    return ToolFailure(f"{exc}.{hint}")


def profile_column(user, table: str, column: str, schema: str = "master") -> dict:
    from schema import rows as rows_mod

    _reach(user, schema)
    try:
        return rows_mod.profile(table, column, schema=schema)
    except (introspect.UnknownSchema, rows_mod.RowsError) as exc:
        raise _read_failure(exc, table, schema) from exc


def lookup_options(user, table: str, q: str = "", limit: int | None = None, schema: str = "master") -> dict:
    from schema import rows as rows_mod

    _reach(user, schema)
    try:
        out = rows_mod.options(table, q=q if isinstance(q, str) else "", limit=clamp(limit, 100, rows_mod.MAX_PAGE), schema=schema)
    except (introspect.UnknownSchema, rows_mod.RowsError) as exc:
        raise _read_failure(exc, table, schema) from exc
    return {"label_column": out["labelColumn"], "truncated": out["truncated"], "options": out["options"]}


def reindex_search(user, rebuild: bool = False) -> dict:
    """Refresh the schema search index. It also runs by itself after every applied schema change."""
    from audit.models import record
    from search import indexer
    from search.embedder import SearchError

    try:
        result = indexer.reindex(rebuild=bool(rebuild))
    except SearchError as exc:
        raise ToolFailure(f"{exc}. The index was left as it was; try again later.") from exc
    record(user, "search.reindexed", details={**result, "via": "mcp"})
    return result


def cut_sql(text: bytes, cap: int) -> tuple[bytes, bool]:
    """Fit exported SQL under `cap` bytes without ever returning half a statement.

    Returns the text and whether it was cut. A cut lands after the last complete statement at or
    before the cap: a line ending in `;` outside a COPY block and outside a quoted string (a table
    comment may hold `;` and line breaks), or the `\\.` line that closes a COPY block. A COPY header
    and its rows count as one statement, so data is never cut in the middle.
    """
    if len(text) <= cap:
        return text, False
    safe = pos = 0
    in_copy = in_string = False
    for line in text[:cap].splitlines(keepends=True):
        pos += len(line)
        if not line.endswith(b"\n"):
            break                                   # the cap fell inside this line
        body = line.rstrip(b"\r\n")
        if in_copy:
            if body == b"\\.":
                in_copy, safe = False, pos
            continue
        opened_in_string = in_string
        if body.count(b"'") % 2:                    # a doubled '' inside a string keeps the count even
            in_string = not in_string
        if in_string:
            continue
        if not opened_in_string and body.startswith(b"COPY ") and body.endswith(b"FROM stdin;"):
            in_copy = True
        elif body.endswith(b";"):
            safe = pos
    return text[:safe], True


def export_schema(user, schema: str = "master", include_data: bool = False, *, max_bytes: int | None = None) -> dict:
    """A database as Postgres SQL, inline up to limits.maxInlineExportBytes (or `max_bytes`, if that is smaller)."""
    from audit.models import record
    from schema.dump_model import ExportError
    from schema.export import open_export

    schema = schema if isinstance(schema, str) else ""
    _reach(user, schema)   # first: a database the user cannot reach answers like a missing one
    if include_data and not user.can_edit:
        raise ToolFailure("exporting data needs the editor role. Call export_schema without include_data for the structure only.")
    if include_data:
        _reach(user, schema, "editor")
    limits = get_config()["limits"]
    cap = int(limits["maxInlineExportBytes"])
    if max_bytes is not None:
        cap = max(0, min(cap, int(max_bytes)))
    try:
        ex = open_export(schema, data=bool(include_data), cap=limits["maxExportRows"])
    except ExportError as exc:
        hint = " Call list_schemas to see the databases." if str(exc).lower().startswith("unknown schema") else ""
        raise ToolFailure(f"{exc}{hint}") from exc
    try:
        buf = bytearray()
        for chunk in ex.chunks():
            buf += chunk
            if len(buf) > cap:      # one byte over is enough to know it must be cut
                break
        name, counts = ex.filename(), ex.counts
        errors = [{"table": e["table"], "row": e["row"], "rows": e["rows"], "reason": e["reason"]}
                  for e in ex.errors[:100]]
        rows_failed, rows_exported = ex.rows_failed(), ex.rows_exported()
    finally:
        ex.close()
    text, truncated = cut_sql(bytes(buf), cap)
    record(user, "schema.export", schema, {"schema": schema, "data": bool(include_data), "counts": counts,
                                           "via": "mcp", "truncated": truncated,
                                           "rows_failed": rows_failed})
    sql_text = text.decode("utf-8", errors="replace")
    note = "Cut at the inline limit. Download the full file in the web app: Database, then Download SQL." if truncated else ""
    if rows_failed:
        note = (note + " " if note else "") + (
            f"{rows_failed} row(s) could not be exported and are left out; each is a '-- ROW ERROR' comment "
            "and the file ends with an EXPORT SUMMARY. See `errors`.")
    return {"filename": name, "sql": sql_text, "bytes": len(text), "truncated": truncated, "note": note,
            "rows_exported": rows_exported, "rows_failed": rows_failed, "errors": errors}


def _dup(fn):
    """Run a duplicates call, turning its errors into ones the AI can act on."""
    from duplicates import service as dup

    from accounts import access

    try:
        return fn(dup)
    except introspect.UnknownSchema as exc:
        raise ToolFailure(f"{exc} Call list_schemas to see the databases.") from exc
    except access.AccessDenied as exc:
        raise ToolFailure(str(exc)) from exc
    except dup.DuplicateError as exc:
        text = str(exc).rstrip(".")
        if text.lower().startswith("unknown schema"):
            hint = " Call list_schemas to see the databases."
        elif exc.status == 404 and "group" in text:
            hint = " Call list_duplicates to see the groups."
        elif exc.status == 404:
            hint = " Call list_tables to see what exists."
        else:
            hint = ""
        raise ToolFailure(f"{text}.{hint}") from exc


def find_duplicates(user, table: str, schema: str = "master", fields: list | None = None,
                    threshold: float | None = None) -> dict:
    """Scan one table for records that look like the same thing; returns the scan summary and the groups."""
    from audit.models import record

    if fields is not None and (not isinstance(fields, list) or not all(isinstance(f, str) for f in fields)):
        raise ToolFailure("fields must be a list of column names, for example [\"name\"]. Leave it out to use every text column.")
    _reach(user, schema if isinstance(schema, str) else "", "editor")   # before the table is looked at
    result = _dup(lambda dup: dup.scan(str(table), user, fields=fields, threshold=threshold, schema=schema))
    record(user, "duplicates.scanned", target=result["table"], details=result)
    groups = _dup(lambda dup: dup.list_groups(schema=schema, table=result["table"], status="open", user=user))
    return {**result, "groups_found": groups[:20], "truncated": result["truncated"] or len(groups) > 20}


def list_duplicates(user, table: str | None = None, schema: str = "master", status: str | None = "open",
                    limit: int | None = None) -> dict:
    cap = clamp(limit, 20, 100)
    groups = _dup(lambda dup: dup.list_groups(schema=schema, table=table or None, status=status or None, user=user))
    return {"groups": groups[:cap], "truncated": len(groups) > cap}


def get_duplicate(user, group_id: int) -> dict:
    from duplicates import service as dup

    g = _dup(lambda d: d.get_group(group_id, user))
    try:
        return dup.detail(g)
    except Exception as exc:  # the table was dropped or changed shape since the scan
        raise ToolFailure(
            f"the records of group #{g.pk} can no longer be read (table {g.table_name!r} changed or is gone). "
            f"Call dismiss_duplicate with group_id={g.pk}, or find_duplicates to scan again.") from exc


def merge_duplicates(user, group_id: int, survivor_id: int, *, source: str = "mcp",
                     conversation_id: int | None = None) -> dict:
    from duplicates import service as dup

    if not isinstance(survivor_id, int) or isinstance(survivor_id, bool):
        raise ToolFailure("survivor_id must be the id of the record to keep (one of the group's memberIds).")
    g = _dup(lambda d: d.get_group(group_id, user, "editor"))
    if dup.state(g) == "dismissed":
        raise ToolFailure(
            f"group #{g.pk} was dismissed as not duplicates, so it cannot be merged. If that was a mistake, the "
            f"call reopen_duplicate with group_id={g.pk}; find_duplicates will not bring a dismissed group back.")
    try:
        change = dup.propose_merge(g, survivor_id, user, source=source, conversation_id=conversation_id)
    except dup.DuplicateError as exc:
        if exc.status == 404:   # the table or its key is gone since the scan
            raise ToolFailure(
                f"the records of group #{g.pk} can no longer be read (table {g.table_name!r} changed or is gone). "
                f"Call dismiss_duplicate with group_id={g.pk}, or find_duplicates to scan again.") from exc
        raise ToolFailure(f"{str(exc).rstrip('.')}.") from exc
    return {"group": dup.summary(g), "change": _result(user, change)}


def dismiss_duplicate(user, group_id: int) -> dict:
    return _dup(lambda d: d.dismiss(d.get_group(group_id, user, "editor"), user))


def create_backup(user, schema: str = "master", label: str = "manual") -> dict:
    from audit.models import record
    from config.siconfig import get_config
    from schema import backup

    _reach(user, schema, "approver")
    try:
        path = backup.backup_schema(schema, label, get_config()["backups"]["retentionDays"])
    except introspect.UnknownSchema as exc:
        raise ToolFailure(f"{exc} Call list_schemas to see the databases.") from exc
    except backup.BackupError as exc:
        raise ToolFailure(f"backup failed, nothing was kept: {exc}") from exc
    record(user, "backup.created", target=path.name, details={"schema": schema})
    d = backup.describe(path)
    return {k: d[k] for k in ("file", "schema", "bytes", "created_at")}


def list_backups(user, schema: str | None = None) -> dict:
    from accounts import access
    from schema import backup

    if schema is not None and not isinstance(schema, str):
        raise ToolFailure("schema must be a database name, for example \"master\".")
    if schema:
        try:
            access.require(user, schema, "approver")
        except introspect.UnknownSchema:
            pass   # missing, hidden or dropped: the filtered list answers (empty; a dropped one only for admins)
        except access.AccessDenied as exc:
            raise ToolFailure(str(exc)) from exc
    return {"backups": backup.list_backups(user, schema or None)}


def reopen_duplicate(user, group_id: int) -> dict:
    return _dup(lambda d: d.reopen(d.get_group(group_id, user, "editor"), user))


def _why_not(user, change: Change) -> str:
    if change.kind == "config":
        return f"their role is {user.role}; a role change needs an admin, one touching an admin needs the god admin"
    names = ", ".join(sorted(service._databases(change))) or change.schema
    return f"their role is {user.role} and they need approver access on: {names}"


def _next_step(user, change: Change) -> str:
    if change.status == "rejected" and change.decided_by_id is None:
        if change.kind == "config":
            return "This configuration change is not valid. Read 'check.errors', fix the operations and call propose_config_change again."
        return "The gate blocked this change. Fix the problems in 'check' (use the suggestions) and call propose_change again."
    if change.status == "pending" and change.kind == "sql":
        who = ("The user is allowed to approve it themselves, but only in the web app (Activity > Queue)"
               if service.can_decide(user, change) else "An approver on this database must approve it in the web app")
        return (f"Raw SQL waits as change #{change.pk}. {who}; you cannot approve it over MCP, and no role change would "
                "alter that. It was dry-run only, the rules were not checked, and it cannot be undone automatically.")
    if change.status == "pending":
        if service.can_decide(user, change):
            return (
                "Show the user the 'diff' and any warnings, and ask them to confirm. Only after they say yes, "
                f"call approve_change with change_id={change.pk}."
            )
        return (
            f"This change needs an approver and the user cannot approve change #{change.pk} ({_why_not(user, change)}). "
            "Tell them it is waiting for someone who can."
        )
    if change.status == "applied":
        return "Done. The change was applied."
    if change.status == "stale":
        return f"The schema or rules changed since this was checked. Call recheck_change with change_id={change.pk} to run the gate again."
    if change.status == "failed":
        return "The database refused the change and nothing was changed. See 'error'."
    return ""


def _result(user, change: Change) -> dict:
    return {**service.serialize(change), "next": _next_step(user, change)}


def search_schema(user, query: str, limit: int | None = None, schema: str = "master") -> dict:
    from search import service as search_service
    from search.embedder import SearchError

    if schema != "*":
        _reach(user, schema, hint="")   # the tool's unknown-schema text has never carried the hint
    try:   # "*" = every database the user can read, filtered before the top-k cut
        return search_service.search(query, limit, None if schema == "*" else schema, user=user)
    except (SearchError, introspect.UnknownSchema) as exc:
        raise ToolFailure(str(exc)) from exc


def suggest_query(user, schema: str, comments: list[str], sql_context: str = "") -> dict:
    from iquery import suggest as iq

    _reach(user, schema, hint="")   # the tool's unknown-schema text has never carried the hint
    try:
        introspect.require_managed(schema)
        clean, ctx, _ = iq.clean_inputs(comments, sql_context)
        return iq.suggest(user, schema, clean, ctx)
    except (iq.SuggestError, introspect.UnknownSchema) as exc:
        raise ToolFailure(getattr(exc, "message", None) or str(exc)) from exc


MATCH_MAX_ROWS = 5_000      # rows match_data takes in one call: one sample, about one append_rows chunk
MATCH_MAX_COLUMNS = 500
MATCH_MAX_CELLS = 100_000   # rows x columns in one call
MATCH_MAX_CELL = 500        # characters kept per cell (and header): bounds the profiler and the name matcher
UNREADABLE = "(unreadable value)"


def _cell(value):
    """One spreadsheet cell as the file reader would give it: text cut to MATCH_MAX_CELL, or None when empty.
    Total: a value that cannot even be turned into text becomes UNREADABLE."""
    import json

    from intake.reader import _cell_text

    try:
        if isinstance(value, (dict, list, tuple)):
            value = json.dumps(value, ensure_ascii=False, default=str)
        text = _cell_text(value)
    except Exception:  # noqa: BLE001 - anything odd still becomes text
        try:
            text = str(value)
        except Exception:  # noqa: BLE001 - e.g. an int too long to print
            text = UNREADABLE
    return text[:MATCH_MAX_CELL] if text is not None else None


def _sheet_source(sheet, headers: list, rows: list) -> dict:
    """A reader-style Source from what the caller sent: headers named like the reader names them (blank ->
    column_N, repeats -> name_2), short rows padded, a column without header or values dropped. The caller has
    checked that no row is wider than the headers."""
    from intake.reader import Source, name_headers

    width = len(headers)
    labels = [_cell(h) for h in headers]
    cells = [[_cell(v) for v in r] + [None] * (width - len(r)) for r in rows]
    keep = [i for i in range(width) if labels[i] is not None or any(r[i] is not None for r in cells)]
    names, notes = name_headers([(i, labels[i]) for i in keep])
    name = (sheet.strip()[:100] if isinstance(sheet, str) else "") or "data"
    return Source(name=name, headers=names, rows=[[r[i] for i in keep] for r in cells], notes=notes, truncated=False)


def match_data(user, schema: str = "master", headers: list | None = None, rows: list | None = None, sheet: str = "data", row_match: bool = True,
               max_rows: int | None = None) -> dict:
    """Profile and match one sheet the caller already has, with the local Profiler, Matcher and recipes.
    Read-only: the rows are used for this answer only, never stored or logged."""
    from intake import design
    from intake import match as matcher
    from intake.profile import profile as profile_source

    _reach(user, schema if isinstance(schema, str) else "")
    if not isinstance(headers, list) or not headers:
        raise ToolFailure("headers must be a non-empty list of the sheet's column names, in order.")
    if len(headers) > MATCH_MAX_COLUMNS:
        raise ToolFailure(f"at most {MATCH_MAX_COLUMNS} columns per call; send the columns you need.")
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise ToolFailure("rows must be a list of rows, each a list of cell values in the order of headers.")
    cap = clamp(max_rows, MATCH_MAX_ROWS, MATCH_MAX_ROWS)
    sample = ("Send a smaller sample (the first rows, or a spread of them) to learn the mapping; then load the whole "
              "sheet with begin_load and append_rows, or submit_script.")
    if len(rows) > cap:
        raise ToolFailure(f"{len(rows)} rows is more than match_data takes ({cap}). {sample}")
    wide = next((n for n, r in enumerate(rows, 1) if len(r) > len(headers)), None)
    if wide is not None:
        raise ToolFailure(
            f"row {wide} has {len(rows[wide - 1])} cells but there are {len(headers)} header"
            f"{'s' if len(headers) != 1 else ''}: every row must have at most one cell per header, in header order "
            "(name a column without a header \"\" or null).")
    if len(rows) * len(headers) > MATCH_MAX_CELLS:
        raise ToolFailure(f"{len(rows)} rows x {len(headers)} columns is more than the {MATCH_MAX_CELLS} cells "
                          f"match_data takes. {sample}")
    src = _sheet_source(sheet, headers, rows)
    cfg = get_config()["import"]
    samples = min(int(cfg["sampleValues"]), design.MAX_SAMPLES)
    prof = profile_source(src, samples)
    m = matcher.match(schema, [src], [prof], bool(row_match) and bool(cfg["rowMatch"]))
    entry = m["sources"][src["name"]]
    recipe = matcher.rekey_recipe(m["recipe"], [src]) if m.get("recipe") else None
    return {
        "sheet": src["name"], "headers": src["headers"], "notes": src["notes"],
        "profile": {"rows": prof["rows"], "columns": prof["columns"]},
        "match": entry, "searchOffline": m["searchOffline"],
        "recipe": recipe, "fingerprint": matcher.fingerprint(src["headers"]),
        "next": IMPORTING["steps"][1:],
    }


def get_import_recipe(user, schema: str = "master", headers: list | None = None, sheets: list | None = None) -> dict:
    """The approved recipe (mapping and filters) saved for this file shape in this database, if any."""
    from intake import match as matcher
    from intake.reader import name_headers

    _reach(user, schema if isinstance(schema, str) else "")
    groups = []
    if headers is not None:
        groups.append(headers)
    if sheets is not None:
        if not isinstance(sheets, list):
            raise ToolFailure("sheets must be a list of header lists, one per sheet.")
        groups += sheets
    if not groups or not all(isinstance(g, list) for g in groups):
        raise ToolFailure("headers must be the sheet's column names as a list (or sheets: one header list per sheet).")
    names = []
    for g in groups:   # named per sheet like the file reader, then all sheets together, as an import run does
        names += name_headers([(i, _cell(h)) for i, h in enumerate(g)])[0]
    if not names:
        raise ToolFailure("headers is empty: send the sheet's column names.")
    return {"recipe": matcher._recipe(schema, [{"headers": names}]), "fingerprint": matcher.fingerprint(names)}


def propose_change(user, operations: list, prompt: str = "", *, source: str = "mcp",
                   conversation_id: int | None = None, schema: str = "master") -> dict:
    try:
        change = service.propose(user, operations, source=source, prompt=prompt[:10_000],
                                 conversation_id=conversation_id, schema=schema)
    except service.ChangeError as exc:
        raise ToolFailure(exc.message) from exc
    return _result(user, change)


def propose_sql(user, sql: str, reason: str, schema: str = "master", *, source: str = "mcp",
                conversation_id: int | None = None) -> dict:
    try:
        change = service.propose_sql(user, sql, reason, schema=schema, source=source, conversation_id=conversation_id)
    except service.ChangeError as exc:
        raise ToolFailure(exc.message) from exc
    return _result(user, change)


def get_change(user, change_id: int) -> dict:
    change = Change.objects.select_related("requester", "decided_by").filter(pk=change_id).first()
    if change is None or not service.can_see(user, change):
        raise ToolFailure(f"change #{change_id} does not exist")
    return _result(user, change)


def approve_change(user, change_id: int) -> dict:
    pending = Change.objects.filter(pk=change_id).values_list("kind", flat=True).first()
    if pending == "sql":
        raise ToolFailure("Raw SQL is approved by a person in the web app.")
    try:
        change = service.approve(user, change_id)
    except service.ChangeError as exc:
        raise ToolFailure(exc.message) from exc
    return _result(user, change)


def reject_change(user, change_id: int, note: str = "") -> dict:
    try:
        change = service.reject(user, change_id, note[:2000])
    except service.ChangeError as exc:
        raise ToolFailure(exc.message) from exc
    return _result(user, change)


def list_changes(user, status: str | None = None, kind: str | None = None, schema: str | None = None,
                 mine: bool = False, limit: int | None = None) -> dict:
    """History of proposed changes, newest first. Summaries only; get_change has the diff."""
    if schema is not None and not isinstance(schema, str):
        return {"changes": [], "truncated": False}
    items, more = service.list_changes(user, status=status if isinstance(status, str) else None,
                                       kind=kind if isinstance(kind, str) else None, schema=schema,
                                       mine=bool(mine), limit=clamp(limit, 20, 100))
    return {"changes": [service.serialize(c, detail=False) for c in items], "truncated": more}


def get_audit_log(user, action: str | None = None, actor: str | None = None, limit: int | None = None) -> dict:
    """Who did what and when (approvers only)."""
    from audit.models import as_dict, entries

    items, more = entries(action=action if isinstance(action, str) else None,
                          actor=actor if isinstance(actor, str) else None, limit=clamp(limit, 50, 200),
                          viewer=user)   # only entries about databases the user is approver on (or none)
    return {"entries": [as_dict(a) for a in items], "truncated": more}


def revert_change(user, change_id: int) -> dict:
    """Undo an applied change by applying its stored reverse operations."""
    try:
        return _result(user, service.revert(user, change_id))
    except service.ChangeError as exc:
        raise ToolFailure(exc.message) from exc


def recheck_change(user, change_id: int) -> dict:
    """Run the gate again on a stale change."""
    try:
        return _result(user, service.recheck(user, change_id))
    except service.ChangeError as exc:
        raise ToolFailure(exc.message) from exc


def list_pending(user) -> dict:
    items = service.pending_for(user).select_related("requester", "decided_by")[:50]
    return {"pending": [service.serialize(c, detail=False) for c in items]}





def submit_script(user, name: str, content: str, mapping: dict | None = None, schema: str | None = None) -> dict:
    """Upload + validate inline (<= maxInlineScriptBytes). Larger scripts: upload via API/UI, pass script_id."""
    from accounts import access
    from config.siconfig import get_config
    if schema is not None:
        _reach(user, schema, "editor")  # before uploading anything
    data = content.encode("utf-8")
    if len(data) > get_config()["limits"]["maxInlineScriptBytes"]:
        raise ToolFailure(
            f"inline script is {len(data)} bytes; the inline cap is {get_config()['limits']['maxInlineScriptBytes']}. "
            "Upload the file via the web UI or REST API, then call validate_script/get_script with its script_id.")
    try:
        script = script_service.upload(user, name, data)
        report = script_service.validate(user, script.pk, mapping, schema)
    except (storage.ScriptError, introspect.UnknownSchema, access.AccessDenied) as exc:
        raise ToolFailure(str(exc)) from exc
    out = {"script_id": script.pk, "report": _trim_report(report)}
    if report.get("ok"):
        try:
            change = script_service.submit(user, script.pk)
            out["change_id"] = change.pk
            out["next"] = _next_step(user, change)
        except (storage.ScriptError, introspect.UnknownSchema, access.AccessDenied) as exc:
            out["submit_error"] = str(exc)
    return out


def get_script_syntax(user) -> dict:
    """The exact syntax a script may use, the live rules, a template that passes, and a fix for each common error."""
    from scripts import syntax
    return syntax.get_script_syntax()


def validate_script(user, script_id: int, mapping: dict | None = None, schema: str | None = None) -> dict:
    from accounts import access

    try:
        report = script_service.validate(user, script_id, mapping, schema)
    except (storage.ScriptError, introspect.UnknownSchema, PermissionError, access.AccessDenied) as exc:
        raise ToolFailure(str(exc)) from exc
    return {"script_id": script_id, "report": _trim_report(report)}


def get_script(user, script_id: int) -> dict:
    """Own scripts; someone else's only for an approver on the database it was validated for (like the web)."""
    from accounts import access
    from scripts.models import Script
    s = Script.objects.filter(pk=script_id).exclude(kind="import").first()   # import runs' scripts: web only
    if script_service.hidden_from(user, s):
        raise ToolFailure(f"script #{script_id} does not exist")
    try:
        script_service.check_reach(user, s)
    except (PermissionError, access.AccessDenied, introspect.UnknownSchema) as exc:
        raise ToolFailure(str(exc)) from exc
    return {"id": s.pk, "name": s.name, "size": s.size, "status": s.status,
            "change_id": s.change_id,
            "report": _trim_report(script_service.report_for(user, s) or {}) if s.report else None}


_trim_report = script_service.trim_report


def _load_call(fn, *args, **kwargs):
    from accounts import access
    from scripts import loads
    try:
        return fn(*args, **kwargs)
    except (loads.LoadError, storage.ScriptError, introspect.UnknownSchema, access.AccessDenied) as exc:
        raise ToolFailure(str(exc)) from exc
    except PermissionError as exc:
        raise ToolFailure(str(exc)) from exc


def begin_load(user, table: str, columns: list, schema: str = "master", refs: list | None = None) -> dict:
    from scripts import loads
    return _load_call(loads.begin, user, table, columns, schema, refs)


def append_rows(user, load_id: int, seq: int, csv: str) -> dict:
    from scripts import loads
    return _load_call(loads.append, user, load_id, seq, csv)


def finish_load(user, load_id: int, note: str = "") -> dict:
    from scripts import loads
    out = _load_call(loads.finish, user, load_id, note)
    if out.get("ok") and out.get("change_id"):
        out["next"] = _next_step(user, Change.objects.get(pk=out["change_id"]))
    return out


def get_load(user, load_id: int) -> dict:
    from scripts import loads
    return _load_call(loads.get, user, load_id)


def cancel_load(user, load_id: int) -> dict:
    from scripts import loads
    return _load_call(loads.cancel, user, load_id)


IMPL = {
    "whoami": whoami,
    "get_rules": get_rules,
    "get_rule_history": get_rule_history,
    "list_schemas": list_schemas,
    "list_tables": list_tables,
    "describe_table": describe_table,
    "query": run_query,
    "search_schema": search_schema,
    "suggest_query": suggest_query,
    "match_data": match_data,
    "get_import_recipe": get_import_recipe,
    "propose_change": propose_change,
    "propose_sql": propose_sql,
    "get_settings": get_settings,
    "propose_config_change": propose_config_change,
    "list_users": list_users,
    "get_user_access": get_user_access,
    "set_user_access": set_user_access,
    "get_change": get_change,
    "approve_change": approve_change,
    "reject_change": reject_change,
    "list_pending": list_pending,
    "submit_script": submit_script,
    "begin_load": begin_load,
    "append_rows": append_rows,
    "finish_load": finish_load,
    "get_load": get_load,
    "cancel_load": cancel_load,
    "validate_script": validate_script,
    "get_script_syntax": get_script_syntax,
    "get_script": get_script,
    "list_changes": list_changes,
    "get_audit_log": get_audit_log,
    "read_rows": read_rows,
    "export_schema": export_schema,
    "find_duplicates": find_duplicates,
    "list_duplicates": list_duplicates,
    "get_duplicate": get_duplicate,
    "merge_duplicates": merge_duplicates,
    "dismiss_duplicate": dismiss_duplicate,
    "reopen_duplicate": reopen_duplicate,
    "profile_column": profile_column,
    "lookup_options": lookup_options,
    "create_backup": create_backup,
    "list_backups": list_backups,
    "revert_change": revert_change,
    "reindex_search": reindex_search,
    "recheck_change": recheck_change,
}
