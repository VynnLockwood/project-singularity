import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatTiles } from "./ChatTiles";

const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const stub = (tokensStatus = 200) => vi.stubGlobal("fetch", vi.fn(async (url: string) =>
  String(url).includes("/schema/schemas") ? reply({ schemas: [{ name: "master" }, { name: "contract" }] })
    : reply({ tokens: [{ id: 1 }] }, tokensStatus)));

describe("ChatTiles", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("counts databases, waiting changes and connections", async () => {
    stub();
    render(<ChatTiles role="admin" waiting={1} />);
    await waitFor(() => expect(screen.getByRole("group", { name: "2 databases" })).toBeInTheDocument());
    expect(screen.getByRole("group", { name: "1 change waiting" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("group", { name: "1 AI connection" })).toBeInTheDocument());
  });
  it("shows viewers no connections tile and asks for none", async () => {
    stub();
    render(<ChatTiles role="viewer" waiting={0} />);
    await waitFor(() => expect(screen.getByRole("group", { name: "2 databases" })).toBeInTheDocument());
    expect(screen.queryByRole("group", { name: /connection/ })).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("leaves out a tile whose request failed", async () => {
    stub(500);
    render(<ChatTiles role="admin" waiting={0} />);
    await waitFor(() => expect(screen.getByRole("group", { name: "2 databases" })).toBeInTheDocument());
    expect(screen.queryByRole("group", { name: /connection/ })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
