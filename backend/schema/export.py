"""Render a `dump_model.read_model` dict as Postgres DDL.

Built in-app rather than shelling out to pg_dump, which would dump Singularity's
own database (internal tables, roles) instead of the designed schema. Every
renderer is pure (no DB). Identifiers are always double-quoted with embedded
quotes doubled; the only free text that enters SQL is a comment, via `_lit`.
"""
from __future__ import annotations

import datetime
import re
from collections import Counter

import psycopg

from asgiref.sync import sync_to_async

from .conn import ro_connection
from .dump_model import ExportError, allowed_schemas, read_model, table_order


def _ident(name: str) -> str:
    """Quote an identifier, doubling any embedded quotes."""
    return '"' + str(name).replace('"', '""') + '"'


def _lit(text: str) -> str:
    """A standard SQL string literal: single quotes doubled."""
    return "'" + str(text).replace("'", "''") + "'"


def _qualified(schema: str, table: str) -> str:
    return f"{_ident(schema)}.{_ident(table)}"


def _ordered(model: dict) -> list[dict]:
    by_name = {t["name"]: t for t in model["tables"]}
    return [by_name[n] for n in table_order(model)]


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")


FORMATS = ("insert", "copy")

_RESTORE_HINT = {
    "insert": ["-- format: insert (plain SQL: runs in psql, pgAdmin, DBeaver and any other SQL client)",
               "-- restore: psql -v ON_ERROR_STOP=1 -f <this file>   (or open it in your SQL client and run it)"],
    "copy": ["-- format: copy (uses COPY ... FROM stdin, so it runs in psql only, not in SQL editors)",
             "-- restore: psql -v ON_ERROR_STOP=1 -f <this file>"],
}


def render_header(schema: str, include_data: bool, counts: dict[str, int], today: datetime.date,
                  fmt: str | None = None) -> str:
    lines = [
        "-- Singularity export",
        f"-- schema: {schema}",
        f"-- date: {today.isoformat()}",
        f"-- data: {'included' if include_data else 'not included'}",
    ]
    if include_data and fmt in _RESTORE_HINT:
        lines += _RESTORE_HINT[fmt]
        lines.append("-- The whole file is one transaction: if it stops or fails, nothing is kept.")
        lines.append("-- Rows that could not be read are left out and listed as ROW ERROR comments; "
                     "see '-- EXPORT SUMMARY' at the end of the file.")
    lines += [f"-- {name}: {n} rows" for name, n in counts.items()]
    return "\n".join(_CONTROL.sub(" ", line) for line in lines) + "\n"


def _column_line(c: dict) -> str:
    parts = [_ident(c["name"]), c["type"]]
    if c.get("identity"):
        parts.append(f"GENERATED {c['identity'].upper()} AS IDENTITY")
    if c.get("default") is not None:
        parts.append(f"DEFAULT {c['default']}")
    if not c.get("nullable", True):
        parts.append("NOT NULL")
    return " ".join(parts)


def render_structure(model: dict, schema: str) -> str:
    out = ["SET client_encoding = 'UTF8';", "SET standard_conforming_strings = on;",
           f"CREATE SCHEMA IF NOT EXISTS {_ident(schema)};", f"SET search_path TO {_ident(schema)};", ""]
    tables = _ordered(model)
    for e in model.get("enums", []):
        labels = ", ".join(_lit(x) for x in e["labels"])
        out.append(f"CREATE TYPE {_qualified(schema, e['name'])} AS ENUM ({labels});")
    if model.get("enums"):
        out.append("")
    for t in tables:
        qt = _qualified(schema, t["name"])
        if t.get("partition_of"):
            sub = f" PARTITION BY {t['partition_key']}" if t.get("partition_key") else ""
            out.append(f"CREATE TABLE {qt} PARTITION OF {_qualified(schema, t['partition_of'])} "
                       f"{t['partition_bound']}{sub};")
            out.append("")
            continue
        lines = [_column_line(c) for c in t["columns"]]
        lines += [f"CONSTRAINT {_ident(k['name'])} {k['definition']}"
                  for k in t["constraints"] if k["kind"] in ("p", "u", "c")]
        tail = f" PARTITION BY {t['partition_key']}" if t.get("partition_key") else ""
        out.append(f"CREATE TABLE {qt} (\n  " + ",\n  ".join(lines) + f"\n){tail};")
        out.append("")
    for t in tables:
        qt = _qualified(schema, t["name"])
        if t.get("comment") is not None:
            out.append(f"COMMENT ON TABLE {qt} IS {_lit(t['comment'])};")
        for c in ([] if t.get("partition_of") else t["columns"]):
            if c.get("comment") is not None:
                out.append(f"COMMENT ON COLUMN {qt}.{_ident(c['name'])} IS {_lit(c['comment'])};")
    return "\n".join(out) + "\n"


