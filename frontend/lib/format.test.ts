import { describe, expect, it } from "vitest";
import { fmtSize } from "./format";

describe("fmtSize", () => {
  it("uses the largest unit that fits", () => {
    expect([0, 1023, 1024, 52_700_260, 1_610_612_736].map(fmtSize)).toEqual(["0 B", "1023 B", "1.0 KB", "50.3 MB", "1.5 GB"]);
  });
});
