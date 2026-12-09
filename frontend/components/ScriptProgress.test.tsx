import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ScriptProgress, type Step } from "./ScriptProgress";

const steps = (active: Partial<Step>): Step[] => [
  { key: "upload", state: "done", detail: "50.3 MB" },
  { key: "check", state: "active", detail: "Checking rows", ...active },
  { key: "submit", state: "waiting", detail: "" },
  { key: "approval", state: "waiting", detail: "waits for an approver" },
];

describe("ScriptProgress", () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it("shows a real count as a percentage", () => {
    render(<ScriptProgress steps={steps({ done: 64, total: 100, count: "64 / 100 rows" })} />);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "64");
    expect(screen.getByText("64%")).toBeInTheDocument();
    expect(screen.getByText("64 / 100 rows")).toBeInTheDocument();
  });

  it("without a total shows no percentage, only a timer that ticks", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-09T10:00:05Z"));
    render(<ScriptProgress steps={steps({ done: 0, total: null, since: "2026-12-09T10:00:00Z" })} />);
    expect(screen.getByRole("progressbar")).not.toHaveAttribute("aria-valuenow");
    expect(screen.getByText("0:05")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(60_000); });
    expect(screen.getByText("1:05")).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it("has one bar, on the active step only, and lists the activity", () => {
    render(<ScriptProgress steps={steps({})} activity={[{ at: "2026-12-09T10:00:00Z", text: "Parsed 3 statements" }]} />);
    expect(screen.getAllByRole("progressbar")).toHaveLength(1);
    expect(screen.getByText("Parsed 3 statements")).toBeInTheDocument();
  });
});
