"""The MCP server (spec section 3): `uvicorn mcp_server.app:app`.

Auth: every request carries `Authorization: Bearer sgl_...` (a personal access
token made in the web app), or the same token in the URL as /mcp/t/sgl_... . The token is looked up on every request, so a role
change or a revoked token takes effect immediately. Each user only sees the
tools their role allows, and the tool functions re-check the role anyway.

Stateless HTTP mode: no server-side session, so a request is always handled
as the user whose token it carries.
"""
import os
from contextvars import ContextVar

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from asgiref.sync import sync_to_async  # noqa: E402
from django.db import close_old_connections  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402

from accounts import tokens  # noqa: E402

from . import tools  # noqa: E402

current_user: ContextVar = ContextVar("current_user", default=None)

INSTRUCTIONS = """\
Singularity manages master-data PostgreSQL databases (each "database" is a Postgres schema; master is the default).
Start with get_rules (it has an example of every newer operation) and list_schemas. Find things with list_tables, describe_table, search_schema, read_rows, profile_column (what a column holds), lookup_options (ids to reference)
(one table, paged) and query (one read-only SELECT).
Prefer propose_change with structured operations. Use propose_sql only when no operation fits (functions,
triggers, grants, bulk updates); say why in 'reason'. Raw SQL skips the rules, cannot be undone and is approved
by a person in the web app: you cannot approve it. The gate checks the operations of propose_change; it checks the
proposal against the team's rules and returns a diff. Show the diff to the user and ask for confirmation before
calling approve_change. Schema changes by editors wait for an approver. Dropping things needs a 'reason'.
Never say a change is applied until its status is 'applied'.
History: list_changes and get_change; approvers also have get_audit_log, revert_change and list_pending.
A stale change is re-checked with recheck_change.
Data quality: find_duplicates, list_duplicates, get_duplicate, then merge_duplicates (a data change), dismiss_duplicate or reopen_duplicate.
Settings, gate rules and roles: get_settings, get_rule_history and list_users, then propose_config_change. These always wait for an approver; a role change needs an admin to approve (making or unmaking an admin: the god admin).
Database access (admins only): get_user_access and set_user_access read and replace one person's per-database grants; applied at once and audited.
Backups (approvers): create_backup and list_backups. Restoring is done by a person, not here.
Whole SQL files: call get_script_syntax FIRST (exact syntax, types, live rules, a template that passes, fixes for common errors), then submit_script parses a pg_dump-style script into the same gated operations (small scripts inline;
big ones are uploaded in the web app, then validate_script with the script_id). export_schema returns a database as SQL.
Big data: when a table needs more rows than propose_change takes, load them yourself with begin_load, append_rows
(about 2,000 rows per call, header-less CSV) and finish_load, which submits one approvable change. Never ask the person
to run the insert. If a call fails, resend the same seq.
A person's spreadsheet: read it yourself, call match_data with its headers and a sample of rows (and get_import_recipe)
to learn which tables, columns and rows already exist, design the mapping yourself, then load it through the gate with
begin_load/append_rows/finish_load or submit_script.
Before saying a role or access is missing, call whoami: the role and the per-database access are separate settings,
and a tool list cached before a role change is fixed by reconnecting this server, not by another role change.
"""


class SingularityMCP(MCPServer):
    """Hides tools above the caller's role, and refuses them if called anyway."""

    async def list_tools(self):
        user = current_user.get()
        return [t for t in await super().list_tools() if tools.allowed(user, t.name)]

    async def call_tool(self, name, arguments, context=None):
        if not tools.allowed(current_user.get(), name):
            raise ToolError(f"tool {name!r} is not available for your role")
        return await super().call_tool(name, arguments, context)


async def run(tool: str, **kwargs):
    """Run a (synchronous, ORM-using) tool function off the event loop, as the calling user."""
    user = current_user.get()
    if not tools.allowed(user, tool):
        raise ToolError(f"tool {tool!r} is not available for your role")

    def call():
        close_old_connections()
        try:
            return tools.IMPL[tool](user, **kwargs)
        finally:
            close_old_connections()

    try:
        return await sync_to_async(call, thread_sensitive=False)()
    except tools.ToolFailure as exc:
        raise ToolError(str(exc)) from exc


def _public_base(headers) -> str:
    if base := os.environ.get("MCP_PUBLIC_URL", "").strip().rstrip("/"):
        return base
    host = (headers.get("x-forwarded-host") or headers.get("host") or "localhost").split(",")[0].strip()
    return f"{headers.get('x-forwarded-proto', 'http')}://{host}"


