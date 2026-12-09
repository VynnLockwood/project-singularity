"""Row provider for bulk_insert ops: reads a stored script's rows back, lazily, in op column order.

Used by the validation dry run (scripts.validate) and by the real apply of a script change.

    row_source = make_row_source(script)
    executor.execute(ops, state, actor, row_source=row_source, ...)

`row_source(op)` checks the op against the script (bound script id, stream exists, every
`op["source"]["columns"]` is a stream column) when it is called, then returns a generator of tuples,
one value per op column (`op["columns"][i]` <- stream column `op["source"]["columns"][i]`).
The script file is read (checksum-verified by scripts.storage.read) and parsed once, on the first call;
rows are streamed from the text, never collected into a list.

Every problem is raised as schema.executor.ApplyError, so the executor rolls back and reports it
like any other failure. A bad COPY row names its script line.
"""
from __future__ import annotations

from typing import Callable, Iterator

from schema.executor import ApplyError

from . import storage
from .copyparse import RowStreamError
from .models import Script
from .sqlparse import ParsedScript, parse_script


def load_parsed(script: Script, track=None) -> ParsedScript:
    """Read and parse a stored script. Stages "reading" and "parsing" move `track` when one is given.

    Raised as ApplyError so a caller applying the script reports it like any other load problem."""
    if track is not None:
        track.stage("reading", total=script.size)
    try:
        text = storage.read_text(script, on_bytes=track.advance if track is not None else None)
    except storage.ScriptError as exc:
        raise ApplyError(f"script #{script.pk}: {exc}") from None
    if track is not None:
        track.stage("parsing", total=len(text.removeprefix("\ufeff").replace("\r\n", "\n")))
    parsed = parse_script(text, on_pos=(lambda done, total: track.advance(done)) if track is not None else None)
    if parsed.errors:
        e = parsed.errors[0]
        raise ApplyError(f"script #{script.pk} no longer parses: line {e.line}: {e.message}")
    if track is not None:
        track.log(f"Parsed {parsed.statements:,} statements" if parsed.statements else "Parsed the file")
    return parsed


def make_row_source(script: Script, parsed: ParsedScript | None = None) -> Callable[[dict], Iterator[tuple]]:
    """Row provider for the executor. Pass `parsed` (see load_parsed) to read the file before the load starts;
    without it the file is read at the first bulk_insert, inside the statement-timeout window."""
    cached: list[ParsedScript] = [parsed] if parsed is not None else []

    def load() -> ParsedScript:
        if not cached:
            cached.append(load_parsed(script))
        return cached[0]

    def row_source(op: dict) -> Iterator[tuple]:
        src = op.get("source") or {}
        if src.get("script_id") != script.pk:
            raise ApplyError(f"bulk_insert into {op.get('table')}: rows belong to script "
                             f"#{src.get('script_id')}, not script #{script.pk}")
        stream = load().streams.get(src.get("stream"))
        if stream is None:
            raise ApplyError(f"bulk_insert into {op.get('table')}: the script has no rows for {src.get('stream')!r}")
        idx = []
        for c in src.get("columns", []):
            if c not in stream.columns:
                raise ApplyError(f"bulk_insert into {op.get('table')}: script rows for {stream.table!r} have no "
                                 f"column {c!r} (columns: {', '.join(stream.columns)})")
            idx.append(stream.columns.index(c))
        return _rows(stream, idx, op.get("table"))

    return row_source


def _rows(stream, idx: list[int], table) -> Iterator[tuple]:
    try:
        for row in stream.rows():
            yield tuple(row[i] for i in idx)
    except RowStreamError as exc:
        i = exc.issue
        raise ApplyError(f"script line {i.line}: bad row for {stream.table!r} (loading {table}): {i.message}",
                         safe=f"script line {i.line}: bad row for {stream.table!r} (loading {table})") from None
