import { readFileSync } from "node:fs";
import path from "node:path";
import { readTokens } from "./contrast";

const css = (f: string) => readFileSync(path.resolve(__dirname, "../app", f), "utf8");

it("uses the approved palette", () => {
  const t = readTokens(css("tokens.css"));
  expect([t["--void"], t["--text"], t["--disk"], t["--disk-hot"], t["--blueshift"], t["--redshift"]])
    .toEqual(["#05070a", "#f2f5f8", "#f2f5f8", "#8fd3ff", "#7cf2b0", "#ffb1a3"]);
});
it("loads Barlow and drops Chakra Petch", () => {
  const layout = css("layout.tsx");
  expect(layout).toContain("@fontsource/barlow-condensed/600.css");
  expect(layout).not.toContain("chakra");
});