def _hosts() -> list[str]:
    raw = os.environ.get("MCP_ALLOWED_HOSTS") or os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost")
    hosts = []
    for h in (x.strip() for x in raw.split(",") if x.strip()):
        hosts += [h, f"{h}:*"]
    return hosts


mcp = SingularityMCP("Singularity", instructions=INSTRUCTIONS)


@mcp.tool(name="get_rules", description="The team's database design rules. Read these before designing tables.")
async def get_rules() -> dict:
    return await run("get_rules")


DB_NOTE = "A 'database' is a Postgres schema; `schema` defaults to master. Call list_schemas to see them."


@mcp.tool(name="whoami", description="Your role and the databases you can reach, as stored right now. Call it before telling the user they lack a role or access.")
async def whoami() -> dict:
    return await run("whoami")


@mcp.tool(name="list_schemas", description="The databases (Postgres schemas) you can read and change, with table counts and comments. master is the default.")
async def list_schemas() -> dict:
    return await run("list_schemas")


@mcp.tool(name="list_tables", description="Tables in one database (schema, default master), with comments and row estimates, plus its views and enum types. " + DB_NOTE)
async def list_tables(schema: str = "master") -> dict:
    return await run("list_tables", schema=schema)


@mcp.tool(name="describe_table", description="Columns, types, constraints and indexes of one table. " + DB_NOTE)
async def describe_table(table: str, schema: str = "master") -> dict:
    return await run("describe_table", table=table, schema=schema)


@mcp.tool(name="query", description="Run one read-only SELECT against one database (schema, default master). Row-limited; cannot change anything. " + DB_NOTE)
async def query(sql: str, limit: int | None = None, schema: str = "master") -> dict:
    return await run("query", sql=sql, limit=limit, schema=schema)


@mcp.tool(
    name="search_schema",
    description=(
        "Find where a kind of data belongs: semantic search over tables and columns (Thai or English). "
        "Use before proposing a new column, to avoid duplicates. If 'confident' is false, nothing fits well. "
        "Searches one database (schema, default master); pass schema='*' to search all of them."
    ),
)
async def search_schema(query: str, limit: int | None = None, schema: str = "master") -> dict:
    return await run("search_schema", query=query, limit=limit, schema=schema)


@mcp.tool(
    name="suggest_query",
    description=(
        "Turn plain-language comments into one read-only SQL SELECT for one database (schema, default master). "
        "'comments' go oldest first; the last is the main request, earlier ones are context. Optional sql_context is "
        "the SQL already written. Returns {sql, tables, values, lowConfidence, reason}; sql is null when no safe "
        "query could be made. It never runs the query: use the query tool for that."
    ),
)
async def suggest_query(comments: list[str], sql_context: str = "", schema: str = "master") -> dict:
    return await run("suggest_query", schema=schema, comments=comments, sql_context=sql_context)


@mcp.tool(name="match_data", description=tools.DESCRIPTIONS["match_data"] + " " + DB_NOTE)
async def match_data(headers: list[str | None], rows: list[list], schema: str = "master", sheet: str = "data",
                     row_match: bool = True, max_rows: int | None = None) -> dict:
    return await run("match_data", schema=schema, headers=headers, rows=rows, sheet=sheet, row_match=row_match,
                     max_rows=max_rows)


@mcp.tool(name="get_import_recipe", description=tools.DESCRIPTIONS["get_import_recipe"] + " " + DB_NOTE)
async def get_import_recipe(headers: list[str | None] | None = None, sheets: list[list[str | None]] | None = None,
                            schema: str = "master") -> dict:
    return await run("get_import_recipe", schema=schema, headers=headers, sheets=sheets)


@mcp.tool(
    name="propose_change",
    description=(
        "Propose structural or data changes as a list of operations (never SQL). " + tools.OPERATIONS_HELP +
        " Call get_rules for one example of each newer operation. "
        "Returns the checked change with a diff; nothing is applied until it is approved."
    ),
)
async def propose_change(operations: list[dict], prompt: str = "", schema: str = "master") -> dict:
    return await run("propose_change", operations=operations, prompt=prompt, schema=schema)


@mcp.tool(name="propose_sql", description=tools.DESCRIPTIONS["propose_sql"])
async def propose_sql(sql: str, reason: str, schema: str = "master") -> dict:
    return await run("propose_sql", sql=sql, reason=reason, schema=schema)


