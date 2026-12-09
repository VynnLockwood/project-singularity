import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const hit = (table: string, column: string | null, confidence: number) =>
  ({ kind: column ? "column" : "table", table, column, confidence, description: `${table} ${column ?? ""} doc` }) as const;

async function setup(result: unknown, canPropose = true, schema?: string) {
  vi.resetModules();
  const onAsk = vi.fn();
  let searchSchema!: ReturnType<typeof vi.fn>;
  vi.doMock("@/lib/api", async (orig) => {
    const real = await orig<typeof import("@/lib/api")>();
    searchSchema = result instanceof Error ? vi.fn().mockRejectedValue(new real.ApiError(503, result.message)) : vi.fn().mockResolvedValue(result);
    return { ...real, searchSchema };
  });
  const { SearchBox } = await import("./SearchBox");
  render(<SearchBox canPropose={canPropose} onAskAssistant={onAsk} schema={schema} />);
  fireEvent.change(screen.getByLabelText("Search the schema"), { target: { value: "เบอร์โทรลูกค้า" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  return Object.assign(onAsk, { searchSchema });
}

describe("SearchBox", () => {
  beforeEach(() => vi.resetModules());

  it("lists hits with confidence and no suggestion when the best one is confident", async () => {
    await setup({ results: [hit("customer", "phoneNumber", 0.91), hit("customer", null, 0.4)], confident: true, suggestion: null });
    await waitFor(() => expect(screen.getByText("customer.phoneNumber")).toBeInTheDocument());
    expect(screen.getByText(/91%/)).toBeInTheDocument();
    expect(screen.queryByText(/propose a new column/)).toBeNull();
  });

  it("searches the given database and shows the schema of hits that carry one", async () => {
    const call = await setup({ results: [{ ...hit("customer", "phone", 0.9), schema: "crm" }, hit("orders", null, 0.5)], confident: true, suggestion: null }, true, "crm");
    await waitFor(() => expect(screen.getByText("customer.phone")).toBeInTheDocument());
    expect(call.searchSchema).toHaveBeenCalledWith("เบอร์โทรลูกค้า", "crm");
    expect(screen.getByText(/· crm/)).toBeInTheDocument();
  });

  it("offers to ask the assistant, pre-filled with the search, when nothing fits", async () => {
    const onAsk = await setup({ results: [hit("product", null, 0.3)], confident: false, suggestion: "Nothing matches well." });
    await waitFor(() => screen.getByRole("button", { name: /propose a new column/ }));
    fireEvent.click(screen.getByRole("button", { name: /propose a new column/ }));
    expect(onAsk).toHaveBeenCalledWith(expect.stringContaining("เบอร์โทรลูกค้า"));
  });

  it("does not offer proposals to viewers", async () => {
    await setup({ results: [], confident: false, suggestion: "Nothing matches well." }, false);
    await waitFor(() => screen.getByText("Nothing matches well."));
    expect(screen.queryByRole("button", { name: /propose a new column/ })).toBeNull();
  });

  it("shows the server's error", async () => {
    await setup(new Error("search is not configured"));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("search is not configured"));
  });

  const job = (o: Record<string, unknown> = {}) => ({
    id: 60, kind: "reindex", target: "reindex", state: "running", error: "", phase: "embedding", done: 0, total: null, item: null,
    stage_started: null, activity: [], result: null, created_at: "", finished_at: null, ...o,
  });
  async function rebuild(over: Record<string, unknown> = {}) {
    vi.resetModules();
    const fns = {
      reindexAsync: vi.fn().mockResolvedValue(job({ state: "queued", phase: "queued" })),
      getJob: vi.fn().mockResolvedValue(job({ state: "done", phase: "saving", result: { embedded: 12, unchanged: 0, removed: 0 } })),
      jobsFor: vi.fn().mockResolvedValue([]),
      ...over,
    };
    vi.doMock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), ...fns }));
    const { SearchBox } = await import("./SearchBox");
    render(<SearchBox canPropose canReindex onAskAssistant={vi.fn()} />);
    return fns;
  }

  it("lets approvers rebuild the index and reports what happened", async () => {
    const { reindexAsync } = await rebuild();
    fireEvent.click(screen.getByRole("button", { name: "Rebuild search index" }));
    await waitFor(() => expect(screen.getByText("Index rebuilt: 12 documents embedded.")).toBeInTheDocument());
    expect(reindexAsync).toHaveBeenCalledWith(true);
  });

  it("shows the stage and the real count while it runs, and waits for it before another rebuild", async () => {
    await rebuild({ getJob: vi.fn().mockResolvedValue(job({ done: 96, total: 384 })) });
    fireEvent.click(screen.getByRole("button", { name: "Rebuild search index" }));
    expect(await screen.findByText("96 / 384 rows")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Embedding" })).toHaveAttribute("aria-valuenow", "25");
    expect(screen.getByRole("button", { name: "Rebuild search index" })).toBeDisabled();
  });

  it("picks up a rebuild that runs when the page opens", async () => {
    await rebuild({ jobsFor: vi.fn().mockResolvedValue([job()]), getJob: vi.fn().mockResolvedValue(job()) });
    expect(await screen.findByRole("list", { name: "Progress" })).toBeInTheDocument();
  });

  it("shows the message of a rebuild that failed", async () => {
    await rebuild({ getJob: vi.fn().mockResolvedValue(job({ state: "failed", error: "the embedding service is unreachable" })) });
    fireEvent.click(screen.getByRole("button", { name: "Rebuild search index" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("embedding service is unreachable");
  });

  it("hides the rebuild button from everyone else", async () => {
    await setup({ results: [], confident: true, suggestion: null });
    expect(screen.queryByRole("button", { name: "Rebuild search index" })).toBeNull();
  });
});
