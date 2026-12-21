import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ScriptsTab } from "./ScriptsTab";

/** /api/schema/graph answers with bare table names in schema `master`. */
const graph = {
  tables: [
    { name: "district", comment: null, rowEstimate: 928, columns: [
      { name: "code", type: "character varying", nullable: false, primaryKey: true },
      { name: "name", type: "text", nullable: false, primaryKey: false }] },
    { name: "subdistrict", comment: null, rowEstimate: 0, columns: [
      { name: "code", type: "character varying", nullable: false, primaryKey: true },
      { name: "name", type: "text", nullable: false, primaryKey: false },
      { name: "postcode", type: "character varying", nullable: true, primaryKey: false },
      { name: "district_id", type: "integer", nullable: false, primaryKey: false }] },
  ],
  relations: [],
};

describe("ScriptsTab destination picker", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const path = String(url);
      const body = path.includes("/schema/graph") ? graph : path.endsWith("/scripts") ? { scripts: [] } : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  function fill(label: string, value: string) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }

  it("loads into the existing table when the source name matches one", async () => {
    render(<ScriptsTab canEdit />);
    await waitFor(() => expect(screen.getByLabelText("Table 1: load into an existing table")).toBeEnabled());   // tables loaded
    fireEvent.change(screen.getByLabelText("Table 1 source table"), { target: { value: "subdistrict" } });
    const select = await screen.findByLabelText("Table 1 existing table");
    expect((select as HTMLSelectElement).value).toBe("subdistrict");
    expect((screen.getByLabelText("Table 1: load into an existing table") as HTMLInputElement).checked).toBe(true);
  });

  it("writes an external ref when resolving against an existing table", async () => {
    render(<ScriptsTab canEdit />);

    fill("Table 1 source table", "subdistrict_src");
    fireEvent.click(screen.getByLabelText("Table 1: load into an existing table"));
    await waitFor(() => expect(screen.getByLabelText("Table 1 existing table")).toBeInTheDocument());
    fill("Table 1 existing table", "subdistrict");

    fill("Table 1 field 1 source column", "code");
    fill("Table 1 field 1 destination field", "code");
    fireEvent.click(screen.getByRole("button", { name: "Add field to table 1" }));
    fill("Table 1 field 2 source column", "name");
    fill("Table 1 field 2 destination field", "name");
    fireEvent.click(screen.getByRole("button", { name: "Add field to table 1" }));
    fill("Table 1 field 3 source column", "postcode");
    fill("Table 1 field 3 destination field", "postcode");

    fireEvent.click(screen.getByRole("button", { name: "Add ref to table 1" }));
    fill("Table 1 ref 1 foreign key column", "district_id");
    fill("Table 1 ref 1 source column", "district_code");
    fill("Table 1 ref 1 parent table", "district");
    fill("Table 1 ref 1 parent key", "code");

    const json = await screen.findByTestId("mapping-json");
    expect(JSON.parse(json.textContent!)).toEqual({
      tables: {
        subdistrict_src: {
          target: "subdistrict",
          columns: { code: "code", name: "name", postcode: "postcode" },
          refs: [{ column: "district_id", parent: "master.district", parent_key: "code",
                   source_column: "district_code", external: true }],
        },
      },
    });
  });

  it("emits a new-table destination without refs (columns are target -> source)", async () => {
    render(<ScriptsTab canEdit />);

    fill("Table 1 source table", "province_src");
    fill("Table 1 new table name", "province");
    fill("Table 1 field 1 source column", "province_id");
    fill("Table 1 field 1 destination field", "code");
    fireEvent.click(screen.getByRole("button", { name: "Add field to table 1" }));
    fill("Table 1 field 2 source column", "province_name");
    fill("Table 1 field 2 destination field", "name");

    const json = await screen.findByTestId("mapping-json");
    const parsed = JSON.parse(json.textContent!);
    expect(parsed).toEqual({
      tables: { province_src: { target: "province", columns: { code: "province_id", name: "province_name" } } },
    });
    expect(parsed.tables.province_src.refs).toBeUndefined();
  });

  it("says what is wrong instead of sending a bad mapping", async () => {
    render(<ScriptsTab canEdit />);

    fill("Table 1 source table", "district_src");
    fill("Table 1 new table name", "Master.District");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/snake_case/i);
    expect(screen.queryByTestId("mapping-json")).not.toBeInTheDocument();
  });

  it("keeps the raw mapping JSON behind the advanced toggle", async () => {
    render(<ScriptsTab canEdit />);

    fill("Table 1 source table", "province_src");
    fill("Table 1 new table name", "province");
    fill("Table 1 field 1 source column", "province_id");
    fill("Table 1 field 1 destination field", "code");

    fireEvent.click(screen.getByText(/Advanced/));
    const raw = await screen.findByLabelText("Mapping JSON (advanced)");
    expect((raw as HTMLTextAreaElement).value).toContain('"target": "province"');
  });
});