@mcp.tool(name="get_rule_history", description=tools.DESCRIPTIONS["get_rule_history"])
async def get_rule_history(rule: str) -> dict:
    return await run("get_rule_history", rule=rule)


@mcp.tool(
    name="get_settings",
    description="The quality settings (search confidence, duplicate similarity, limits, chat model...) with ranges, and every gate rule including switched-off ones.",
)
async def get_settings() -> dict:
    return await run("get_settings")


@mcp.tool(
    name="propose_config_change",
    description=(
        "Propose a change to settings, gate rules or people's roles. These are important, so the change NEVER applies on its own: "
        "it is checked, shown with a diff, and waits in the approval queue for an approver (live in their web app). "
        "%s Returns the checked change; tell the user it is waiting as change #id. Only an approver can approve it (a role change needs an admin)."
    ) % """Configuration operations (settings, rules, roles). Each is an object with an 'op': set_setting{key,value}, reset_setting{key}, update_rule{name,severity?('block'|'warn'),enabled?,params?,description?}, create_rule{name,type,params,severity?,enabled?,description?}, rollback_rule{name,version} (restore an earlier version of a rule; see get_rule_history), set_user_role{email,role('viewer'|'editor'|'approver'|'admin')} (a role change needs an admin to approve). Call get_settings first for the keys, allowed ranges and current rules. Never mix these with table or data operations.""",
)
async def propose_config_change(operations: list[dict], prompt: str = "") -> dict:
    return await run("propose_config_change", operations=operations, prompt=prompt)


@mcp.tool(name="list_users", description="People who can sign in, with their roles (approvers only).")
async def list_users() -> dict:
    return await run("list_users")


@mcp.tool(name="get_user_access", description=tools.DESCRIPTIONS["get_user_access"])
async def get_user_access(email: str) -> dict:
    return await run("get_user_access", email=email)


@mcp.tool(name="set_user_access", description=tools.DESCRIPTIONS["set_user_access"])
async def set_user_access(email: str, grants: list[dict]) -> dict:
    return await run("set_user_access", email=email, grants=grants)


@mcp.tool(name="get_change", description="Status, diff and any errors of a proposed change.")
async def get_change(change_id: int) -> dict:
    return await run("get_change", change_id=change_id)


@mcp.tool(
    name="approve_change",
    description=(
        "Approve and apply a pending change. ONLY call this after the user has seen the diff and explicitly "
        "confirmed. Editors can approve their own data changes; schema changes need an approver on that database."
    ),
)
async def approve_change(change_id: int) -> dict:
    return await run("approve_change", change_id=change_id)


@mcp.tool(name="reject_change", description="Withdraw or decline a pending change, with an optional note.")
async def reject_change(change_id: int, note: str = "") -> dict:
    return await run("reject_change", change_id=change_id, note=note)


@mcp.tool(name="list_pending", description="Pending changes waiting for a decision (approvers see the whole queue).")
async def list_pending() -> dict:
    return await run("list_pending")


@mcp.tool(
    name="submit_script",
    description=(
        "Call get_script_syntax first: it lists the exact syntax that passes. Upload a small pg_dump-style SQL file inline (text, <= maxInlineScriptBytes; check get_settings for the cap), "
        "validate it against the gate and submit it as one approvable Change. No raw SQL is executed: the script is "
        "parsed into gated operations. Extensions, sequences (and their nextval defaults), grants and functions/triggers/"
        "policies are skipped, never run, and listed in report.skipped with a reason (skipped logic means that logic "
        "will be missing: tell the user); DROP, DELETE, UPDATE and TRUNCATE still fail. For bigger files, tell the user to upload the file in the web app, then use "
        "validate_script with the script_id. Optional mapping: {tables: {src_table: {pk: ', srcname: table}}, "
        "columns: {...}}; leave out to let the system suggest one. The script loads into one database (schema, default master)."
    ),
)
async def submit_script(name: str, content: str, mapping: dict | None = None, schema: str | None = None) -> dict:
    return await run("submit_script", name=name, content=content, mapping=mapping, schema=schema)


@mcp.tool(name="begin_load", description=tools.DESCRIPTIONS["begin_load"] + " " + DB_NOTE)
async def begin_load(table: str, columns: list[str], schema: str = "master", refs: list[dict] | None = None) -> dict:
    return await run("begin_load", table=table, columns=columns, schema=schema, refs=refs)


