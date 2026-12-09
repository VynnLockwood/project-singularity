"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, getJob, jobsFor, type BackgroundJob } from "./api";

export const isLive = (job: BackgroundJob | null | undefined): boolean => job?.state === "queued" || job?.state === "running";

const LOST_AFTER = 3;

/**
 * Polls a job until it ends and reports each state. A poll that fails is asked again on the next tick (the job
 * runs in another process, so a lost answer says nothing about it); `onLost` turns true after a few misses in a row
 * and false when an answer comes back. A job that no longer exists ends the polling. Returns a stop function.
 */
export function followJob(
  id: number, on: (job: BackgroundJob) => void, onLost: (lost: boolean) => void = () => {}, every = 1000,
): () => void {
  let stopped = false;
  let misses = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const tick = async () => {
    try {
      const job = await getJob(id);
      if (stopped) return;
      misses = 0; onLost(false); on(job);
      if (!isLive(job)) return;
    } catch (e) {
      if (stopped) return;
      if (e instanceof ApiError && e.status === 404) { onLost(true); return; }
      misses += 1;
      if (misses >= LOST_AFTER) onLost(true);
    }
    timer = setTimeout(tick, every);
  };
  void tick();
  return () => { stopped = true; if (timer) clearTimeout(timer); };
}

export interface UseJob {
  /** The live job of this target, or the one that just ended; null when there is none. */
  job: BackgroundJob | null;
  /** Why it could not start, or why the job failed. Empty otherwise. */
  error: string;
  /** The page lost touch with the job for a few seconds: show it quietly, not as an error. */
  lost: boolean;
  /** Ask the server to start (the callback returns the job); the page then follows it. */
  start(begin: () => Promise<BackgroundJob>): Promise<void>;
}

/** One target's job: re-attaches to a running one after a reload, follows a new one, ends with done or failed. */
export function useJob(target: string): UseJob {
  const [job, setJob] = useState<BackgroundJob | null>(null);
  const [error, setError] = useState("");
  const [lost, setLost] = useState(false);
  const stop = useRef<() => void>(() => {});

  const follow = useCallback((first: BackgroundJob) => {
    stop.current();
    setJob(first);
    if (!isLive(first)) { setError(first.state === "failed" ? first.error : ""); return; }
    stop.current = followJob(first.id, (j) => {
      setJob(j);
      setError(j.state === "failed" ? j.error : "");
    }, setLost);
  }, []);

  useEffect(() => {
    let current = true;
    setJob(null); setError(""); setLost(false);   // another target: nothing of the last one stays on screen
    if (!target) return;
    jobsFor(target).then((list) => {
      const live = list.find(isLive);
      if (current && live) follow(live);
    }).catch(() => {});
    return () => { current = false; stop.current(); };
  }, [target, follow]);

  const start = useCallback(async (begin: () => Promise<BackgroundJob>) => {
    setError("");
    try { follow(await begin()); } catch (e) { setError(e instanceof ApiError ? e.message : "Could not start."); }
  }, [follow]);

  return { job, error, lost, start };
}
