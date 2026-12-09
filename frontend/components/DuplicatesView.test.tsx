import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { BackgroundJob, DuplicateDetail, DuplicateSummary, GridColumn, Me } from "@/lib/api";
import { change } from "@/lib/fixtures";

const me = (role: Me["role"]): Me => ({ id: 1, email: "ed@example.com", name: "", role, active: true });
const group = (o: Partial<DuplicateSummary> = {}): DuplicateSummary => ({
  id: 5, table: "customer", fields: ["name"], memberIds: [1, 2], score: 0.96, status: "open",
  detectedAt: "2026-11-05T00:00:00Z", mergeChange: null, ...o,
});
const detail: DuplicateDetail = {
  ...group(),
  members: [{ id: 1, name: "Acme Co., Ltd." }, { id: 2, name: "ACME Co Ltd" }],
  referencedBy: [{ table: "orderHeader", column: "customerId" }],
};

const job = (o: Partial<BackgroundJob> = {}): BackgroundJob => ({
  id: 50, kind: "dup_scan", target: "scan:master.customer", state: "running", error: "", phase: "reading", done: 0, total: null,
  item: null, stage_started: null, activity: [], result: null, created_at: "", finished_at: null, ...o,
});
const scanned = { table: "customer", scanned: 40, truncated: false, groups: 1, new: 1, removed: 0, fields: ["name"] };

async function setup(role: Me["role"] = "editor", groups = [group()], over: Record<string, unknown> = {}) {
  vi.resetModules();
  const fns = {
    getGraph: vi.fn().mockResolvedValue({ tables: [{ name: "customer" }, { name: "product" }], relations: [] }),
    listDuplicates: vi.fn().mockResolvedValue({ groups, tables: { customer: groups.length } }),
    getDuplicate: vi.fn().mockResolvedValue(detail),
    scanDuplicatesAsync: vi.fn().mockResolvedValue(job({ state: "queued", phase: "queued" })),
    getJob: vi.fn().mockResolvedValue(job({ state: "done", phase: "saving", result: scanned })),
    jobsFor: vi.fn().mockResolvedValue([]),
    dismissDuplicate: vi.fn().mockResolvedValue(group({ status: "dismissed" })),
    reopenDuplicate: vi.fn().mockResolvedValue(group()),
    mergeDuplicate: vi.fn().mockResolvedValue({ group: group({ status: "merge_pending" }), change: change({ id: 90, kind: "data", status: "pending" }) }),
  };
  Object.assign(fns, over);
  vi.doMock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), ...fns }));
  const { DuplicatesView } = await import("./DuplicatesView");
  const onProposed = vi.fn();
  render(<DuplicatesView me={me(role)} refreshKey={0} onProposed={onProposed} />);
  await screen.findByLabelText("Duplicate groups");
  return { ...fns, onProposed };
}

describe("DuplicatesView", () => {
  beforeEach(() => vi.resetModules());

  it("lists groups for the first table", async () => {
    const { listDuplicates } = await setup();
    await waitFor(() => expect(listDuplicates).toHaveBeenCalledWith("customer"));
    expect(await screen.findByText(/2 records · 96%/)).toBeInTheDocument();
  });

  it("scans and reports the result", async () => {
    const { scanDuplicatesAsync } = await setup();
    fireEvent.click(screen.getByText("Scan for duplicates"));
    await waitFor(() => expect(scanDuplicatesAsync).toHaveBeenCalledWith("customer"));
    expect(await screen.findByText(/Scanned 40 records/)).toBeInTheDocument();
  });

  it("shows the steps with the real count while the scan runs, and waits for it before another", async () => {
    await setup("editor", [group()], { getJob: vi.fn().mockResolvedValue(job({ phase: "reading", done: 4000, total: 10000, item: "customer" })) });
    fireEvent.click(screen.getByText("Scan for duplicates"));
    expect(await screen.findByText("4,000 / 10,000 rows · customer")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Reading records" })).toHaveAttribute("aria-valuenow", "40");
    expect(screen.getByRole("button", { name: "Scan for duplicates" })).toBeDisabled();
  });

  it("picks up a scan that runs when the page opens", async () => {
    await setup("editor", [group()], {
      jobsFor: vi.fn().mockResolvedValue([job({ phase: "comparing" })]),
      getJob: vi.fn().mockResolvedValue(job({ phase: "comparing" })),
    });
    expect(await screen.findByRole("list", { name: "Progress" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scan for duplicates" })).toBeDisabled();
  });

  it("shows the message of a scan that failed", async () => {
    await setup("editor", [group()], { getJob: vi.fn().mockResolvedValue(job({ state: "failed", error: "The job stopped before it finished." })) });
    fireEvent.click(screen.getByText("Scan for duplicates"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The job stopped before it finished.");
  });

  it("shows why a scan could not start", async () => {
    // built when called, from the same module copy the page uses (setup resets the modules)
    const refuse = async () => { const { ApiError } = await import("@/lib/api"); throw new ApiError(400, "this table has no primary key column"); };
    await setup("editor", [group()], { scanDuplicatesAsync: vi.fn(refuse) });
    fireEvent.click(screen.getByText("Scan for duplicates"));
    expect(await screen.findByRole("alert")).toHaveTextContent("no primary key column");
  });

  it("hides the columns the server lists as hidden", async () => {
    await setup();
    const stale = { ...detail, primaryKey: "id", hiddenColumns: ["created_at"],
      members: [{ id: 1, name: "A", created_at: "2026-01-01" }, { id: 2, name: "B", created_at: "2026-01-02" }] };
    const api = await import("@/lib/api");
    (api.getDuplicate as unknown as ReturnType<typeof vi.fn>).mockResolvedValue(stale);
    fireEvent.click(await screen.findByText(/2 records · 96%/));
    await screen.findByLabelText("keep record 2");
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["keep", "id", "name"]);
  });

  it("merges into the chosen survivor and hands the change up", async () => {
    const { mergeDuplicate, onProposed } = await setup();
    fireEvent.click(await screen.findByText(/2 records · 96%/));
    fireEvent.click(await screen.findByLabelText("keep record 2"));
    expect(screen.getByText(/orderHeader.customerId/)).toBeInTheDocument();
    fireEvent.click(screen.getByText("Merge into the selected record"));
    await waitFor(() => expect(mergeDuplicate).toHaveBeenCalledWith(5, 2));
    expect(onProposed).toHaveBeenCalledWith(expect.objectContaining({ id: 90 }));
  });

  it("dismisses an open group", async () => {
    const { dismissDuplicate } = await setup();
    fireEvent.click(await screen.findByText("Not duplicates"));
    await waitFor(() => expect(dismissDuplicate).toHaveBeenCalledWith(5));
  });

  it("hides dismissed groups until asked, and offers reopen", async () => {
    const { reopenDuplicate } = await setup("editor", [group({ status: "dismissed" })]);
    expect(screen.getByText(/No duplicate groups/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/show dismissed/));
    fireEvent.click(await screen.findByText("Reopen"));
    await waitFor(() => expect(reopenDuplicate).toHaveBeenCalledWith(5));
  });

  it("is read-only for viewers", async () => {
    await setup("viewer");
    expect(screen.queryByText("Scan for duplicates")).toBeNull();
    expect(screen.queryByText("Not duplicates")).toBeNull();
    fireEvent.click(await screen.findByText(/2 records · 96%/));
    await screen.findByLabelText("Duplicate group");
    expect(screen.queryByText("Merge into the selected record")).toBeNull();
  });
});