@mcp.tool(name="append_rows", description=tools.DESCRIPTIONS["append_rows"])
async def append_rows(load_id: int, seq: int, csv: str) -> dict:
    return await run("append_rows", load_id=load_id, seq=seq, csv=csv)


@mcp.tool(name="finish_load", description=tools.DESCRIPTIONS["finish_load"])
async def finish_load(load_id: int, note: str = "") -> dict:
    return await run("finish_load", load_id=load_id, note=note)


@mcp.tool(name="get_load", description=tools.DESCRIPTIONS["get_load"])
async def get_load(load_id: int) -> dict:
    return await run("get_load", load_id=load_id)


@mcp.tool(name="cancel_load", description=tools.DESCRIPTIONS["cancel_load"])
async def cancel_load(load_id: int) -> dict:
    return await run("cancel_load", load_id=load_id)


@mcp.tool(
    name="get_script_syntax",
    description=(
        "READ THIS BEFORE writing a SQL script for submit_script. Returns the exact statements, types and defaults a "
        "script may use, the live design rules (which ones are auto-fixed), limits, a template that passes the check, "
        "and a copy-paste fix for each common error. Writing the script from this passes on the first try."
    ),
)
async def get_script_syntax() -> dict:
    return await run("get_script_syntax")


@mcp.tool(
    name="validate_script",
    description=(
        "Re-validate a previously uploaded script and return the trimmed report (see get_script_syntax for what passes; "
        "report.summary says why a script failed and report.adjusted lists what was fixed for you) "
        "(errors with line numbers, ignored statements, ops summary, gate result, orphan samples, dry-run rows). "
        "Returns the same report as at upload, so re-validation is idempotent. Leave schema out and the database the file names "
        "(master_thach.x) is used when it exists; the report says which one in schema and schema_source."
    ),
)
async def validate_script(script_id: int, mapping: dict | None = None, schema: str | None = None) -> dict:
    return await run("validate_script", script_id=script_id, mapping=mapping, schema=schema)


@mcp.tool(
    name="get_script",
    description=("Status, stored report and change link of an uploaded/validated/submitted script. If it failed, read "
                  "report.summary, report.errors[].fix and report.gate.groups; get_script_syntax has the exact syntax."),
)
async def get_script(script_id: int) -> dict:
    return await run("get_script", script_id=script_id)


@mcp.tool(name="list_changes", description=tools.DESCRIPTIONS["list_changes"])
async def list_changes(status: str | None = None, kind: str | None = None, schema: str | None = None,
                       mine: bool = False, limit: int | None = None) -> dict:
    return await run("list_changes", status=status, kind=kind, schema=schema, mine=mine, limit=limit)


@mcp.tool(name="get_audit_log", description=tools.DESCRIPTIONS["get_audit_log"])
async def get_audit_log(action: str | None = None, actor: str | None = None, limit: int | None = None) -> dict:
    return await run("get_audit_log", action=action, actor=actor, limit=limit)


@mcp.tool(name="revert_change", description=tools.DESCRIPTIONS["revert_change"])
async def revert_change(change_id: int) -> dict:
    return await run("revert_change", change_id=change_id)


@mcp.tool(name="recheck_change", description=tools.DESCRIPTIONS["recheck_change"])
async def recheck_change(change_id: int) -> dict:
    return await run("recheck_change", change_id=change_id)


@mcp.tool(name="read_rows", description=tools.DESCRIPTIONS["read_rows"] + " " + DB_NOTE)
async def read_rows(table: str, schema: str = "master", offset: int = 0, limit: int | None = None,
                    sort: str | None = None, direction: str = "asc", filters: dict | None = None,
                    include_inactive: bool = False) -> dict:
    return await run("read_rows", table=table, schema=schema, offset=offset, limit=limit, sort=sort,
                     direction=direction, filters=filters, include_inactive=include_inactive)


@mcp.tool(name="find_duplicates", description=tools.DESCRIPTIONS["find_duplicates"] + " " + DB_NOTE)
async def find_duplicates(table: str, schema: str = "master", fields: list[str] | None = None,
                          threshold: float | None = None) -> dict:
    return await run("find_duplicates", table=table, schema=schema, fields=fields, threshold=threshold)


@mcp.tool(name="list_duplicates", description=tools.DESCRIPTIONS["list_duplicates"])
async def list_duplicates(table: str | None = None, schema: str = "master", status: str | None = "open",
                          limit: int | None = None) -> dict:
    return await run("list_duplicates", table=table, schema=schema, status=status, limit=limit)


