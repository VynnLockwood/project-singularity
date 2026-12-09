"use client";

import type { BackgroundJob, Change } from "@/lib/api";
import { fmtSize } from "@/lib/format";
import type { Run } from "@/lib/useChanges";
import { Button } from "@/components/ui";
import { ScriptProgress, type Step } from "./ScriptProgress";

const FILE_STEPS: [string, string][] = [["backup", "Backup"], ["reading", "Reading the file"], ["parsing", "Parsing"], ["loading", "Loading rows"]];
const PLAIN_STEPS: [string, string][] = [["backup", "Backup"], ["loading", "Applying"]];
const DETAIL: Record<string, string> = { queued: "Starting", backup: "Backing up", reading: "Reading", parsing: "Parsing", loading: "Loading" };

/** What the counts of the running step say, in words (characters parsed show only as a percentage). */
function countText(job: BackgroundJob): string {
  const done = job.done ?? 0;
  if (job.phase === "reading") return job.total ? `${fmtSize(done)} / ${fmtSize(job.total)}` : "";
  if (job.phase === "parsing" || job.phase === "backup" || !done) return job.item ?? "";
  const rows = job.total ? `${done.toLocaleString()} / ${job.total.toLocaleString()} rows` : `${done.toLocaleString()} rows`;
  return job.item ? `${rows} · ${job.item}` : rows;
}

export function approveSteps(change: Change, job: BackgroundJob): Step[] {
  const order = change.source === "script" ? FILE_STEPS : PLAIN_STEPS;
  const at = Math.max(0, order.findIndex(([key]) => key === job.phase));   // queued: the first step is next
  return order.map(([key, title], i): Step => {
    if (job.state === "done" || i < at) return { key, title, state: "done", detail: "" };
    if (i > at) return { key, title, state: "waiting", detail: "" };
    if (job.state === "failed") return { key, title, state: "failed", detail: "" };
    return { key, title, state: "active", detail: DETAIL[job.phase] ?? "Working", done: job.done, total: job.total, count: countText(job), since: job.stage_started };
  });
}

/** The approve of one change, as it runs: the steps, the real counts and what it did so far. */
export function ApproveProgress({ change, run, onRetry }: { change: Change; run: Run; onRetry?: () => void }) {
  const { job, lost } = run;
  const live = job.state === "queued" || job.state === "running";
  return (
    <div className="approve-run">
      <ScriptProgress steps={approveSteps(change, job)} activity={job.activity} />
      {live && lost && <p className="muted small">Reconnecting… the approve keeps running.</p>}
      {job.state === "failed" && (
        <>
          <p className="problems" role="alert">{job.error}</p>
          {onRetry && <Button variant="primary" icon="check" onClick={onRetry}>Try again</Button>}
        </>
      )}
    </div>
  );
}
