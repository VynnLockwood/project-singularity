import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { SchemaGraph } from "@/lib/api";

const col = (name: string, pk = false) => ({ name, type: "text", nullable: true, primaryKey: pk, comment: null, default: null });
const graph: SchemaGraph = {
  tables: [
    { name: "customer", comment: "who buys", rowEstimate: 12, columns: [col("id", true), col("name")] },
    { name: "orderHeader", comment: null, rowEstimate: 3, columns: [col("id", true), col("customerId")] },
  ],
  relations: [{ from: { table: "orderHeader", column: "customerId" }, to: { table: "customer", column: "id" } }],
};

async function setup(opts: { getGraph?: ReturnType<typeof vi.fn>; table?: string | null; onOpenTable?: (n: string) => void } = {}) {
  vi.resetModules();
  vi.doMock("@/lib/api", async (orig) => ({ ...(await orig<typeof import("@/lib/api")>()), getGraph: opts.getGraph ?? vi.fn().mockResolvedValue(graph) }));
  const { SchemaView } = await import("./SchemaView");
  const el = (k: number, table = opts.table) => <SchemaView schema="master" refreshKey={k} table={table} onOpenTable={opts.onOpenTable} />;
  const r = render(el(0));
  return { rerender: (k: number, table = opts.table) => r.rerender(el(k, table)) };
}

describe("SchemaView", () => {
  beforeEach(() => { vi.resetModules(); });

  const edges = () => screen.getAllByTestId("relation");

  describe("selection", () => {
    it("cards are buttons; clicking one selects it, highlights its relations and shows the panel", async () => {
      await setup();
      const c = await screen.findByRole("button", { name: "customer" });
      expect(c).toHaveAttribute("aria-pressed", "false");
      fireEvent.click(c);
      expect(screen.getByRole("button", { name: "customer" })).toHaveAttribute("aria-pressed", "true");
      expect(edges()[0]).toHaveAttribute("data-hot", "true");
      const panel = screen.getByLabelText("Table customer");
      expect(panel).toHaveTextContent("Referenced by: orderHeader.customerId");
      expect(panel).toHaveTextContent("id");
    });

    it("relations that do not touch the selected table are dimmed", async () => {
      const g3: SchemaGraph = { tables: [...graph.tables, { name: "note", comment: null, rowEstimate: 0, columns: [col("id", true), col("ownerId")] }, { name: "owner", comment: null, rowEstimate: 0, columns: [col("id", true)] }],
        relations: [...graph.relations, { from: { table: "note", column: "ownerId" }, to: { table: "owner", column: "id" } }] };
      await setup({ getGraph: vi.fn().mockResolvedValue(g3) });
      fireEvent.click(await screen.findByRole("button", { name: "customer" }));
      const [a, b] = edges();
      expect(a).toHaveAttribute("data-hot", "true");
      expect(b).toHaveAttribute("data-dim", "true");
      expect(b).not.toHaveAttribute("data-hot");
    });

    it("Enter and Space select, clicking again or Escape clears", async () => {
      await setup();
      const c = await screen.findByRole("button", { name: "customer" });
      fireEvent.keyDown(c, { key: "Enter" });
      expect(screen.getByRole("button", { name: "customer" })).toHaveAttribute("aria-pressed", "true");
      fireEvent.click(screen.getByRole("button", { name: "customer" }));
      expect(screen.queryByLabelText("Table customer")).toBeNull();
      fireEvent.keyDown(screen.getByRole("button", { name: "orderHeader" }), { key: " " });
      expect(screen.getByLabelText("Table orderHeader")).toBeInTheDocument();
      fireEvent.keyDown(screen.getByRole("button", { name: "orderHeader" }), { key: "Escape" });
      expect(screen.queryByLabelText(/^Table /)).toBeNull();
      expect(edges()[0]).not.toHaveAttribute("data-hot");
      expect(edges()[0]).not.toHaveAttribute("data-dim");
    });

    it("Open fields hands the table name over untouched", async () => {
      const onOpenTable = vi.fn();
      const odd: SchemaGraph = { tables: ["a b", 'x"y', "<b>"].map((n) => ({ name: n, comment: null, rowEstimate: 0, columns: [col("id", true)] })), relations: [] };
      await setup({ getGraph: vi.fn().mockResolvedValue(odd), onOpenTable });
      for (const n of ["a b", 'x"y', "<b>"]) {
        fireEvent.click(await screen.findByRole("button", { name: n }));
        fireEvent.click(screen.getByRole("button", { name: "Open fields" }));
        expect(onOpenTable).toHaveBeenLastCalledWith(n);
        fireEvent.click(screen.getByRole("button", { name: n }));
      }
      expect(document.querySelector("svg b")).toBeNull();
    });

    it("a selected table that vanishes after a reload clears the panel", async () => {
      const smaller: SchemaGraph = { tables: [graph.tables[1]], relations: [] };
      const { rerender } = await setup({ getGraph: vi.fn().mockResolvedValueOnce(graph).mockResolvedValue(smaller) });
      fireEvent.click(await screen.findByRole("button", { name: "customer" }));
      rerender(1);
      await waitFor(() => expect(screen.queryByRole("button", { name: "customer" })).toBeNull());
      expect(screen.queryByLabelText(/^Table /)).toBeNull();
    });

    it("the table prop seeds the selection and follows changes", async () => {
      const { rerender } = await setup({ table: "customer" });
      expect(await screen.findByLabelText("Table customer")).toBeInTheDocument();
      rerender(0, "orderHeader");
      expect(await screen.findByLabelText("Table orderHeader")).toBeInTheDocument();
      expect(screen.queryByLabelText("Table customer")).toBeNull();
    });

    it("foreign-key columns are marked", async () => {
      await setup();
      await screen.findByRole("button", { name: "customer" });
      expect(screen.getByText("customerId")).toHaveAttribute("data-fk", "true");
      expect(screen.getByText("name")).not.toHaveAttribute("data-fk");
    });

    it("Fit to width toggles a class on the scroll container and the svg has a viewBox", async () => {
      await setup();
      const fit = await screen.findByRole("button", { name: "Fit to width" });
      expect(fit).toHaveAttribute("aria-pressed", "false");
      fireEvent.click(fit);
      expect(screen.getByRole("button", { name: "Fit to width" })).toHaveAttribute("aria-pressed", "true");
      expect(document.querySelector(".schema-scroll")).toHaveClass("schema-fit");
      expect(document.querySelector("svg")).toHaveAttribute("viewBox");
    });
  });

});