def render_foreign_keys(model: dict, schema: str) -> str:
    out = [f"ALTER TABLE {_qualified(schema, t['name'])} ADD CONSTRAINT {_ident(k['name'])} {k['definition']};"
           for t in _ordered(model) for k in t["constraints"] if k["kind"] == "f"]
    return "\n".join(out) + "\n" if out else ""


def render_indexes(model: dict) -> str:
    # pg_get_indexdef writes a partitioned parent's index as ON ONLY; plain ON also builds it on every partition
    out = [f"{i['definition'].replace(' ON ONLY ', ' ON ', 1) if t.get('partition_key') else i['definition']};"
           for t in _ordered(model) for i in t["indexes"]]
    return "\n".join(out) + "\n" if out else ""


def render_identity_fix(model: dict, schema: str) -> str:
    out = []
    for t in _ordered(model):
        if t.get("partition_of"):
            continue
        qt = _qualified(schema, t["name"])
        for c in t["columns"]:
            if not c.get("identity"):
                continue
            col = _ident(c["name"])
            seq = qt.replace("'", "''")
            name = c["name"].replace("'", "''")
            mx = f"(SELECT max({col}) FROM {qt})"
            out.append(f"SELECT setval(pg_get_serial_sequence('{seq}', '{name}'), "
                       f"COALESCE({mx}, 1), {mx} IS NOT NULL);")
    return "\n".join(out) + "\n" if out else ""


EXPORT_TIMEOUT_MS = 600_000
BATCH_BYTES = 256 * 1024            # what one stream chunk holds (a chunk per row would be ~3M hops for 250 MB)
INSERT_ROWS = 500                   # rows per INSERT statement
INSERT_MAX_BYTES = 1_000_000        # ...or fewer, when the rows are wide
MAX_CONCURRENT_EXPORTS = 2          # data exports at once, across all workers (advisory locks)
_LOCK_KEY = 1397510725              # first key of the pg advisory lock pair; the second is the slot number

_BARE_INTS = {"smallint", "integer", "bigint"}


class _Chunks:
    """Iterator over the file's bytes; closing it (exhausted, error or early) closes the connection."""

    def __init__(self, export: "Export"):
        self._export = export
        self._gen = export._generate()

    def __iter__(self):
        return self

    def __next__(self) -> bytes:
        try:
            return next(self._gen)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            self._gen.close()
        finally:
            self._export.close()


_END = object()


class AsyncChunks:
    """Async view of `_Chunks` for ASGI: Django would otherwise collect a sync iterator into a list.

    Every call into the sync iterator (and its close) runs through `sync_to_async(thread_sensitive=True)`,
    so the psycopg connection is only ever used from one thread, and no chunk is read ahead of the client.
    """

    def __init__(self, chunks: "_Chunks"):
        self._chunks = chunks

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        try:
            chunk = await sync_to_async(next, thread_sensitive=True)(self._chunks, _END)
        except BaseException:
            await self.aclose()
            raise
        if chunk is _END:
            await self.aclose()
            raise StopAsyncIteration
        return chunk

    async def aclose(self) -> None:
        await sync_to_async(self._chunks.close, thread_sensitive=True)()

    def close(self) -> None:
        """Sync hook: `HttpResponse.close()` calls it, so a response that is dropped still frees the connection."""
        self._chunks.close()