@mcp.tool(name="get_duplicate", description=tools.DESCRIPTIONS["get_duplicate"])
async def get_duplicate(group_id: int) -> dict:
    return await run("get_duplicate", group_id=group_id)


@mcp.tool(name="merge_duplicates", description=tools.DESCRIPTIONS["merge_duplicates"])
async def merge_duplicates(group_id: int, survivor_id: int) -> dict:
    return await run("merge_duplicates", group_id=group_id, survivor_id=survivor_id)


@mcp.tool(name="dismiss_duplicate", description=tools.DESCRIPTIONS["dismiss_duplicate"])
async def dismiss_duplicate(group_id: int) -> dict:
    return await run("dismiss_duplicate", group_id=group_id)


@mcp.tool(name="profile_column", description=tools.DESCRIPTIONS["profile_column"])
async def profile_column(table: str, column: str, schema: str = "master") -> dict:
    return await run("profile_column", table=table, column=column, schema=schema)


@mcp.tool(name="lookup_options", description=tools.DESCRIPTIONS["lookup_options"])
async def lookup_options(table: str, q: str = "", limit: int | None = None, schema: str = "master") -> dict:
    return await run("lookup_options", table=table, q=q, limit=limit, schema=schema)


@mcp.tool(name="create_backup", description=tools.DESCRIPTIONS["create_backup"])
async def create_backup(schema: str = "master", label: str = "manual") -> dict:
    return await run("create_backup", schema=schema, label=label)


@mcp.tool(name="list_backups", description=tools.DESCRIPTIONS["list_backups"])
async def list_backups(schema: str | None = None) -> dict:
    return await run("list_backups", schema=schema)


@mcp.tool(name="reopen_duplicate", description=tools.DESCRIPTIONS["reopen_duplicate"])
async def reopen_duplicate(group_id: int) -> dict:
    return await run("reopen_duplicate", group_id=group_id)


@mcp.tool(name="export_schema", description=tools.DESCRIPTIONS["export_schema"] + " " + DB_NOTE)
async def export_schema(schema: str = "master", include_data: bool = False) -> dict:
    return await run("export_schema", schema=schema, include_data=include_data)


@mcp.tool(name="reindex_search", description=tools.DESCRIPTIONS["reindex_search"])
async def reindex_search(rebuild: bool = False) -> dict:
    return await run("reindex_search", rebuild=rebuild)


LINK_PREFIX = "/mcp/t/"


class BearerAuth:
    """ASGI middleware: authenticate the token, publish the user for this request only."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] == "/healthz" or scope["path"] == "/mcp/healthz":
            return await JSONResponse({"ok": True, "tools": len(tools.IMPL)})(scope, receive, send)

        headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        auth = headers.get("authorization", "")
        raw = auth[7:].strip() if auth.lower().startswith("bearer ") else ""

        # Connection link: /mcp/t/<token> carries the token in the URL, for clients that cannot send
        # a header (Claude.ai and Gemini custom connectors). The path is rewritten to /mcp.
        path = scope["path"]
        if path.startswith(LINK_PREFIX):
            raw = raw or path[len(LINK_PREFIX):].strip("/")
            scope = {**scope, "path": "/mcp", "raw_path": b"/mcp"}

        def lookup():
            close_old_connections()
            try:
                return tokens.authenticate(raw)
            finally:
                close_old_connections()

        user = await sync_to_async(lookup, thread_sensitive=False)()
        if user is None:
            # points OAuth clients (Claude.ai, Gemini, ...) at the discovery document, RFC 9728
            base = _public_base(headers)
            resp = JSONResponse(
                {"error": "missing or invalid token"}, status_code=401,
                headers={"WWW-Authenticate": f'Bearer realm="singularity", resource_metadata="{base}/.well-known/oauth-protected-resource"'},
            )
            return await resp(scope, receive, send)

        marker = current_user.set(user)
        try:
            await self.app(scope, receive, send)
        finally:
            current_user.reset(marker)


def build_app():
    """A fresh ASGI app. The SDK's session manager can only be started once per instance,
    so tests build one per server; production uses the module-level `app`."""
    return BearerAuth(
        mcp.streamable_http_app(
            stateless_http=True,
            host="0.0.0.0",
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True, allowed_hosts=_hosts(), allowed_origins=[],
            ),
        )
    )


app = build_app()
