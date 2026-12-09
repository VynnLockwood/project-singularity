import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BackgroundJob } from "./api";

const getJob = vi.fn();
const jobsFor = vi.fn();
vi.mock("./api", async (orig) => ({ ...(await orig<typeof import("./api")>()), getJob: (...a: unknown[]) => getJob(...a), jobsFor: (...a: unknown[]) => jobsFor(...a) }));

import { ApiError } from "./api";
import { followJob, useJob } from "./useJob";

const job = (over: Partial<BackgroundJob> = {}): BackgroundJob => ({
  id: 7, kind: "approve", target: "change:135", state: "running", error: "", phase: "loading", done: 10, total: 100,
  item: "users", stage_started: null, activity: [], result: null, created_at: "", finished_at: null, ...over,
});

describe("followJob", () => {
  beforeEach(() => { vi.useFakeTimers(); getJob.mockReset(); });
  afterEach(() => vi.useRealTimers());

  it("polls every second and stops when the job ends", async () => {
    getJob.mockResolvedValueOnce(job({ done: 10 })).mockResolvedValueOnce(job({ done: 60 })).mockResolvedValue(job({ state: "done", done: 100 }));
    const seen: number[] = [];
    followJob(7, (j) => seen.push(j.done));
    await vi.advanceTimersByTimeAsync(5000);
    expect(seen).toEqual([10, 60, 100]);
    expect(getJob).toHaveBeenCalledTimes(3);
  });

  it("asks again after a lost poll and says nothing is wrong until a few are lost in a row", async () => {
    getJob.mockRejectedValueOnce(new Error("net")).mockRejectedValueOnce(new Error("net"))
      .mockRejectedValueOnce(new Error("net")).mockResolvedValue(job({ state: "done" }));
    const lost: boolean[] = [];
    const seen: string[] = [];
    followJob(7, (j) => seen.push(j.state), (l) => lost.push(l));
    await vi.advanceTimersByTimeAsync(5000);
    expect(lost).toEqual([true, false]);
    expect(seen).toEqual(["done"]);
  });

  it("stops for a job that does not exist", async () => {
    getJob.mockRejectedValue(new ApiError(404, "not found"));
    followJob(7, () => {});
    await vi.advanceTimersByTimeAsync(5000);
    expect(getJob).toHaveBeenCalledTimes(1);
  });
});

describe("useJob", () => {
  beforeEach(() => { getJob.mockReset(); jobsFor.mockReset(); });

  it("re-attaches to a job that runs when the page opens", async () => {
    jobsFor.mockResolvedValue([job({ done: 30 })]);
    getJob.mockResolvedValue(job({ done: 31 }));
    const { result } = renderHook(() => useJob("change:135"));
    await waitFor(() => expect(result.current.job?.done).toBe(31));
    expect(jobsFor).toHaveBeenCalledWith("change:135");
  });

  it("shows nothing when the only job already ended", async () => {
    jobsFor.mockResolvedValue([job({ state: "done" })]);
    const { result } = renderHook(() => useJob("change:135"));
    await waitFor(() => expect(jobsFor).toHaveBeenCalled());
    expect(result.current.job).toBeNull();
  });

  it("follows a started job and ends with the message of a failed one", async () => {
    jobsFor.mockResolvedValue([]);
    getJob.mockResolvedValue(job({ state: "failed", error: "backup failed" }));
    const { result } = renderHook(() => useJob("change:135"));
    await act(async () => { await result.current.start(async () => job({ state: "queued" })); });
    await waitFor(() => expect(result.current.error).toBe("backup failed"));
    expect(result.current.job?.state).toBe("failed");
  });

  it("shows a refusal to start as the error", async () => {
    jobsFor.mockResolvedValue([]);
    const { result } = renderHook(() => useJob("change:135"));
    await act(async () => { await result.current.start(async () => { throw new ApiError(409, "change #135 is applied, not pending"); }); });
    expect(result.current.error).toBe("change #135 is applied, not pending");
    expect(result.current.job).toBeNull();
  });
});