// ------------------------------------------------------------------ one-click flow (api mocked)

type Api = Record<string, ReturnType<typeof vi.fn>>;

class MockApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

const doneReport = (extra: Record<string, unknown> = {}) => ({
  state: "done", ok: true, script_id: 5, statements: 10, mapping_used: "suggested", errors: [], ignored: [],
  skipped: [], tables: [{ name: "a", source: "a", rows: 10, orphans: 0, sample_orphans: [] },
                        { name: "b", source: "b", rows: 5, orphans: 0, sample_orphans: [] }],
  ops_summary: { total: 4, by_op: {}, tables: ["a", "b"] }, dry_run: { ok: true, skipped: false, error: null, rows_loaded: {} },
  ...extra,
});

async function setup(over: Partial<Api> = {}, listed: unknown[] = []) {
  vi.resetModules();
  const api: Api = {
    getGraph: vi.fn(async () => ({ tables: [], relations: [] })),
    getSchemas: vi.fn(async () => [{ name: "master", tables: 3, comment: null }, { name: "master_thach", tables: 113, comment: null }]),
    listScripts: vi.fn(async () => listed),
    getScriptLimits: vi.fn(async () => ({ max_bytes: 1000, chunk_bytes: 100 })),
    uploadScriptChunked: vi.fn(async (_f: File, progress: (a: number, b: number) => void) => {
      progress(50, 100);
      return { script_id: 5, sha256: "x", size: 100 };
    }),
    validateScriptAsync: vi.fn(async () => ({ state: "running" })),
    getScript: vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "validated", change_id: null, report: doneReport() })),
    submitScript: vi.fn(async () => ({ change_id: 9 })),
    submitScriptAsync: vi.fn(async () => ({ state: "running" })),
    pasteScript: vi.fn(), uploadScript: vi.fn(), validateScript: vi.fn(),
    ...over,
  };
  vi.doMock("@/lib/api", () => ({ ...api, ApiError: MockApiError }));
  const { ScriptsTab: Tab } = await import("./ScriptsTab");
  const utils = render(<Tab canEdit />);
  await waitFor(() => expect(api.getScriptLimits).toHaveBeenCalled());
  return { api, ...utils };
}

const pick = (size = 100) => {
  const input = screen.getByLabelText(/Choose (a \.sql|another) file/) as HTMLInputElement;
  const file = new File(["x".repeat(size)], "d.sql", { type: "text/plain" });
  fireEvent.change(input, { target: { files: [file] } });
};

const tick = (ms = 2100) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