class Export:
    def __init__(self, schema: str, data: bool, conn, model: dict, counts: dict[str, int],
                 today: datetime.date | None = None, fmt: str = "insert"):
        self.fmt = fmt
        self.today = today or datetime.date.today()
        self.schema = schema
        self.data = data
        self.conn = conn
        self.model = model
        self.counts = counts
        self.errors: list[dict] = []          # one per failed row, or per failed table (rows = how many)
        self.stats: dict[str, dict] = {}      # table -> expected / exported / failed

    def rows_failed(self) -> int:
        return sum(s["failed"] for s in self.stats.values())

    def rows_exported(self) -> int:
        return sum(s["exported"] for s in self.stats.values())

    def filename(self, today: datetime.date | None = None) -> str:
        return f"singularity-{self.schema}-{(today or self.today).strftime('%Y%m%d')}.sql"

    def chunks(self) -> _Chunks:
        return _Chunks(self)

    def async_chunks(self) -> AsyncChunks:
        return AsyncChunks(self.chunks())

    def close(self) -> None:
        if not self.conn.closed:
            self.conn.close()

    def _generate(self):
        """The file in ~BATCH_BYTES chunks."""
        buf: list[bytes] = []
        size = 0
        for piece in self._pieces():
            buf.append(piece)
            size += len(piece)
            if size >= BATCH_BYTES:
                yield b"".join(buf)
                buf, size = [], 0
        if buf:
            yield b"".join(buf)

    def _pieces(self):
        model, schema = self.model, self.schema
        yield render_header(schema, self.data, self.counts, self.today, self.fmt).encode()
        yield ("\nBEGIN;\n" + render_structure(model, schema)).encode()
        if self.data:
            by_name = {t["name"]: t for t in model["tables"]}
            for name in table_order(model):
                if by_name[name].get("partition_of"):
                    continue
                yield from self._safe_table(by_name[name])
        fk = render_foreign_keys(model, schema)
        if fk:
            yield ("\n" + fk).encode()
        idx = render_indexes(model)
        if idx:
            yield ("\n" + idx).encode()
        if self.data:
            fix = render_identity_fix(model, schema)
            if fix:
                yield ("\n" + fix).encode()
        yield b"\nCOMMIT;\n"
        if self.data:
            yield render_summary(self.stats, self.errors).encode()
        yield b"\n-- end of export\n"

    def _safe_table(self, table: dict):
        """One table in its own savepoint: a failure costs that table's bad rows, never the rest of the file."""
        name = table["name"]
        expected = self.counts.get(name, 0)
        st = self.stats[name] = {"expected": expected, "exported": 0, "failed": 0}
        if self.conn.closed:
            self._fail_table(name, "connection lost earlier in the export")
            return
        try:
            self.conn.execute("SAVEPOINT exp_table")
            if self.fmt == "copy":
                yield from self._copy_table(table, st)
            else:
                yield from self._insert_table(table, st)
            self.conn.execute("RELEASE SAVEPOINT exp_table")
        except psycopg.Error as exc:
            reason = _reason(exc)
            if self.conn.closed or self.conn.broken:
                self._fail_table(name, f"connection lost: {reason}")
                return
            self.conn.execute("ROLLBACK TO SAVEPOINT exp_table")
            if self.fmt == "copy":
                yield b"\\.\n"      # close the COPY block that was cut
                self._fail_table(name, reason)
            else:
                yield from self._recover_table(table, st, reason)
            if not self.conn.closed:
                self.conn.execute("RELEASE SAVEPOINT exp_table")
        for e in self.errors:
            if e.get("table") == name and not e.get("written"):
                e["written"] = True
                yield (_error_comment(e) + "\n").encode()

    def _fail_table(self, name: str, reason: str) -> None:
        st = self.stats[name]
        left = max(st["expected"] - st["exported"], 0)
        st["failed"] += left
        self.errors.append({"table": name, "row": None, "rows": left, "reason": reason})

    def _copy_table(self, table: dict, st: dict):
        cols = ", ".join(_ident(c["name"]) for c in table["columns"])
        qt = _qualified(self.schema, table["name"])
        yield f"\nCOPY {qt} ({cols}) FROM stdin;\n".encode()
        with self.conn.cursor() as cur:
            with cur.copy(f"COPY {qt} ({cols}) TO STDOUT") as copy:
                for chunk in copy:
                    b = bytes(chunk)
                    st["exported"] += b.count(b"\n")      # COPY text escapes newlines inside values: one line per row
                    yield b
        yield b"\\.\n"

    def _insert_table(self, table: dict, st: dict):
        """Multi-row INSERTs. The server writes every literal (quote_nullable), so quoting is Postgres's own."""
        qt = _qualified(self.schema, table["name"])
        columns = table["columns"]
        head = self._insert_head(table)
        self.conn.execute(f"DECLARE exp_rows NO SCROLL CURSOR FOR "
                          f"SELECT ctid::text AS c, {_row_literal(columns)} AS r FROM {qt}")
        first = True
        self._seen = set()
        while True:
            rows = self.conn.execute(f"FETCH {INSERT_ROWS} FROM exp_rows").fetchall()
            if not rows:
                break
            if first:
                yield b"\n"
                first = False
            batch: list[str] = []
            size = 0
            for row in rows:
                self._seen.add(row["c"])
                batch.append(row["r"])
                size += len(row["r"])
                if size >= INSERT_MAX_BYTES:
                    yield (head + ",\n".join(batch) + ";\n").encode()
                    st["exported"] += len(batch)
                    batch, size = [], 0
            if batch:
                yield (head + ",\n".join(batch) + ";\n").encode()
                st["exported"] += len(batch)
        self.conn.execute("CLOSE exp_rows")
        self._seen = set()

    def _insert_head(self, table: dict) -> str:
        qt = _qualified(self.schema, table["name"])
        columns = table["columns"]
        cols = ", ".join(_ident(c["name"]) for c in columns)
        override = " OVERRIDING SYSTEM VALUE" if any(c.get("identity") == "always" for c in columns) else ""
        return f"INSERT INTO {qt} ({cols}){override} VALUES\n"

    def _recover_table(self, table: dict, st: dict, reason: str):
        """The cursor died. Re-read the rows it had not given yet in small groups, halving a failing group
        until each bad row is alone, so every good row still lands in the file and every bad one is counted."""
        name = table["name"]
        qt = _qualified(self.schema, name)
        try:
            ids = [r["c"] for r in self._savepoint_run(f"SELECT ctid::text AS c FROM {qt}")]
        except psycopg.Error as exc:
            if self.conn.closed or self.conn.broken:
                self._fail_table(name, f"connection lost: {_reason(exc)}")
            else:
                self._fail_table(name, f"{reason} (and the row list could not be read: {_reason(exc)})")
            return
        seen = getattr(self, "_seen", set())
        todo = [i for i in ids if i not in seen]
        self._seen = set()
        head = self._insert_head(table)
        lit = _row_literal(table["columns"])
        pending = [todo[i:i + 100] for i in range(0, len(todo), 100)]
        while pending:
            group = pending.pop(0)
            if self.conn.closed or self.conn.broken:
                left = len(group) + sum(len(g) for g in pending)
                st["failed"] += left
                self.errors.append({"table": name, "row": None, "rows": left, "reason": "connection lost"})
                return
            try:
                rows = self._savepoint_run(
                    f"SELECT {lit} AS r FROM {qt} WHERE ctid = ANY(%s::tid[])", (group,))
            except psycopg.Error as exc:
                if len(group) == 1:
                    st["failed"] += 1
                    self.errors.append({"table": name, "row": self._row_id(table, group[0]), "rows": 1,
                                        "reason": _reason(exc)})
                else:
                    mid = len(group) // 2
                    pending[0:0] = [group[:mid], group[mid:]]
                continue
            if rows:
                yield (head + ",\n".join(r["r"] for r in rows) + ";\n").encode()
                st["exported"] += len(rows)

    def _savepoint_run(self, sql: str, params=None) -> list:
        self.conn.execute("SAVEPOINT exp_try")
        try:
            rows = self.conn.execute(sql, params).fetchall()
        except psycopg.Error:
            if not (self.conn.closed or self.conn.broken):
                self.conn.execute("ROLLBACK TO SAVEPOINT exp_try")
            raise
        self.conn.execute("RELEASE SAVEPOINT exp_try")
        return rows

    def _row_id(self, table: dict, ctid: str) -> str:
        """Primary key of a bad row if it can still be read, else its physical position."""
        pk: list[str] = []
        for k in table.get("constraints", []):
            if k["kind"] == "p":
                m = re.search(r"\((.*)\)", k["definition"])
                pk = [p.strip().strip('"') for p in m.group(1).split(",")] if m else []
        known = {c["name"] for c in table["columns"]}
        pk = [p for p in pk if p in known]
        out = f"ctid={ctid}"
        if pk:
            try:
                sel = ", ".join(f"quote_nullable({_ident(p)}::text) AS k{i}" for i, p in enumerate(pk))
                row = self._savepoint_run(
                    f"SELECT {sel} FROM {_qualified(self.schema, table['name'])} WHERE ctid = %s::tid", (ctid,))
                if row:
                    out += " pk=" + ", ".join(f"{p}={row[0][f'k{i}']}" for i, p in enumerate(pk))
            except psycopg.Error:
                pass
        return out


