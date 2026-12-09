import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, uploadScriptChunked } from "./api";

type Plan = { status?: number; at?: number[]; drop?: boolean };

/** XMLHttpRequest that reports the given progress points of each part, then answers. */
function stubUpload(plans: Plan[], chunk = 10) {
  const sent: { url: string; headers: Record<string, string> }[] = [];
  class FakeXhr {
    status = 0; responseText = "{}"; withCredentials = false;
    upload: { onprogress: null | ((e: { loaded: number }) => void) } = { onprogress: null };
    onload: null | (() => void) = null; onerror: null | (() => void) = null; onabort: null | (() => void) = null;
    private url = ""; private headers: Record<string, string> = {};
    open(_m: string, url: string) { this.url = url; }
    setRequestHeader(k: string, v: string) { this.headers[k] = v; }
    abort() { this.onabort?.(); }
    send() {
      const plan = plans.shift() ?? {};
      sent.push({ url: this.url, headers: this.headers });
      queueMicrotask(() => {
        for (const loaded of plan.at ?? []) this.upload.onprogress?.({ loaded });
        if (plan.drop) return this.onerror?.();
        this.status = plan.status ?? 200;
        this.onload?.();
      });
    }
  }
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url.endsWith("/uploads") ? { upload_id: 5, chunk_bytes: chunk, chunks: 3 }
      : url.endsWith("/complete") ? { script_id: 1, sha256: "x", size: 25 } : { received: [] };
    return { ok: true, status: 200, json: async () => body };
  }));
  return sent;
}

const file = () => new File(["x".repeat(25)], "a.sql");

describe("uploadScriptChunked progress", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("moves inside a part", async () => {
    document.cookie = "csrftoken=t";
    const sent = stubUpload([{ at: [10] }, { at: [5, 10] }, { at: [5] }]);
    const seen: number[] = [];
    await uploadScriptChunked(file(), (done) => seen.push(done));
    expect(seen).toEqual([0, 10, 15, 20, 25]);
    expect(sent.map((s) => s.url)).toEqual(["/api/scripts/uploads/5/0", "/api/scripts/uploads/5/1", "/api/scripts/uploads/5/2"]);
    expect(sent[0].headers["X-CSRFToken"]).toBe("t");
  });

  it("never goes back or past the total when a part is sent again", async () => {
    stubUpload([{ at: [8], drop: true }, { at: [3, 10] }, {}, { status: 503 }, { at: [5] }]);
    const seen: number[] = [];
    await uploadScriptChunked(file(), (done) => seen.push(done));
    expect(seen).toEqual([...seen].sort((a, b) => a - b));
    expect(Math.max(...seen)).toBe(25);
  });

  it("stops at a refusal", async () => {
    stubUpload([{ status: 413 }]);
    await expect(uploadScriptChunked(file(), () => {})).rejects.toBeInstanceOf(ApiError);
  });

  it("stops when aborted", async () => {
    stubUpload([]);
    const c = new AbortController();
    c.abort();
    await expect(uploadScriptChunked(file(), () => {}, c.signal)).rejects.toMatchObject({ name: "AbortError" });
  });
});
