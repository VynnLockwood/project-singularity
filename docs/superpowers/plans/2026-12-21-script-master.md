# Script Master Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A script marked "Needs changes" always says why, valid SQL that only breaks a fixable rule is adjusted instead of failed, and the MCP teaches the exact syntax.

**Architecture:** The validator (`backend/scripts/validate.py`) already builds one report; we group and explain gate hits in it, add an opt-out auto-fix pass between mapping and the gate, and expose a read-only `get_script_syntax` MCP tool built from the parser's own constants and the live rules. Three PRs, in order: 1 (Tasks 1-2), 2 (Tasks 3-5), 3 (Tasks 6-8).

**Tech Stack:** Django, pglast, pytest (`backend/tests`), Next.js + vitest (`frontend/components`), FastMCP (`backend/mcp_server`).

**Spec:** `docs/superpowers/specs/2026-12-21-script-master-design.md`

## Global Constraints

- Script SQL is never executed; the parser stays an allow-list that produces gated ops.
- Every adjustment is listed (`report.adjusted`); nothing changes silently.
- Setting `scripts.autoFix` (default `true`) turns auto-fix off; off = reasons only.
- DROP, UPDATE, DELETE, TRUNCATE and arrays stay errors, each with a reason.
- Reply and doc style for Vynn: short, plain words.

## Review Focus

- A script with only blocked rule hits (the dercim file: 107 `auditColumns`) must show reasons on page and in MCP, never a bare "Needs changes".
- 200+ identical hits must collapse into one group with a count, not 200 lines.
- Auto-fix off must give the old fail result, plus reasons.
- A rule hit with no applicable fixer must stay blocked, not vanish.
- `get_script_syntax` must stay in sync with the parser (types list comes from code, not copy-paste).

---

### Task 1: Group and explain gate hits in the report

**Files:**
- Modify: `backend/scripts/validate.py`, `backend/scripts/service.py` (`trim_report`)
- Test: `backend/tests/test_script_report_reasons.py`

**Interfaces:**
- Produces: `report["gate"]["groups"]: list[{"rule": str, "severity": "block"|"warn", "count": int, "example": str, "suggestion": str|None}]` and `report["summary"]: str` (one line, never empty when `ok` is false). `trim_report` keeps at most 20 `blocked` and 20 `warnings` items and always keeps `groups` and `summary`.

- [ ] **Step 1:** Write `test_blocked_rules_have_groups_and_summary` (a script of 3 tables with `created_by varchar(100)`; assert `report["ok"] is False`, `report["errors"] == []`, one group with `rule == "auditColumns"`, `count == 3`, `suggestion == "text"`, and `"auditColumns"` in `report["summary"]`) and `test_trim_report_keeps_groups` (205 blocked items -> `len(trimmed["gate"]["blocked"]) == 20`, groups intact).
- [ ] **Step 2:** Run `cd backend && pytest tests/test_script_report_reasons.py -v`; expect FAIL (no `groups`).
- [ ] **Step 3:** Add `_group_gate(gate: dict) -> list[dict]` and `_summary_line(report: dict) -> str` in `validate.py`, called at the end of `validate()` before `_save`. Summary names the first failing stage (parse / mapping / rules / links / trial load) and counts.
- [ ] **Step 4:** Update `trim_report` as in Interfaces. Run the test file plus `pytest tests/test_script_mcp.py tests/test_script_jobs.py -q`; expect PASS.
- [ ] **Step 5:** Commit `scripts: group gate hits and add a one-line summary`.

### Task 2: Scripts page shows every reason

**Files:**
- Modify: `frontend/components/ScriptsTab.tsx` (report block ~line 676-700, `Report` type)
- Test: `frontend/components/ScriptsTab.test.tsx`

**Interfaces:**
- Consumes: Task 1 `gate.groups`, `gate.blocked`, `gate.warnings`, `summary`.

- [ ] **Step 1:** Write `shows blocked rule groups when there are no parse errors`: render with a failed report (`errors: []`, one group `auditColumns` count 107, suggestion `text`); assert text "auditColumns", "107", and the summary are visible. Add `never renders an empty failure` (report not ok, everything empty -> shows `summary` or "The check failed without a reason; run it again").
- [ ] **Step 2:** Run `cd frontend && npx vitest run components/ScriptsTab.test.tsx`; expect FAIL.
- [ ] **Step 3:** In the `!report.ok` block render the summary, each group (rule, count, example, "Suggested: ..."), a `<details>` with the first 20 blocked items, and warnings. Add the new fields to the `Report` type.
- [ ] **Step 4:** Run vitest for the file; expect PASS. Commit `scripts page: show blocked rules and warnings`.
- [ ] **Step 5:** Open PR 1.

### Task 3: `scripts.autoFix` setting

**Files:** Modify `backend/config/siconfig.py` (defaults: `"scripts": {"autoFix": True}`), `singularity.yaml`. Test: `backend/tests/test_config_scripts.py` (`get_config()["scripts"]["autoFix"] is True`; yaml override to false is honored).

- [ ] Write test, run (FAIL), add default + yaml entry, run (PASS), commit `config: scripts.autoFix`.

