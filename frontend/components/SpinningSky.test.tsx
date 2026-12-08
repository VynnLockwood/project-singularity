import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SpinningSky } from "./SpinningSky";

// a stand-in GL: every call works, draws are counted
let draws = 0;
const gl = new Proxy({}, { get: (_, k: string) => k === "drawArrays" ? () => { draws++; } : k === "getExtension" ? () => null : /^[A-Z_0-9]+$/.test(k) ? 1 : () => true });
let frames: FrameRequestCallback[] = [];
const step = (at: number) => { const f = frames; frames = []; f.forEach((cb) => cb(at)); };
let hidden = false;
const motion = (reduce: boolean) => vi.stubGlobal("matchMedia", () => ({ matches: reduce }));

describe("SpinningSky", () => {
  let getContext: any; // eslint-disable-line @typescript-eslint/no-explicit-any
  beforeEach(() => {
    draws = 0; frames = []; hidden = false;
    getContext = vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(gl as never);
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal("cancelAnimationFrame", () => { frames = []; });
    vi.stubGlobal("Image", class { onload?: () => void; set src(_: string) { queueMicrotask(() => this.onload?.()); } });
    vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  });
  afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  const mount = async () => {
    const { container } = render(<SpinningSky />);
    await waitFor(() => expect(frames.length).toBe(1));
    return container.firstElementChild as HTMLElement;
  };

  it("draws at most 30 times a second and marks itself live", async () => {
    motion(false);
    const el = await mount();
    for (let ms = 1000; ms < 2000; ms += 1000 / 120) step(ms);
    expect(draws).toBeGreaterThanOrEqual(25);
    expect(draws).toBeLessThanOrEqual(31);
    expect(el.dataset.live).toBe("true");
  });
  it("stops while the tab is hidden and carries on after", async () => {
    motion(false);
    await mount();
    hidden = true; document.dispatchEvent(new Event("visibilitychange"));
    expect(frames.length).toBe(0);
    hidden = false; document.dispatchEvent(new Event("visibilitychange"));
    expect(frames.length).toBe(1);
  });
  it("stays still for people who ask for less motion", () => {
    motion(true);
    render(<SpinningSky />);
    expect(getContext).not.toHaveBeenCalled();
  });
  it("leaves the still picture when there is no fast WebGL", () => {
    motion(false);
    getContext.mockReturnValue(null);
    const { container } = render(<SpinningSky />);
    expect(container.querySelector("canvas")).toBeNull();
    expect((container.firstElementChild as HTMLElement).dataset.live).toBeUndefined();
    expect(getContext).toHaveBeenCalledWith("webgl", expect.objectContaining({ failIfMajorPerformanceCaveat: true }));
  });
});
