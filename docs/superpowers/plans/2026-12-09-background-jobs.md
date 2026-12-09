# Background Jobs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Approve, revert, backup, duplicates, exports and reindex run as background jobs with real progress, so no web request waits past Cloudflare's 100 s, and approving a big script no longer hits the 120 s statement limit.

**Architecture:** A new `runner` app holds a `Job` table and one child process `manage.py run_job <id>`. Actions register a function `fn(job, track)`; the request checks permission and state, creates the job and returns at once. The page polls `GET /api/jobs/<id>` and shows the existing `ScriptProgress` view.

**Tech Stack:** Django, pytest, Next.js 15, React 19, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-09-background-jobs-design.md`

## Global Constraints
- No web request starts work that can run past a few seconds; it returns 202 with a job.
- Progress holds table names and counts only, never row values or SQL text; at most one write per 0.5 s; page polls every 1 s.
- One live job per target (for example `change:135`); a second start returns the running job.
- Heartbeat every 5 s; no beat for 120 s reads as stopped; one failed beat write never stops the beating.
- At most `MAX_RUNNING = 3` jobs run at once; the rest stay `queued` and say so.
- Existing synchronous behaviour stays for MCP tools and for calls without `?async=1`.
- Commits: author `VynnLockwood <nolanrobinson490@gmail.com>`, trailer lines from the session attribution. Failing test first, every task.

## Review Focus
1. Approve clicked twice or from two tabs: one apply, one job (Task 2).
2. Reject or re-check while a change is being approved is refused (Task 2).
3. Script parse time is outside the 120 s statement limit: parsing happens before the load connection opens (Task 2).
4. Job process dies: job reads as failed, change is not left half-applied, and approve can be started again (Task 2).
5. A lost poll request never shows a false error and a reload re-attaches (Task 3).

### Task 1: The runner
**Files:** Create `backend/runner/{__init__,models,registry,service,views,apps}.py`, `backend/runner/management/commands/run_job.py`, migration; Modify `config/settings.py` (INSTALLED_APPS), `config/urls.py`; Test `backend/tests/test_runner.py`
**Produces:** `Job(kind, target, user, state, phase, done, total, item, activity, heartbeat, result, error, args, created_at, finished_at)`; `registry.register(kind: str, check: Callable[[user, target, args], None], run: Callable[[Job, Progress], dict | None])`; `service.start(user, kind, target, **args) -> Job` (calls `check` in the request, returns the live job for the same target if one runs, creates a queued job, starts the child when fewer than MAX_RUNNING run); `service.run(job_id)`; `GET /api/jobs/<id>`, `GET /api/jobs?target=`; `/api/jobs/<id>` visible to the job's user and approvers.
- [ ] Tests: two starts for one target make one job and one process; `run` records phases from `Progress`, ends `done` with `result`; an exception ends `failed` with a short message; a job with no beat for 120 s reads as `failed`; a failed beat write does not stop beating; the fourth start waits `queued` and starts when one ends; a refused `check` raises in `start` and creates nothing.
- [ ] Run `pytest backend/tests/test_runner.py -q`: FAIL. Implement. PASS. Commit.

### Task 2: Approve in the background
**Files:** Modify `backend/approvals/{service,views}.py`, `backend/scripts/rowsource.py`; Test `backend/tests/test_approve_job.py`
**Consumes:** Task 1 `registry`, `service.start`.
**Produces:** `service.approve(user, change_id, progress=None)`; `POST /api/changes/<id>/approve?async=1` returns 202 `{job_id}` (or the running job); kind `"approve"`, target `change:<id>`.
- A script change reads and parses its file before the load connection opens, reporting stages Backup, Reading, Parsing, Loading (total = sum of `expected_rows`, item = table), Done; `make_row_source(script, parsed=...)` gets the parsed script.
- Reject, re-check and a second approve are refused with "being approved" while the job runs.
- [ ] Tests: two async approves make one job and one apply; a script change records the stages in order and ends applied with `Loading` done == total; the file is parsed before `executor.execute` opens its connection (monkeypatch order); reject while running is 409; a killed job leaves the change `pending` and approve can start again; sync approve and MCP behave as before (existing tests pass).
- [ ] FAIL, implement, PASS; `pytest -q -k "approv or script or change"`. Commit.

### Task 3: The page for jobs
**Files:** Create `frontend/lib/useJob.ts`, `frontend/lib/useJob.test.ts`; Modify `frontend/lib/api.ts`, the Activity view component and its test, `frontend/components/ScriptProgress.tsx` (reuse, no new look)
**Produces:** `getJob(id)`, `jobsFor(target)`, `approveAsync(id)`; `useJob(target)` returns `{job, start, error}`, polls every 1 s, ends on done or failed, re-attaches after reload.
- Approve button turns into the step list with the bar inside the card; a lost poll is retried, with the real status asked before any error; failed shows its message and Try again.
- [ ] Tests: counts render; reload during a running approve re-attaches; a failed poll shows no alert; a failed job shows its message and retries; two tabs show the same job.
- [ ] FAIL, implement, `npm test && npm run typecheck && npm run build`. Commit.

### Task 4: Revert and backup
**Files:** Modify `backend/approvals/{service,views}.py`, the backup view and service; their frontend callers; Tests beside Task 2
- Kinds `"revert"` (target `change:<id>`) and `"backup"` (target `backup:<schema>`) with `?async=1`, same refusals as today in the request.
- [ ] Tests per kind: one job per target, stages and result, refusal in the request, killed job can restart; frontend shows progress. FAIL, implement, PASS. Commit.

### Task 5: Duplicates
**Files:** Modify `backend/duplicates/{service,views}.py` and the Duplicates view; Tests
- Kinds `"dup_scan"` (target `scan:<schema>.<table>`) and `"dup_merge"` (target `group:<id>`), progress by rows scanned.
- [ ] Tests as Task 4. FAIL, implement, PASS. Commit.

### Task 6: Exports
**Files:** Modify `backend/schema/views.py` export and CSV export; Create `GET /api/jobs/<id>/file`; frontend download buttons; Tests
- Kinds `"export"` and `"csv_export"`: the job writes a file under `EXPORT_DIR` and returns `{file, name, size}`; the file endpoint streams it for the job's user only; files older than 1 day are removed when a new export starts.
- [ ] Tests: file content equals today's sync output; another user gets 404; old files are removed. FAIL, implement, PASS. Commit.

### Task 7: Reindex
**Files:** Modify `backend/search/{indexer,views}.py`; Test
- Kind `"reindex"` replaces the bare thread; progress by items embedded; the existing sync call keeps working.
- [ ] Tests as Task 4. FAIL, implement, PASS. Commit.

### Task 8: Real run
- [ ] Local stack, a ~50 MB script with ~165,000 rows submitted then approved through a proxy that cuts any request at 10 s (standing in for the 100 s): the approve must end applied with the bar moving. Record longest unchanged stretch per stage. Also kill the job process mid-run and confirm failed and restartable. Report the numbers.