describe("ScriptsTab one-click flow", () => {
  beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); });
  afterEach(() => { vi.useRealTimers(); vi.doUnmock("@/lib/api"); });

  it("shows the size limit before a file is chosen", async () => {
    await setup();
    expect(await screen.findByText(/Largest file: 1000 B/)).toBeInTheDocument();
  });

  it("choosing a file uploads then validates then shows Ready without another click", async () => {
    const { api } = await setup();
    pick();
    await tick();
    expect(await screen.findByText("Ready: 2 tables, 15 rows")).toBeInTheDocument();
    expect(api.uploadScriptChunked).toHaveBeenCalledTimes(1);
    expect(api.validateScriptAsync).toHaveBeenCalledWith(5, undefined, undefined);
    expect(screen.getByRole("button", { name: /submit for approval/i })).toBeEnabled();
  });

  it("shows the script id", async () => {
    await setup();
    pick();
    await tick();
    expect(await screen.findByText("#5")).toBeInTheDocument();
  });

  it("says which database was checked and why, and loads that database's tables", async () => {
    const getScript = vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "validated", change_id: null,
      report: doneReport({ schema: "master_thach", schema_source: "detected", detected_schema: "master_thach" }) }));
    const { api } = await setup({ getScript });
    pick();
    await tick();
    expect(await screen.findByText(/Checked against/)).toHaveTextContent("Checked against master_thach (named in the file)");
    await waitFor(() => expect(api.getGraph).toHaveBeenCalledWith("master_thach"));
    expect((screen.getByLabelText("Database") as HTMLSelectElement).value).toBe("");   // still "detect from the file"
  });

  it("choosing a database re-checks the script against it", async () => {
    const { api } = await setup();
    pick();
    await tick();
    await screen.findByText("Ready: 2 tables, 15 rows");
    fireEvent.change(screen.getByLabelText("Database"), { target: { value: "master" } });
    await tick();
    expect(api.validateScriptAsync).toHaveBeenLastCalledWith(5, undefined, "master");
    expect(api.validateScriptAsync).toHaveBeenCalledTimes(2);
  });

  it("offers the database the file names when another one was chosen", async () => {
    const getScript = vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null,
      report: doneReport({ ok: false, errors: [], schema: "master", schema_source: "chosen", detected_schema: "master_thach" }) }));
    const { api } = await setup({ getScript });
    pick();
    await tick();
    fireEvent.click(await screen.findByRole("button", { name: "Use master_thach instead" }));
    await tick();
    expect(api.validateScriptAsync).toHaveBeenLastCalledWith(5, undefined, "master_thach");
  });

  it("validate runs once per upload", async () => {
    const { api } = await setup();
    pick();
    await tick(); await tick(); await tick();
    expect(api.validateScriptAsync).toHaveBeenCalledTimes(1);
  });

  it("shows the phase while the check runs", async () => {
    const getScript = vi.fn()
      .mockResolvedValueOnce({ id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null, report: { state: "running", phase: "parsing" } })
      .mockResolvedValue({ id: 5, name: "d.sql", size: 100, status: "validated", change_id: null, report: doneReport() });
    await setup({ getScript });
    pick();
    await tick(1100);   // one poll
    expect(screen.getByText("Parsing")).toBeInTheDocument();
    await tick();
    expect(await screen.findByText("Ready: 2 tables, 15 rows")).toBeInTheDocument();
  });

  it("a failed upload keeps the previous script and Validate stays enabled", async () => {
    const { api } = await setup(
      { uploadScriptChunked: vi.fn(async () => { throw new MockApiError(413, "The server refused the file: too big"); }) },
      [{ id: 1, name: "old.sql", size: 10, status: "uploaded", change_id: null }]);
    await screen.findByText(/old\.sql/);
    pick();
    expect(await screen.findByText(/too big/)).toBeInTheDocument();
    expect(screen.getByText(/old\.sql/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Validate" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(api.validateScriptAsync).not.toHaveBeenCalled();
  });

  it("file over the limit is refused before any request", async () => {
    const { api } = await setup();
    pick(2000);
    expect(await screen.findByRole("alert")).toHaveTextContent(/larger than|over the limit|too large/i);
    expect(api.uploadScriptChunked).not.toHaveBeenCalled();
    expect(api.validateScriptAsync).not.toHaveBeenCalled();
  });

  it("skipped statements render under Not imported and a logic group is open", async () => {
    const skipped = [
      { line: 3, statement: "CREATE FUNCTION f()", reason: "logic reason", kind: "logic" },
      { line: 1, statement: "CREATE EXTENSION pg_trgm", reason: "ext reason", kind: "extension" },
    ];
    await setup({ getScript: vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "validated", change_id: null, report: doneReport({ skipped }) })) });
    pick();
    await tick();
    const outer = (await screen.findByText(/Not imported, and why/)).closest("details")!;
    expect(outer).toBeInTheDocument();
    const logic = screen.getByText(/Functions, triggers/).closest("details")!;
    const ext = screen.getByText(/^Extensions/).closest("details")!;
    expect(logic).toHaveAttribute("open");
    expect(ext).not.toHaveAttribute("open");
    expect(logic).toHaveTextContent(/warning/i);
    expect(logic).toHaveTextContent("CREATE FUNCTION f()");
  });

  it("changing a customize field re-runs validation once", async () => {
    const { api } = await setup();
    pick();
    await tick();
    await screen.findByText("Ready: 2 tables, 15 rows");
    fireEvent.change(screen.getByLabelText("Mapping JSON (advanced)"),
      { target: { value: '{"tables":{"a":{"target":"a","columns":{"x":"x"}}}}' } });
    await tick(1200); await tick(); await tick();
    expect(api.validateScriptAsync).toHaveBeenCalledTimes(2);
    expect(api.validateScriptAsync).toHaveBeenLastCalledWith(5, { tables: { a: { target: "a", columns: { x: "x" } } } }, undefined);
  });

  it("a failed job shows the message and a Try again", async () => {
    const failed = { id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null,
                     report: { state: "failed", message: "The check stopped unexpectedly. Try again." } };
    const { api } = await setup({ getScript: vi.fn(async () => failed) });
    pick();
    await tick();
    expect(await screen.findByText(/stopped unexpectedly/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await tick();
    expect(api.validateScriptAsync).toHaveBeenCalledTimes(2);
  });

  it("re-attaches to a check that is already running after a reload", async () => {          // review finding 4
    const running = { id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null, report: { state: "running", phase: "parsing" } };
    const { api } = await setup({}, [running]);
    await tick();
    expect(await screen.findByText("Ready: 2 tables, 15 rows")).toBeInTheDocument();
    expect(api.getScript).toHaveBeenCalled();
    expect(api.validateScriptAsync).not.toHaveBeenCalled();
  });

  it("shows the finished result of the latest script on load without a new check", async () => {
    const done = { id: 5, name: "d.sql", size: 100, status: "validated", change_id: null, report: doneReport() };
    const { api } = await setup({}, [done]);
    expect(await screen.findByText("Ready: 2 tables, 15 rows")).toBeInTheDocument();
    expect(api.validateScriptAsync).not.toHaveBeenCalled();
  });

  it("survives one failed poll", async () => {
    const getScript = vi.fn()
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValue({ id: 5, name: "d.sql", size: 100, status: "validated", change_id: null, report: doneReport() });
    await setup({ getScript });
    pick();
    await tick(); await tick();
    expect(await screen.findByText("Ready: 2 tables, 15 rows")).toBeInTheDocument();
  });

  const row = (extra: Record<string, unknown> = {}, status = "validated", change_id: number | null = null) =>
    ({ id: 5, name: "d.sql", size: 52_700_260, status, change_id, report: doneReport(extra) });
  const submitClick = async () => fireEvent.click(await screen.findByRole("button", { name: /submit for approval/i }));

  it("shows the size in a readable unit", async () => {
    await setup({}, [row()]);
    expect((await screen.findAllByText(/50\.3 MB/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/bytes/)).not.toBeInTheDocument();
  });

  it("follows the submit job with its counts until the script is submitted", async () => {
    const getScript = vi.fn()
      .mockResolvedValueOnce(row({ submit: { state: "running", phase: "checking", done: 112000, total: null, item: "person" } }))
      .mockResolvedValue(row({ submit: { state: "done" } }, "submitted", 134));
    const { api } = await setup({ getScript }, [row()]);
    await submitClick();
    await tick(1100);
    expect(screen.getByText("112,000 rows · person")).toBeInTheDocument();
    await tick(1100);
    expect(await screen.findByRole("link", { name: "View change #134" })).toHaveAttribute("href", "/activity");
    expect(api.submitScriptAsync).toHaveBeenCalledWith(5);
    expect(screen.queryByRole("button", { name: /submit for approval/i })).not.toBeInTheDocument();
  });

  it("a 504 on submit that had gone through is not shown as an error", async () => {
    const submitScriptAsync = vi.fn(async () => { throw new MockApiError(504, "request failed (504)"); });
    await setup({ submitScriptAsync, getScript: vi.fn(async () => row({}, "submitted", 134)) }, [row()]);
    await submitClick();
    expect(await screen.findByRole("link", { name: "View change #134" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a real refusal is shown", async () => {
    const submitScriptAsync = vi.fn(async () => { throw new MockApiError(409, "Two other jobs are running."); });
    await setup({ submitScriptAsync, getScript: vi.fn(async () => row()) }, [row()]);
    await submitClick();
    expect(await screen.findByRole("alert")).toHaveTextContent("Two other jobs are running.");
  });

  it("re-attaches to a submit that is running after a reload", async () => {
    const getScript = vi.fn(async () => row({}, "submitted", 134));
    const { api } = await setup({ getScript }, [row({ submit: { state: "running", phase: "parsing" } })]);
    await tick(1100);
    expect(await screen.findByRole("link", { name: "View change #134" })).toBeInTheDocument();
    expect(api.submitScriptAsync).not.toHaveBeenCalled();
  });

  it("a failed submit shows why and can be tried again", async () => {
    const getScript = vi.fn(async () => row({ submit: { state: "failed", message: "The submit stopped unexpectedly. Try again." } }));
    const { api } = await setup({ getScript }, [row()]);
    await submitClick();
    await tick(1100);
    expect(await screen.findByRole("alert")).toHaveTextContent("stopped unexpectedly");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await tick(1100);
    expect(api.submitScriptAsync).toHaveBeenCalledTimes(2);
    expect(api.validateScriptAsync).not.toHaveBeenCalled();
  });

  it("does not show the old script's change while another file is going up", async () => {
    const uploadScriptChunked = vi.fn(() => new Promise<never>(() => {}));
    await setup({ uploadScriptChunked }, [row({}, "submitted", 134)]);
    await screen.findByRole("link", { name: "View change #134" });
    pick();
    await tick(100);
    expect(screen.queryByRole("link", { name: /View change/ })).not.toBeInTheDocument();
    expect(screen.queryByText("change #134")).not.toBeInTheDocument();
    expect(screen.queryByText(/^Ready:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/50\.3 MB ·|d\.sql/)).not.toBeInTheDocument();
  });
  it("shows blocked rule groups when there are no parse errors", async () => {
    const report = doneReport({
      ok: false, errors: [], summary: "Blocked by 107 rule hit(s): auditColumns x107",
      gate: { errors: [], blocked: [{ rule: "auditColumns", severity: "block", message: "column a.created_by must be text, not varchar(100)", op_index: 0, suggestion: "text" }],
              warnings: [], groups: [{ rule: "auditColumns", severity: "block", count: 107, example: "column a.created_by must be text, not varchar(100)", suggestion: "text" }] },
    });
    const getScript = vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null, report }));
    await setup({ getScript });
    pick();
    await tick();
    expect(await screen.findByText(/Blocked by 107 rule hit/)).toBeInTheDocument();
    expect(screen.getByText(/auditColumns/, { selector: ".rule-group strong" })).toBeInTheDocument();
    expect(screen.getByText(/107 hits/)).toBeInTheDocument();
    expect(screen.getByText(/Suggested: text/)).toBeInTheDocument();
  });

  it("never renders an empty failure", async () => {
    const getScript = vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null,
      report: doneReport({ ok: false, errors: [], gate: { errors: [], blocked: [], warnings: [], groups: [] } }) }));
    await setup({ getScript });
    pick();
    await tick();
    expect(await screen.findByText(/The check failed without a reason/)).toBeInTheDocument();
  });
  it("lists what was adjusted to fit the rules", async () => {
    const getScript = vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "validated", change_id: null,
      report: doneReport({ adjusted: [{ rule: "auditColumns", count: 107, change: "created_by: varchar(100) -> text" }] }) }));
    await setup({ getScript });
    pick();
    await tick();
    expect(await screen.findByText(/Adjusted to fit the rules \(107\)/)).toBeInTheDocument();
    expect(screen.getByText(/created_by: varchar\(100\) -> text in 107 places/)).toBeInTheDocument();
  });
  it("shows the fix the check gives for an error", async () => {
    const getScript = vi.fn(async () => ({ id: 5, name: "d.sql", size: 100, status: "uploaded", change_id: null,
      report: doneReport({ ok: false, errors: [{ kind: "parse", line: 3, statement: "CREATE TABLE a (c money)",
        message: "column c: type money is not supported", fix: "Use one of these types: text, integer" }] }) }));
    await setup({ getScript });
    pick();
    await tick();
    expect(await screen.findByText("Use one of these types: text, integer")).toBeInTheDocument();
  });
});