def _reason(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    code = getattr(exc, "sqlstate", None)
    return f"{text} [{code}]" if code else text


def _error_comment(e: dict) -> str:
    if e["row"] is None:
        line = f"-- TABLE ERROR table={_ident(e['table'])} rows_lost={e['rows']}: {e['reason']}"
    else:
        line = f"-- ROW ERROR table={_ident(e['table'])} {e['row']}: {e['reason']}"
    return _CONTROL.sub(" ", line)


def render_summary(stats: dict[str, dict], errors: list[dict]) -> str:
    """The block at the end of the file: how many rows went in, how many failed and why."""
    expected = sum(s["expected"] for s in stats.values())
    exported = sum(s["exported"] for s in stats.values())
    failed = sum(s["failed"] for s in stats.values())
    lines = ["", "-- EXPORT SUMMARY",
             f"-- status: {'complete, no errors' if not failed else 'COMPLETE WITH ERRORS: some rows are NOT in this file'}",
             f"-- rows expected: {expected}", f"-- rows exported: {exported}", f"-- rows failed: {failed}"]
    for name, s in stats.items():
        mark = "" if not s["failed"] else "  <-- errors"
        lines.append(f"-- table {_ident(name)}: expected {s['expected']}, exported {s['exported']}, failed {s['failed']}{mark}")
    if failed:
        groups = Counter()
        for e in errors:
            groups[(e["table"], e["reason"])] += e["rows"]
        lines.append("-- failures grouped by table and reason:")
        for (table, reason), n in groups.most_common():
            lines.append(f"--   {n} row(s) in {_ident(table)}: {reason}")
    return "\n".join(_CONTROL.sub(" ", ln) for ln in lines) + "\n"


def _row_literal(columns: list[dict]) -> str:
    """One SQL expression that renders a row as `(lit, lit, ...)`. Never NULL itself; chained with || (no 100-arg limit)."""
    parts = []
    for c in columns:
        q = _ident(c["name"])
        if c["type"] in _BARE_INTS:
            parts.append(f"COALESCE({q}::text, 'NULL')")
        elif c["type"] == "boolean":
            parts.append(f"CASE WHEN {q} IS NULL THEN 'NULL' WHEN {q} THEN 'true' ELSE 'false' END")
        else:
            parts.append(f"quote_nullable({q}::text)")
    return "'(' || " + " || ', ' || ".join(parts) + " || ')'"


def _take_slot(conn) -> None:
    """Hold one of MAX_CONCURRENT_EXPORTS advisory-lock slots for the life of `conn` (closing it frees the slot)."""
    for slot in range(MAX_CONCURRENT_EXPORTS):
        if conn.execute("SELECT pg_try_advisory_lock(%s, %s) AS ok", (_LOCK_KEY, slot)).fetchone()["ok"]:
            return
    raise ExportError(f"{MAX_CONCURRENT_EXPORTS} data exports are already running; try again in a few minutes.", 429)


def open_export(schema: str, *, data: bool, cap: int, fmt: str = "insert") -> Export:
    if fmt not in FORMATS:
        raise ExportError(f"Unknown format {fmt!r}; use one of: {', '.join(FORMATS)}.", 400)
    if schema not in allowed_schemas():
        raise ExportError(f"Unknown schema {schema!r}.", 400)
    today = datetime.date.today()
    conn = ro_connection(autocommit=True)
    try:
        if data:
            _take_slot(conn)
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute(f"SET LOCAL statement_timeout = {int(EXPORT_TIMEOUT_MS)}")
        conn.execute(f"SET LOCAL idle_in_transaction_session_timeout = {int(EXPORT_TIMEOUT_MS)}")
        # COPY text must not depend on the role's or database's defaults
        conn.execute("SET LOCAL DateStyle = 'ISO'")
        conn.execute("SET LOCAL IntervalStyle = 'postgres'")
        conn.execute("SET LOCAL extra_float_digits = 3")
        model = read_model(conn, schema)
        counts: dict[str, int] = {}
        if data:
            total = 0
            by_name = {t["name"]: t for t in model["tables"]}
            for name in table_order(model):
                if by_name[name].get("partition_of"):
                    continue
                n = conn.execute(f"SELECT count(*) AS n FROM {_qualified(schema, name)}").fetchone()["n"]
                counts[name] = n
                total += n
                if total > cap:
                    raise ExportError(
                        f"Export is over the {cap}-row limit; the limit was crossed at table "
                        f"{_ident(name)}. Export without data or raise the limit.", 413)
        return Export(schema, data, conn, model, counts, today, fmt)
    except BaseException:
        conn.close()
        raise
