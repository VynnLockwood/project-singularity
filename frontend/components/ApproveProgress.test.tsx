import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BackgroundJob, Change, Me } from "@/lib/api";
import { JobsContext } from "@/lib/jobsContext";
import { ChangeCard } from "./ChangeCard";

const me: Me = { id: 1, email: "ann@example.com", name: "", role: "approver", active: true };
const change = (over: Partial<Change> = {}): Change => ({
  id: 135, status: "pending", kind: "schema", source: "script", requester: "bob@example.com", prompt: "", createdAt: "",
  decidedBy: null, error: "", decisionNote: "", tables: [], diff: ["+ table users"], check: {}, ...over,
});
const job = (over: Partial<BackgroundJob> = {}): BackgroundJob => ({
  id: 7, kind: "approve", target: "change:135", state: "running", error: "", phase: "loading", done: 40_000, total: 165_000,
  item: "users", stage_started: "2026-12-09T10:00:00Z", activity: [{ at: "2026-12-09T10:00:00Z", text: "Backed up master" }],
  result: null, created_at: "", finished_at: null, ...over,
});
const show = (run: { job: BackgroundJob; lost?: boolean } | undefined, onDecide = vi.fn(), c = change()) =>
  render(
    <JobsContext.Provider value={run ? { [c.id]: { lost: false, ...run } } : {}}>
      <ChangeCard change={c} me={me} onDecide={onDecide} />
    </JobsContext.Provider>,
  );

describe("approve progress in the change card", () => {
  afterEach(cleanup);

  it("shows the steps with the real row count and takes the buttons away while it runs", () => {
    show({ job: job() });
    expect(screen.getByRole("list", { name: "Progress" })).toBeInTheDocument();
    expect(screen.getByText("Backup")).toBeInTheDocument();
    expect(screen.getByText("Loading rows")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Loading rows" })).toHaveAttribute("aria-valuenow", "24");
    expect(screen.getByText("40,000 / 165,000 rows · users")).toBeInTheDocument();
    expect(screen.getByText("Backed up master")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Approve/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
  });

  it("marks the steps before the running one done", () => {
    show({ job: job({ phase: "parsing", done: 50, total: 100, item: null }) });
    const items = screen.getAllByRole("listitem").filter((li) => li.getAttribute("data-state"));
    expect(items.map((li) => li.getAttribute("data-state"))).toEqual(["done", "done", "active", "waiting"]);
  });

  it("counts the bytes read of the file in the largest unit", () => {
    show({ job: job({ phase: "reading", done: 25 * 1024 * 1024, total: 50 * 1024 * 1024, item: null }) });
    expect(screen.getByText("25.0 MB / 50.0 MB")).toBeInTheDocument();
  });

  it("says Starting while the job waits for its turn", () => {
    show({ job: job({ state: "queued", phase: "queued", done: 0, total: null, item: null }) });
    expect(screen.getByText("Starting")).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it("says Starting while the job process has not reported a step yet (empty phase)", () => {
    show({ job: job({ state: "running", phase: "", done: 0, total: null, item: null }) });
    expect(screen.getByText("Starting")).toBeInTheDocument();
    expect(screen.queryByText("Working")).not.toBeInTheDocument();
  });

  it("a lost poll is a quiet note, not an alert", () => {
    show({ job: job(), lost: true });
    expect(screen.getByText(/Reconnecting/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a failed job shows its message and Try again asks for the approve once more", () => {
    const onDecide = vi.fn();
    show({ job: job({ state: "failed", error: "The job stopped before it finished." }) }, onDecide);
    expect(screen.getByRole("alert")).toHaveTextContent("The job stopped before it finished.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(onDecide).toHaveBeenCalledWith(expect.objectContaining({ id: 135 }), "approve");
  });

  it("a change that is not a script has no file steps", () => {
    show({ job: job({ phase: "backup", done: 0, total: 1, item: null }) }, vi.fn(), change({ source: "mcp" }));
    expect(screen.queryByText("Parsing")).not.toBeInTheDocument();
    expect(screen.getByText("Backup")).toBeInTheDocument();
  });

  it("without a job the card is as before", () => {
    show(undefined);
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Progress" })).not.toBeInTheDocument();
  });
});
