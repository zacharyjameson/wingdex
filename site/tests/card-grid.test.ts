import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase D, D2: the home page is a responsive card grid (leaders, then
// a second grid for the streaks list), not one long single-column list
// -- see styles/global.css's .card-grid. Home-page-as-three-sub-pages
// task (2026-12-23): the former single home page's trending section
// (with its not-available cards for PWHL's career-gated lists) moved to
// /trending/ and /clutch/trending/ -- see card-grid checks there and in
// not-available.test.ts. Team-home-page task (2026-12-30): the leader/
// streak card grids checked below live at /leaders/ and
// /clutch/leaders/ now (the bare route is the new Team page instead).

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function read(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

describe("Leaders page — card-grid layout, both leagues", () => {
  it("the NHL Leaders page lays out leaders and streak lists in card grids", () => {
    const html = read("leaders/index.html");
    if (!html) return;
    const grids = html.match(/class="card-grid"/g) ?? [];
    expect(grids.length).toBeGreaterThanOrEqual(2);
  });

  it("the Clutch Leaders page also uses card grids", () => {
    const html = read("clutch/leaders/index.html");
    if (!html) return;
    const grids = html.match(/class="card-grid"/g) ?? [];
    expect(grids.length).toBeGreaterThanOrEqual(2);
  });

  it("the Clutch Trending page uses a card grid, with its not-available cards mixed in", () => {
    const html = read("clutch/trending/index.html");
    if (!html) return;
    const grids = html.match(/class="card-grid"/g) ?? [];
    expect(grids.length).toBeGreaterThanOrEqual(1);
    expect(html).toContain('class="not-available card"');
  });
});
