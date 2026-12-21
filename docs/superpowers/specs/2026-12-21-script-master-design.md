# Scripts: clear logs, flexible checks, MCP that knows the syntax - design

## Why
A valid pg_dump (dercim, 107 tables, 2,139 statements) parses with 0 errors but shows "Needs changes" with no
log: the gate returns 107 blocking `auditColumns` hits ("created_by must be text, not varchar(100)") and the
Scripts page never prints `report.gate.blocked` (ScriptsTab.tsx). The MCP tool text only says "pg_dump-style", so
AI output keeps failing on rules and parser limits nobody told it about.

## Goals
1. A script that is "Needs changes" always says why: every parse error, blocked rule, warning, orphan and dry-run
   failure, with line/table and a fix hint, on the page and in MCP reports.
2. Flexible: valid SQL that only breaks a fixable gate rule is adjusted, not failed. Valid SQL the parser does not
   know becomes "skipped with reason" where safe, else an error with a copyable fix.
3. MCP teaches exact syntax so the first try passes.

## Non-goals / anti-goals
- Never run script SQL (parser stays allow-list -> gated ops). No silent change: every adjustment is listed.
- Not "any SQL passes": DROP/UPDATE/DELETE/TRUNCATE and arrays stay errors, with the reason.

## Decided (Vynn): auto-fix with a switch
A gate violation that carries a `suggestion` is applied automatically (varchar(100) -> text) and listed under
"Adjusted" (page + report.adjusted + MCP). Setting `scripts.autoFix` (default on) turns it off; off = reasons only.

## Parts (one PR each)
1. **Show everything.** Render gate.blocked / warnings / dry_run.safe_error in ScriptsTab; `trim_report` keeps them
   for MCP; add a one-line `summary` and per-item `fix` to the report.
2. **Flexible.** Auto-fix loop in validate (apply suggestion to the mapped ops, re-run gate once, record
   report.adjusted). Widen parser for common valid SQL (IF NOT EXISTS, composite keys the gate can hold, more
   types), the rest to `skipped`.
3. **MCP master.** New read tool `get_script_syntax` (allowed statements, types, defaults, rules incl. live
   gate rules, a template, common-fail table); submit_script/validate_script/get_script text point to it and
   return `fix` hints.

## Approaches considered
A reasons only (cheap, file still fails); B auto-fix always (hides policy); C auto-fix + switch (chosen).

## Left to builder
Which rule suggestions are safe to auto-apply (start: those with a `suggestion` field); exact parser widening
list (driven by test fixtures, dercim file as one).
