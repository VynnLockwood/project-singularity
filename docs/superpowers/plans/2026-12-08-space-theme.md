# Space Theme (Plan A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every screen of the live app the approved look: the ray-traced black hole sky, glass surfaces, the black/white/blue/green palette and condensed capital chrome.

**Architecture:** A re-skin through `app/tokens.css` and the four stylesheets. Token names stay, values change, so views and their tests do not move. The only markup change is the sign-in screen. No backend, API or routing change.

**Tech Stack:** Next.js 15, React 19, plain CSS, Vitest + Testing Library, `@fontsource`.

**Spec:** the approved design canvas, https://claude.ai/artifact/GFPVkmf9JxQfBqn2FFHpPt (values are copied below).

**Baseline (commit ed9763b):** 61 test files, 709 tests pass; typecheck and build pass.

## Global Constraints

- Work on branch `feat/space-theme`; open a PR to `main`. Never push to `main`.
- Every hex colour lives in `frontend/app/tokens.css` only. Keep all existing token names.
- No new runtime dependency except `@fontsource/barlow` and `@fontsource/barlow-condensed`.
- Fonts: text `"Barlow", "IBM Plex Sans Thai"`; chrome `"Barlow Condensed", "IBM Plex Sans Thai"`; code stays IBM Plex Mono.
- Capitals (`text-transform: uppercase; letter-spacing: .1em`) apply to fixed English chrome only: brand, nav items, buttons, tabs, badges, panel titles. Never to breadcrumbs, `h2`/`h3`, table cells, inputs, chat text or anything holding user data.
- Commands run in `frontend/`: `npm test`, `npm run typecheck`, `npm run build`.
- Every commit message ends with:
  `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_01QeZw7zH3naiiDJDeNq4VQq`

## Review Focus

1. A bright part of the disk behind text: dim text must stay at 4.5:1 or better (Task 3 test).
2. Dialogs and menus opened inside a view must still cover the viewport: no `backdrop-filter`, `transform` or `filter` on `.content` or its children (Task 3 test).
3. Table and column names such as `contract_subdistrict`, and Thai text, must not be capitalised or letter-spaced (Task 4 test).
4. Phone width 390px: the bottom bar and More sheet stay opaque and usable (Task 6 screenshots).
5. Long wide tables and the sticky grid footer must stay readable while scrolling over the sky (Task 6 screenshots).

---

### Task 1: Sky picture and its renderer

**Files:**
- Create: `frontend/app/singularity-sky.webp` (from `/home/claude/design/img/singularity-sky.webp`, 2400x1500, 113 KB)
- Create: `scripts/render_sky.py` (from `/home/claude/design/render.py`)

**Interfaces:** Produces `./singularity-sky.webp` for Tasks 3 and 5.

- [ ] **Step 1:** Copy both files. Add a docstring to the script: usage `python3 -I scripts/render_sky.py 2400 1500 frontend/app/singularity-sky.webp 1.5`, needs numpy and Pillow, nebula and star colours ported from `VynnLockwood/cosmic-webs`.
- [ ] **Step 2:** Run `python3 -I scripts/render_sky.py 480 300 /tmp/sky.webp 1`. Expected: exits 0 and writes the file.
- [ ] **Step 3:** Commit `feat(ui): add the singularity sky and its renderer`.

### Task 2: Palette, shape and fonts

**Files:**
- Modify: `frontend/app/tokens.css`, `frontend/app/base.css`, `frontend/app/layout.tsx`, `frontend/package.json`
- Test: `frontend/lib/theme.test.ts` (new), `frontend/lib/contrast.test.ts` (unchanged, must pass)

**Interfaces:** Produces the tokens below, including new `--glass`, `--glass-rail`, `--line-glass`, `--scrim-top`, `--scrim-bottom`.

- [ ] **Step 1: Write the failing test**

```ts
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
```

- [ ] **Step 2:** `npx vitest run lib/theme.test.ts`. Expected: FAIL.
- [ ] **Step 3:** Set the values.

| Token | Value | Token | Value |
|---|---|---|---|
| `--void` | `#05070a` | `--text` | `#f2f5f8` |
| `--surface-1` | `#0a0d14` | `--text-bright` | `#ffffff` |
| `--surface-2` | `#11161f` | `--text-dim` | `#9ba5b3` |
| `--surface-3` | `#1b212a` | `--text-faint` | `#8691a1` |
| `--line` | `#1f2632` | `--line-strong` | `#3a4657` |
| `--disk` | `#f2f5f8` | `--on-disk` | `#05070a` |
| `--disk-hot` | `#8fd3ff` | `--disk-tint` | `#1b212a` |
| `--blueshift` | `#7cf2b0` | `--blueshift-tint` | `#10301f` |
| `--redshift` | `#ffb1a3` | `--redshift-tint` | `#35170f` |

Also: `--glass: color-mix(in srgb, var(--surface-1) 76%, transparent)`, `--glass-rail: color-mix(in srgb, var(--void) 60%, transparent)`, `--line-glass: color-mix(in srgb, var(--disk-hot) 18%, transparent)`, `--scrim-top: 35%`, `--scrim-bottom: 45%`, `--radius-control: 2px`, `--radius-panel: 4px`. Update the file's header comment. In `base.css`, links use `var(--disk-hot)`. Install the two font packages (Barlow 400, 500, 600; Condensed 500, 600, 700), uninstall `@fontsource/chakra-petch`.

