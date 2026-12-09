"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError, approveAsync, decide as sendDecision, getChange, getQueue, liveJobs, type BackgroundJob, type Change, type Me,
} from "./api";
import { canDecide, upsert } from "./changes";
import { connectEvents } from "./events";
import { followJob } from "./useJob";

/** The approve job of one change: what the page shows in place of its buttons. */
export interface Run { job: BackgroundJob; lost: boolean }

export interface Changes {
  /** Newest known copy of every change seen in this session. */
  live: Change[];
  /** Pending changes this person can decide, oldest first. */
  mine: Change[];
  online: boolean;
  /** Id of the change a decision is in flight for (an approve counts until its job ends). */
  deciding: number | null;
  /** Approve jobs by change id: running ones, and failed ones until the next try. */
  jobs: Record<number, Run>;
  error: string;
  /** Bumps when a schema change is applied, so schema views reload. */
  schemaKey: number;
  /** Record a change proposed from this browser. */
  add(change: Change): void;
  decide(change: Change, action: "approve" | "reject"): Promise<void>;
}

/** How busy the review queue is, from 0 (empty) to 1 (five or more waiting). Drives the background. */
export function activityLevel(pending: number): number {
  return Math.max(0, Math.min(1, pending / 5));
}

/** Owns the live list of changes: the first load, the event stream and decisions. */
export function useChanges(me: Me, onEvent?: (change: Change, prev: Change | undefined) => void): Changes {
  const [live, setLive] = useState<Change[]>([]);
  const [online, setOnline] = useState(false);
  const [deciding, setDeciding] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [schemaKey, setSchemaKey] = useState(0);
  const [jobs, setJobs] = useState<Record<number, Run>>({});
  const known = useRef(new Map<number, Change>());
  const stops = useRef(new Map<number, () => void>());
  const listener = useRef(onEvent);
  listener.current = onEvent;

  const record = useCallback((change: Change) => {
    const prev = known.current.get(change.id);
    known.current.set(change.id, change);
    setLive((l) => upsert(l, change));
    if (change.status === "applied" && change.kind === "schema" && prev?.status !== "applied") setSchemaKey((k) => k + 1);
    return prev;
  }, []);

  const dropJob = useCallback((id: number) => setJobs((j) => { const { [id]: _gone, ...rest } = j; return rest; }), []);

  /** Follow one change's approve job; when it ends, fetch the change so the card shows its real status. */
  const watch = useCallback((change: Change, first: BackgroundJob) => {
    stops.current.get(change.id)?.();
    setDeciding(change.id);
    setJobs((j) => ({ ...j, [change.id]: { job: first, lost: false } }));
    const settle = async () => {
      try {
        record({ ...change, ...(await getChange(change.id)) });
      } catch {
        setError("The change was applied or refused, but its status could not be loaded. Reload the page.");
      }
      dropJob(change.id);
      setDeciding((d) => (d === change.id ? null : d));
    };
    stops.current.set(change.id, followJob(first.id, (job) => {
      setJobs((j) => ({ ...j, [change.id]: { job, lost: false } }));
      if (job.state === "done") void settle();
      if (job.state === "failed") setDeciding((d) => (d === change.id ? null : d));
    }, (lost) => setJobs((j) => (j[change.id] ? { ...j, [change.id]: { ...j[change.id], lost } } : j))));
  }, [record, dropJob]);

  useEffect(() => {
    let current = true;
    getQueue().then(async (q) => {
      if (!current || !Array.isArray(q)) return;
      q.forEach(record);
      // an approve that was running when this page opened: watch it instead of offering the button again
      const live = await liveJobs().catch(() => []);
      if (!current) return;
      for (const job of live) {
        const change = job.kind === "approve" ? known.current.get(Number(job.target.split(":")[1])) : undefined;
        if (change) watch(change, job);
      }
    }).catch(() => {});
    const stop = connectEvents((e) => { const prev = record(e.change); listener.current?.(e.change, prev); }, setOnline);
    const followers = stops.current;
    return () => { current = false; stop(); followers.forEach((f) => f()); followers.clear(); };
  }, [record, watch]);

  const decide = useCallback(async (change: Change, action: "approve" | "reject") => {
    setDeciding(change.id);
    setError("");
    try {
      if (action === "approve") {
        watch(change, await approveAsync(change.id));   // stays "deciding" until the job ends
        return;
      }
      record({ ...change, ...(await sendDecision(change.id, action)) });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not record the decision.");
      setDeciding(null);
      return;
    }
    setDeciding(null);
  }, [record, watch]);

  const add = useCallback((change: Change) => { record(change); }, [record]);
  const mine = useMemo(() => live.filter((c) => canDecide(me, c)), [live, me]);

  return { live, mine, online, deciding, jobs, error, schemaKey, add, decide };
}
