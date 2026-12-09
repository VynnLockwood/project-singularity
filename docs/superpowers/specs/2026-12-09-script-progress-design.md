# Scripts page: real progress from upload to approval

## Why
A 50 MB script looks frozen. Upload sits at 0% and then jumps, the check shows only a phase name,
sizes are raw bytes, and Submit ended in "request failed (504)" although it had succeeded.

## Goals
- Every long step shows movement taken from real work: upload, check, submit.
- The person can see what the server is doing and whether it is still alive.
- Sizes read as B, KB, MB or GB (the largest unit that fits).
- A slow step never ends in a false error.

Not in scope: the Import tab, the approval screen, making the check itself faster.
Anti-goal: a bar that moves on a timer, or runs ahead of the work.

## Cause of the 504
`submit` runs inside the request: it reads the file again, parses it, maps every row and proposes the
change. nginx's `/api/scripts` location sets no `proxy_read_timeout`, so the default 60 s applies.
The server finished (script #46 became change #134) after the browser had been told it failed.
That Submit took over 60 s is inferred from this, not timed.

## Approaches
- A. Real counters, polled about every second. Fits the existing background check. **Chosen.**
- B. Server push (stream or socket). Faster updates, but new reconnect and proxy handling.

## The page
    poc_vspp_load.sql · 50.3 MB · script #46 · poc_vspp

    ✓ Upload       50.3 MB                         0:12
    ✓ Check        37 tables · 164,818 rows        1:40
    ● Submit       ████████████░░░░░  68%          0:41
                   Reading rows 112,000 / 164,818
    ○ Approval     waits for an approver

    Activity
    10:18:02  Parsed 164,818 statements
    10:19:14  Checked der_project 6,691 rows

- The file picker folds into the summary line, with "Choose another file".
- One main button follows the state: Check → Submit for approval → View change #134.
- Errors appear under the step that failed, with line numbers as today.

## Progress
- Upload: bytes sent, including inside each 8 MB part. A retried part does not count twice.
- Check stages and what each counts: Starting (timer), Reading (bytes), Parsing (characters of the
  file), Checking (rows), Dry run (rows loaded, then the current table).
- A step that cannot be counted shows its name and a running timer, with no percentage.
- The server saves stage, done, total, current table and recent activity at most twice a second.
- The page polls every second. The bar eases toward the last real value and never passes it.
- No heartbeat for a while: say the job seems stopped and offer Try again.
- Reloading the page picks the running job up again.
- Activity holds table names and counts only, never row values.

## Submit
- Submit becomes a background job like the check, and returns at once.
- One submit per script: a second click or a retry while running joins the running job, and a
  submitted script returns its existing change.
- A failure leaves the script validated with a plain reason.
- If a request fails, the page asks the script for its real status before showing an error.

## Left to the builder
Field names, how counters reach the parser and executor, activity length, stale timeout.

## Proof
Tests for the counters, the single-change guarantee, the false-error case and the size format.
One run with a file of about 50 MB, watching that no step looks frozen.
