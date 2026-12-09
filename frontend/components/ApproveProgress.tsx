"use client";

import type { BackgroundJob, Change } from "@/lib/api";
import { fmtSize } from "@/lib/format";
import type { Run } from "@/lib/useChanges";
import { Button } from "@/components/ui";
import { ScriptProgress, type Step } from "./ScriptProgress";

/** The steps of a kind of job: [phase, title]. A phase the job reports picks the active step. */
export type Order = [string, string][];

const FILE_STEPS: Order = [["backup", "Backup"], ["reading", "Reading the file"], ["parsing", "Parsing"], ["loading", "Loading rows"]];
const PLAIN_STEPS: Order = [["backup", "Backup"], ["loading", "Applying"]];
export const SCAN_STEPS: Order = [["reading", "Reading records"], ["comparing", "Comparing"], ["saving", "Saving groups"]];
export const REINDEX_STEPS: Order = [["reading", "Reading the schema"], ["embedding", "Embedding"], ["saving", "Saving"]];

const DETAIL: Record<string, string> = {
  queued: "Starting", backup: "Backing up", reading: "Reading", parsing: "Parsing", loading: "Loading", comparing: "Comparing", embedding: "Embedding", saving: "Saving",
};

/** What the counts of the running step say, in words. `bytes` names the phases that count bytes of a file;
 * characters parsed show only as a percentage. */
function countText(job: BackgroundJob, bytes: string[]): string {
  const done = job.done ?? 0;
  if (bytes.includes(job.phase)) return job.total ? `${fmtSize(done)} / ${fmtSize(job.total)}` : "";
  if (job.phase === "parsing" || job.phase === "backup" || !done) return job.item ?? "";
  const rows = job.total ? `${done.toLocaleString()} / ${job.total.toLocaleString()} rows` : `${done.toLocaleString()} rows`;
  return job.item ? `${rows} · ${job.item}` : rows;
}

export function runSteps(order: Order, job: BackgroundJob, bytes: string[] = []): Step[] {
  const phase = job.phase || "queued";   // the process is still starting: it has not reported a step yet
  const at = Math.max(0, order.findIndex(([key]) => key === phase));   // queued: the first step is next
  return order.map(([key, title], i): Step => {
    if (job.state === "done" || i < at) return { key, title, state: "done", detail: "" };
    if (i > at) return { key, title, state: "waiting", detail: "" };
    if (job.state === "failed") return { key, title, state: "failed", detail: "" };
    return {
      key, title, state: "active", detail: DETAIL[phase] ?? "Working", done: job.done, total: job.total,
      count: countText(job, bytes), since: job.stage_started,
    };
  });
}

export function approveSteps(change: Change, job: BackgroundJob): Step[] {
  return runSteps(change.source === "script" ? FILE_STEPS : PLAIN_STEPS, job, ["reading"]);
}

/** One job as it runs: the steps, the real counts, what it did so far, and a failed job's message. */
export function RunProgress({ order, run, bytes = [], onRetry }: { order: Order; run: Run; bytes?: string[]; onRetry?: () => void }) {
  const { job, lost } = run;
  const live = job.state === "queued" || job.state === "running";
  return (
    <div className="approve-run">
      <ScriptProgress steps={runSteps(order, job, bytes)} activity={job.activity} />
      {live && lost && <p className="muted small">Reconnecting… it keeps running.</p>}
      {job.state === "failed" && (
        <>
          <p className="problems" role="alert">{job.error}</p>
          {onRetry && <Button variant="primary" icon="check" onClick={onRetry}>Try again</Button>}
        </>
      )}
    </div>
  );
}

/** The approve (or revert) of one change, as it runs. */
export function ApproveProgress({ change, run, onRetry }: { change: Change; run: Run; onRetry?: () => void }) {
  return <RunProgress order={change.source === "script" ? FILE_STEPS : PLAIN_STEPS} run={run} bytes={["reading"]} onRetry={onRetry} />;
}
