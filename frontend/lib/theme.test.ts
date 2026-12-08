import { readFileSync } from "node:fs";
import path from "node:path";
import { contrastRatio, readTokens } from "./contrast";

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
it("keeps dim text readable over the brightest part of the sky", () => {
  const t = readTokens(css("tokens.css"));
  const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const scrim = Number(/--scrim-top:\s*(\d+)%/.exec(css("tokens.css"))![1]) / 100;
  const under = 255 * (1 - scrim); // white disk pixel behind the scrim
  const mixed = "#" + rgb(t["--surface-1"]).map((c) => Math.round(c * 0.76 + under * 0.24).toString(16).padStart(2, "0")).join("");
  expect(contrastRatio(t["--text-dim"], mixed)).toBeGreaterThanOrEqual(4.5);
});
it("shows the new sky", () => {
  expect(css("shell.css")).toContain('url("./singularity-sky.webp")');
  expect(css("shell.css")).not.toContain("blackhole");
});
it("never traps fixed dialogs inside the content area", () => {
  const rules = css("shell.css").split("}").filter((r) => /\.content\b/.test(r.split("{")[0]));
  for (const r of rules) expect(r).not.toMatch(/backdrop-filter|transform|filter:/);
});
const sheets = () => ["base.css", "shell.css", "ui.css", "legacy.css"].flatMap((f) => css(f).replace(/\/\*[\s\S]*?\*\//g, "").split("}"));
it("capitalises chrome only, never user data", () => {
  const caps = sheets().filter((r) => r.includes("uppercase")).map((r) => r.split("{")[0]).join(",");
  expect(caps).toContain(".ui-button");
  expect(caps).toContain(".shell-nav-item");
  expect(caps).not.toMatch(/crumbs|\bh[1-3]\b|\btd\b|\.grid\b|input|textarea|\.bubble|\.md\b/);
});
it("leaves names and emails inside chrome as written", () => {
  const plain = sheets().filter((r) => r.includes("text-transform: none")).map((r) => r.split("{")[0]).join(",");
  for (const s of [".ident", "code", ".shell-me", ".shell-role"]) expect(plain).toContain(s);
});
it("pill tabs are not overridden by an earlier sheet order", () => {
  const last = sheets().filter((r) => r.split("{")[0].includes(".db-tabs .tab,")).pop();
  expect(last).toContain("999px");
  expect(css("legacy.css")).toContain(".db-tabs .tab,");
});
const legacy = () => css("legacy.css").replace(/\/\*[\s\S]*?\*\//g, "");
it("swaps the current icon for a dot only where the label is visible beside it", () => {
  expect(legacy()).toMatch(/@media \(min-width: 1101px\) \{[^@]*\.shell-nav-item\[aria-current="page"\] > \.ui-icon \{[^}]*8px/);
});
it("leaves the phone bar its own current-item marker", () => {
  expect(legacy()).toMatch(/@media \(min-width: 721px\) \{\s*\.shell-nav-item\[aria-current="page"\] \{/);
});
it("keeps faint text readable over the bright part of the sky", () => {
  const t = readTokens(css("tokens.css"));
  const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const mixed = "#" + rgb(t["--surface-1"]).map((c) => Math.round(c * 0.76 + 255 * 0.65 * 0.24).toString(16).padStart(2, "0")).join("");
  expect(contrastRatio(t["--text-faint"], mixed)).toBeGreaterThanOrEqual(4.5);
});
it("grows the fields card with a wide table, so rows never run onto the bare sky", () => {
  expect(legacy()).toMatch(/\.fields-panel \{ width: fit-content; min-width: 100%; \}/);
});
it("blurs nothing that sits over the moving sky", () => {
  for (const r of css("shell.css").split("}").filter((r) => /\.shell-(rail|top)\b/.test(r.split("{")[0])))
    expect(r).not.toMatch(/blur\(/);
});