- [ ] **Step 4:** `npm test && npm run typecheck`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(ui): space palette and Barlow type`.

### Task 3: Sky background and glass surfaces

**Files:**
- Modify: `frontend/app/shell.css`, `ui.css`, `legacy.css`
- Delete: `frontend/app/blackhole.webp`
- Test: `frontend/lib/theme.test.ts`

**Interfaces:** Consumes Task 1 picture and Task 2 tokens.

- [ ] **Step 1: Write the failing tests** (add `contrastRatio` to the import)

```ts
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
```

- [ ] **Step 2:** Run it. Expected: "shows the new sky" FAILS.
- [ ] **Step 3:** Implement.
  - `.cosmos`: a vertical gradient of `--void` from `--scrim-top` to `--scrim-bottom` over the picture at `70% 0 / cover`; under 720px, position `74% 50%`. Remove the `opacity: 0.35` rule.
  - `.content > *`: background `var(--glass)`, border `1px solid var(--line-glass)`, radius `--radius-panel`, padding `var(--space-4)`. This covers views whose text sits outside any panel. No blur here.
  - `.ui-panel`, `.change`, `.stat-tile`, `.grid-scroll`, `.schema-scroll`: background `var(--glass)`, border colour `var(--line-glass)`.
  - `.shell-rail`: `var(--glass-rail)` with `backdrop-filter: blur(14px)`. The phone rule keeps its opaque `--surface-1`.
  - `.chat` height must allow for the added padding and border so the page does not scroll at 1440x900.
- [ ] **Step 4:** `npm test && npm run build`. Expected: pass.
- [ ] **Step 5:** Commit `feat(ui): black hole sky behind glass surfaces`.

### Task 4: Rail, top bar, buttons, tabs, badges

**Files:**
- Modify: `frontend/app/shell.css`, `ui.css`, `legacy.css`, `tokens.css`
- Test: `frontend/lib/theme.test.ts`

**Interfaces:** `--font-title` becomes the condensed stack, `--font-text` becomes Barlow.

- [ ] **Step 1: Write the failing test**

```ts
it("capitalises chrome only, never user data", () => {
  const rules = ["base.css", "shell.css", "ui.css", "legacy.css"].flatMap((f) => css(f).split("}"));
  const caps = rules.filter((r) => r.includes("uppercase")).map((r) => r.split("{")[0]).join(",");
  expect(caps).toContain(".ui-button");
  expect(caps).toContain(".shell-nav-item");
  expect(caps).not.toMatch(/crumbs|\bh[1-3]\b|\btd\b|\.grid\b|input|textarea|\.bubble|\.md\b/);
});
```

- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement.
  - Capitals on `.shell-brand-name, .shell-nav-item, .ui-button, .button, .tab, .ui-badge, .badge, .ui-panel-title, .shell-review`.
  - Current nav item: `var(--surface-3)` background, no inset bar; its icon is replaced by an 8px `var(--blueshift)` dot with a 10px glow.
  - Review button and nav count: `var(--disk)` background, `var(--on-disk)` text.
  - Secondary buttons: transparent with a `var(--text-faint)` border. `.db-tabs .tab`: pill tabs, the active one `--disk` on `--on-disk`.
  - The brand mark is a 2px `--text` ring.
- [ ] **Step 4:** `npm test && npm run typecheck`. Expected: pass.
- [ ] **Step 5:** Commit `feat(ui): space chrome for rail, buttons and tabs`.

### Task 5: Sign-in screen

**Files:**
- Modify: `frontend/components/Home.tsx`, `frontend/app/shell.css`
- Test: `frontend/components/Home.test.tsx`

**Interfaces:** `Home` props are unchanged.

- [ ] **Step 1: Write the failing test**

```tsx
it("shows the black hole beside the sign-in card", () => {
  render(<Home locale="en" loginUrl="/login" />);
  expect(screen.getByRole("img", { name: "A black hole with a glowing accretion disk" })).toHaveClass("signin-sky");
});
```

- [ ] **Step 2:** `npx vitest run components/Home.test.tsx`. Expected: FAIL.
- [ ] **Step 3:** Add `<div className="signin-sky" role="img" aria-label="…">` before `.signin-card`. `.signin` becomes two columns: picture left at full brightness (`80% 50% / cover`), card right on `var(--void)`. Under 900px the picture sits on top, at least 420px tall. The loading state keeps the same layout.
- [ ] **Step 4:** `npm test`. Expected: pass.
- [ ] **Step 5:** Commit `feat(ui): sign-in beside the singularity`.

### Task 6: Look at it, then open the PR

- [ ] **Step 1:** `npm run build && npm start`; with Playwright, answer `/api/**` with fixtures from `lib/fixtures.ts` and screenshot sign-in, chat, database, data, activity, settings and users at 1440x900, plus chat and the More sheet at 390x844.
- [ ] **Step 2:** Check each against the canvas and Review Focus 4 and 5. Fix what is wrong, re-run `npm test`, commit.
- [ ] **Step 3:** Push `feat/space-theme`, open the PR with the screenshots listed, ending with:
  `🤖 Generated with [Claude Code](https://claude.com/claude-code)` and `https://claude.ai/code/session_01QeZw7zH3naiiDJDeNq4VQq`

---

## Not in this plan

These change page structure, not only style. Each gets its own plan after this one is merged.

- **Plan B:** the right-hand column (waiting for review, connect your AI).
- **Plan C:** per-page layouts: header tiles, Database overview gauges, Activity history timeline, ERD and phone details.

Rows, people and counts in the canvas are made up; Plans B and C show only what the API returns.
