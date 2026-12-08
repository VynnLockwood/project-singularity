import { readFileSync } from "node:fs";
import path from "node:path";

it("does not capitalise a spreadsheet's sheet name", () => {
  const src = readFileSync(path.resolve(__dirname, "ImportView.tsx"), "utf8");
  expect(src).toContain('<span className="ident">{sheet}</span>');
});