### Task 4: Auto-fix pass

**Files:**
- Create: `backend/scripts/autofix.py`
- Modify: `backend/scripts/validate.py` (`_run`, after first `check.run`)
- Test: `backend/tests/test_script_autofix.py`

**Interfaces:**
- Produces: `apply_fixes(ops: list[dict], violations: list[dict]) -> tuple[list[dict], list[dict]]` returning new ops and `adjusted` entries `{rule, count, change}` (e.g. `{"rule": "auditColumns", "count": 107, "change": "varchar(100) -> text"}`). `FIXERS: dict[str, Callable]` keyed by rule name; first fixer: `auditColumns` (set the column type to the violation's `suggestion`).
- `report["adjusted"]: list[dict]` (always present, `[]` when none).

- [ ] **Step 1:** Tests: `test_audit_columns_fixed` (3 tables, auto-fix on -> `report["ok"]`, `adjusted[0]["count"] == 3`, ops have `created_by` as text), `test_autofix_off_keeps_block` (setting false -> `ok` False, no `adjusted`), `test_unfixable_hit_stays_blocked` (violation without a fixer remains in `gate.blocked`), `test_second_pass_clean_only` (fix runs once, gate re-run once).
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement `apply_fixes`; in `_run`, if `get_config()["scripts"]["autoFix"]` and `res.blocked`, call it, re-run `check.run` once on the new ops, use that result. Fixed ops feed the orphan check and dry run. `submit` must produce the same ops: store `adjusted` and have `_bound_ops` in `service.py` re-apply `apply_fixes` when `report.adjusted` is non-empty.
- [ ] **Step 4:** Run the new tests + `pytest tests/test_script_* -q`; expect PASS. Add the dercim-style fixture to `tests/data/` (a trimmed copy, 5 tables) and assert it validates ok.
- [ ] **Step 5:** Page: list `adjusted` under "Adjusted" (small addition to `ScriptsTab.tsx` + one vitest). Commit.

### Task 5: Widen the parser (fixture-driven)

**Files:** Modify `backend/scripts/sqlparse.py`. Test: `backend/tests/test_script_parser_widen.py`.

- [ ] One test per accepted form, each asserting `errors == []` and the resulting op: `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, `DROP VIEW IF EXISTS` (view made earlier in script), `CREATE OR REPLACE VIEW`, `ALTER TABLE ONLY` forms already seen in pg_dump, `character varying`/`timestamp without time zone` spellings. Keep rejects with tests: `DROP TABLE`, `UPDATE`, `DELETE`, arrays still error with the same message.
- [ ] Implement each as a plain create (the dry run reports a clash). Anything the gate cannot hold goes to `skipped` via `_skip_kind`, with a reason. Run `pytest tests/test_script_* -q`; commit; open PR 2.

### Task 6: `get_script_syntax` tool

**Files:**
- Modify: `backend/mcp_server/tools.py` (add `get_script_syntax(user) -> dict`, `TOOL_ROLES["get_script_syntax"] = "editor"`, register in the dispatch table), `backend/mcp_server/app.py` (tool), `backend/chat/toolspecs.py` if parity tests require
- Test: `backend/tests/test_script_syntax_tool.py`, plus update `test_mcp_parity.py` / `test_mcp_tools_registry.py`

**Interfaces:**
- Produces: `{"statements": {"allowed": [...], "skipped": [...], "rejected": [{"what", "why", "instead"}]}, "types": [...], "defaults": [...], "rules": [live active rules: name, severity, description], "limits": {...}, "template": "<runnable example script>", "fix_table": [{"error", "fix"}]}`. `types` comes from `gate.operations` / `sqlparse._SIMPLE_TYPES`, not a copy.

- [ ] Tests: result has `types` equal to the parser's list; `rules` include `auditColumns`; the `template` validates `ok` through `validate` (so the doc cannot rot); role viewer is refused.
- [ ] Implement; run tests; commit.

### Task 7: Fix hints on errors

**Files:** Create `backend/scripts/hints.py` (`fix_for(message: str) -> str | None`); modify `validate._add_error` to set `fix`. Test: `backend/tests/test_script_hints.py` (one case per `_Reject` family: type, composite key, ON UPDATE, DROP, UPDATE, long identifier). Page shows `fix` in the error details.

- [ ] Test, implement, run, commit.

### Task 8: Tool text points to the syntax tool

**Files:** Modify `submit_script`, `validate_script`, `get_script` descriptions in `backend/mcp_server/app.py` and the server `instructions` string ("call get_script_syntax before writing a script"). Test: `test_mcp_tools_registry.py` asserts the descriptions mention `get_script_syntax`.

- [ ] Edit, run `pytest tests -q -k "mcp or script"`, commit, open PR 3.

## Self-review

- Spec coverage: goal 1 = Tasks 1-2, 7; goal 2 = 3-5; goal 3 = 6-8; switch = Task 3-4. Non-goals kept by Task 5's reject tests.
- Left open for the implementer: exact wording of summaries and hints; which extra rules get fixers later (only `auditColumns` now).
