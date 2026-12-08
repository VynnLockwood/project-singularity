import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { change } from "@/lib/fixtures";
import { ReviewList, SupportCard } from "./SideColumn";

describe("side column", () => {
  it("lists what waits for review and opens the tray", () => {
    const open = vi.fn();
    render(<ReviewList changes={[change({ id: 7, prompt: "add phone\nmore" })]} onOpen={open} />);
    fireEvent.click(screen.getByRole("button", { name: /#7 add phone/ }));
    expect(open).toHaveBeenCalled();
  });
  it("says so when nothing waits", () => {
    render(<ReviewList changes={[]} onOpen={() => {}} />);
    expect(screen.getByText("Nothing is waiting for you.")).toBeInTheDocument();
  });
  it("offers one action", () => {
    const go = vi.fn();
    render(<SupportCard title="Connect your AI" text="Over MCP." action="Create a link" onClick={go} />);
    fireEvent.click(screen.getByRole("button", { name: "Create a link" }));
    expect(go).toHaveBeenCalled();
  });
});
