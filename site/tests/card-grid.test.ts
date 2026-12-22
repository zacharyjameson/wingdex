import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase D, D2: the home page is a responsive card grid (leaders, then
// a second grid for the five form/streak lists), not one long
// single-column list -- see styles/global.css's .card-grid.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function read(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

describe("Home page — card-grid layout, both leagues", () => {
  it("the NHL home page lays out leaders and form/streak lists in card grids", () => {
    const html = read("index.html");
    if (!html) return;
    const grids = html.match(/class="card-grid"/g) ?? [];
    expect(grids.length).toBeGreaterThanOrEqual(2);
  });

  it("the Clutch home page also uses card grids, even with its not-available cards mixed in", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    const grids = html.match(/class="card-grid"/g) ?? [];
    expect(grids.length).toBeGreaterThanOrEqual(2);
    expect(html).toContain('class="not-available card"');
  });
});
