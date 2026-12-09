# Script Progress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upload, check and submit on the Scripts page show real progress, and a slow submit never reports a false error.

**Architecture:** The background process writes throttled counters into `Script.report`; the page polls them every second. Submit becomes a second background job under `report["submit"]`. Upload progress comes from `XMLHttpRequest.upload.onprogress`.

**Tech Stack:** Django, pytest, Next.js 15, React 19, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-09-script-progress-design.md`

## Global Constraints
- No percentage without a real `done` and `total`; the bar never passes the last real value.
- Activity and `item` hold table names and counts only, never row values or statement text.
- Server writes progress at most every 0.5 s; the page polls every 1 s.
- Sizes: B, KB, MB, GB, base 1024, one decimal above B.
- The synchronous validate and submit calls (MCP, imports) keep their current behaviour.
- No new dependencies. Each task: failing test first, then commit with the session attribution lines.

## Review Focus
1. Submit clicked twice, or from two tabs: one Change (Task 3).
2. Progress written while the script row is locked would hang or stay invisible: ops are built before the lock (Task 3).
3. Re-check requested while a submit runs: refused with 409 (Task 3).
4. Upload part retried: the bar does not count those bytes twice or go past 100% (Task 5).
5. Submit request fails but the job started or finished: the page shows the real status (Task 6).

### Task 1: Progress reporter
**Files:** Create `backend/scripts/progress.py`; Test `backend/tests/test_script_progress.py`
**Produces:** `Progress(write: Callable[[dict], None], clock=time.monotonic, interval=0.5)` with `stage(name: str, total: int | None = None)`, `advance(done: int, item: str | None = None)`, `log(text: str)`. Each write is `{"phase", "done", "total", "item", "stage_started", "activity": [{"at", "text"}]}`.
- [ ] Tests: `stage` and `log` write at once; 100 `advance` calls within 0.5 s write once; `done` is clamped to `total`; `activity` keeps the last 20.
- [ ] Run `cd backend && pytest tests/test_script_progress.py -q`: FAIL (no module). Implement. PASS. Commit.

### Task 2: Counters in the check
**Files:** Modify `backend/scripts/{storage,sqlparse,mapping,validate,jobs}.py`, the executor module that holds `_bulk_insert`; Test `backend/tests/test_script_progress.py`
**Consumes:** `Progress`.
**Produces:** optional callbacks, default `None`: `read_text(script, on_bytes(done))`, `parse_script(text, on_pos(done, total))`, `apply_mapping(parsed, mapping, external_state, on_rows(table, done))`, `executor.execute(..., on_rows(table, done))`. `validate(..., progress: Progress)` replaces the phase callback. `jobs._write(script_id, path: str | None, data: dict)` merges into a report that is still running.
- Totals: reading = `script.size` bytes; parsing = characters; checking = row total if known without a second read, else none; dry_run = sum of `expected_rows`.
- Count every 1,000 rows, not every row.
- [ ] Tests: validating a script with 2,500 rows in two tables records the stages reading, parsing, checking, dry_run in order; reading and parsing end with `done == total`; dry_run ends at 2,500; no activity text contains a value from the rows.
- [ ] FAIL, implement, PASS; then `pytest tests -q -k script`: all pass. Commit.

### Task 3: Submit as a background job
**Files:** Modify `backend/scripts/{service,jobs,api}.py`; Create `backend/scripts/management/commands/submit_script_job.py`; Test `backend/tests/test_script_submit_job.py`
**Produces:** `POST /api/scripts/<id>/submit?async=1` returns 202 `{"state": "running"}`, or 200 `{"change_id"}` if already submitted. `jobs.start_submit(user, script_id, note)`, `jobs.run_submit(script_id)`. `report["submit"] = {state: running|done|failed, message?, heartbeat, ...Progress fields}`. Stages: reading, parsing, checking, proposing (no total).
- `service.submit(..., progress=None)`: read, parse and map **before** `transaction.atomic()`; inside the lock re-check status, validated schema, sha256 and mapping, then propose.
- Permission and status errors are raised by `start_submit` itself, with the same codes as today.
- Running submits count toward `MAX_RUNNING`. Heartbeat every 5 s; stale after 120 s (checks too).
- [ ] Tests: two `start_submit` calls spawn one process; running the job twice leaves one Change; `validate?async=1` during a submit is 409; a mapping changed between building and locking fails with the script still `validated`; a stale submit reads as failed and can be started again.
- [ ] FAIL, implement, PASS; `pytest tests -q -k script`. Commit.

### Task 4: Readable sizes
**Files:** Create `frontend/lib/format.ts`, `frontend/lib/format.test.ts`; Modify `frontend/components/ScriptsTab.tsx`
**Produces:** `fmtSize(n: number): string`
- [ ] Tests: `0 B`, `1023 B`, `1.0 KB` (1024), `50.3 MB` (52700260), `1.5 GB` (1610612736).
- [ ] FAIL, implement, replace `fmtBytes` and the raw byte count, `npm test`. Commit.

### Task 5: Smooth upload progress
**Files:** Modify `frontend/lib/api.ts` and its upload tests
**Produces:** same `uploadScriptChunked` signature; `onProgress(done, total)` now fires inside a part, sending parts with `XMLHttpRequest`. Retry, CSRF, abort and error behaviour unchanged.
- [ ] Tests: a progress event halfway through part 2 reports `chunk_bytes + half`; after a retry `done` never goes down and never exceeds `total`; existing retry and abort tests pass.
- [ ] FAIL, implement, PASS. Commit.

### Task 6: The page
**Files:** Create `frontend/components/ScriptProgress.tsx` and test; Modify `ScriptsTab.tsx`, `ScriptsTab.test.tsx`, `lib/api.ts`, `app/shell.css`
**Consumes:** report shapes from Tasks 2 and 3, `fmtSize`.
**Produces:** `submitScriptAsync(id, note?)`; `<ScriptProgress steps={Step[]} activity={…} />`, `Step = {key: "upload"|"check"|"submit"|"approval", state: "waiting"|"active"|"done"|"failed", detail: string, done?: number, total?: number, since?: string}`.
- Layout as in the spec: summary line with "Choose another file", four steps, activity list, one main button (Check → Submit for approval → View change #N). Errors, mapping and paste stay as they are.
- Bar: `role="progressbar"`, CSS width transition under 1 s, none with reduced motion. No `total`: name and running timer.
- [ ] Tests: counts and percentage render; no `aria-valuenow` without a total; reload during a submit resumes it; a 504 from submit with a script that is `submitted` shows "View change #134" and no alert; with `report.submit` running it follows the job; a failed job shows its message and Try again.
- [ ] FAIL, implement, `npm test && npm run typecheck && npm run build`. Commit.

### Task 7: Real run
- [ ] Generate a ~50 MB script with ~165,000 rows, run upload, check and submit against a local stack, screenshot each step, and record each stage's duration and the longest gap with no visible change (target: under 3 s, except uncountable steps, where the timer ticks). Report the numbers.
