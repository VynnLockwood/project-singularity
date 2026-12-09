# Long actions run in the background, with real progress

## Why
Cloudflare drops any request that takes over 100 s and shows 504, and this limit cannot be raised.
Approving a 52 MB script hit it: the page said 504, and change #135 also failed in the database with
`statement timeout`, because approve parses the whole file inside the first table load (a 120 s statement).
Any action that can run long with big data has the same risk.

## Goals
- No action the web page starts waits more than a few seconds in one request.
- Long actions show real progress (stage, counts, activity) and survive a page reload.
- The 120 s statement limit covers database work only, not file reading or parsing.
- One way of doing this, shared by every long action.

Not in scope: making the work itself faster; MCP tools (they keep answering when done).
Anti-goals: a bar that moves on a timer; two runs of the same action on the same thing at once.

## Approaches
- **A. One shared job runner. Chosen.** A Job table and one `manage.py run_job <id>` child process; each
  action registers a function; one progress component on the page.
- B. Copy the Scripts job code into each action: faster to start, six copies to maintain.

## The runner
- `Job`: kind, target (for example `change:135`), user, state (queued, running, done, failed), phase,
  done, total, item, activity (last 20), heartbeat, result (JSON), error, created, finished.
- `jobs.start(user, kind, target, **args)`: checks permission and state in the request (refusals come back
  at once, as today), creates the job and starts the child process. A running job for the same target is
  returned instead of starting a second one.
- The child runs the registered function with a `Progress` (the reporter from the Scripts work), beats
  every 5 s; no beat for 120 s reads as stopped. A failed heartbeat write does not stop the beating.
- At most N jobs run at once (setting, default 3); more wait in the queue and say so.
- `GET /api/jobs/<id>` and `GET /api/jobs?target=...` for the page. Same visibility rules as the target.
- The page polls every second; on a lost request it asks the job, never shows a false error.

## Actions moved to the runner (in this order)
1. Approve a change (data, schema, script, sql): stages Backup → Loading (table 12 / 37, rows) → Done.
   The change stays pending while it runs; Reject and a second Approve are refused with "being approved".
2. Revert a change.
3. Create a backup.
4. Duplicates scan and merge.
5. Schema export and table CSV export: the job writes the file, then the page downloads it.
6. Search reindex (now a thread that shows nothing).
Scripts check/submit and Imports keep their own jobs for now; moving them is a later step.

## Approve fix
Read and parse the script before the database work starts, so the 120 s limit covers only the load.

## The page
Activity queue: the Approve button becomes the step list with the bar while it runs, in the card itself.
A small "Running" list in the review tray shows jobs of this person, so leaving the page loses nothing.

## Left to the builder
Field names, the registry shape, the queue length shown, how exports clean up old files.

## Proof
Tests per action (one run per target, refusals in the request, progress stages, stale and retry, a lost
request). A real run approving a ~50 MB script through a proxy that cuts at 100 s.
