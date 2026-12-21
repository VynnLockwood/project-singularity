"""Adjust valid SQL that only breaks a fixable gate rule, instead of failing the script.

A fixer takes one blocking violation and edits the ops in place. It returns a short "what changed" text, or None
when it cannot fix that hit (the hit then stays blocked). Every change is reported (`report["adjusted"]`) and
nothing is changed when `scripts.autoFix` is off.
"""
from __future__ import annotations

import copy
import re
from typing import Callable

from gate import check

_AUDIT_MSG = re.compile(r"^column ([^.\s]+)\.(\S+) must be (.+), not (.+)$")


def _audit_columns(ops: list[dict], v: dict) -> str | None:
    m = _AUDIT_MSG.match(v.get("message", ""))
    suggestion = v.get("suggestion")
    if not m or not isinstance(suggestion, str):
        return None
    table, column, _, old = m.groups()
    i = v.get("op_index")
    if not isinstance(i, int) or not 0 <= i < len(ops):
        return None
    op = ops[i]
    if op.get("op") == "create_table" and op.get("name") == table:
        cols = op.get("columns", [])
    elif op.get("op") == "add_column" and op.get("table") == table:
        cols = [op.get("column", {})]
    else:
        return None
    for c in cols:
        if c.get("name") == column:
            c["type"] = suggestion
            return f"{column}: {old} -> {suggestion}"
    return None


FIXERS: dict[str, Callable[[list[dict], dict], str | None]] = {"auditColumns": _audit_columns}


def apply_fixes(ops: list[dict], violations: list[dict]) -> tuple[list[dict], list[dict]]:
    """(new ops, adjusted) for the blocking `violations` that have a fixer; `ops` itself is not changed."""
    out = copy.deepcopy(ops)
    counts: dict[tuple[str, str], int] = {}
    for v in violations:
        fixer = FIXERS.get(v.get("rule"))
        if v.get("severity") != "block" or fixer is None:
            continue
        change = fixer(out, v)
        if change:
            counts[(v["rule"], change)] = counts.get((v["rule"], change), 0) + 1
    # one entry per (rule, change); the same change on many tables counts once per table
    merged: dict[tuple[str, str], int] = counts
    adjusted = [{"rule": r, "count": n, "change": c} for (r, c), n in merged.items()]
    return out, adjusted


def run_gate(ops, state, rules, enabled: bool, **kw):
    """check.run, and when it blocks and `enabled`, one more run on the adjusted ops.
    Returns (result, ops_used, adjusted)."""
    res = check.run(ops, state, rules, **kw)
    if not enabled or not res.blocked:
        return res, ops, []
    new_ops, adjusted = apply_fixes(ops, [v for v in res.violations if v["severity"] == "block"])
    if not adjusted:
        return res, ops, []
    return check.run(new_ops, state, rules, **kw), new_ops, adjusted
