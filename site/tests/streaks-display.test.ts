import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase A, point streaks -- rendered-HTML checks against the actual
// `npm test` build (same build-ordering convention as layout.test.ts /
// sample-data-banner.test.ts: `npm test` always builds first, but a
// bare `vitest run` during local dev may not have a dist/ yet, so these
// skip rather than fail in that case). Written to be correct whichever
// data dir was actually active (the committed sample-data, a real
// pipeline run, or a fixture) -- same rule team-summary.test.ts's
// matching real-dataset test follows -- rather than asserting specific
// numbers that only hold for one dataset.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));

function readDist(relPath: string): string | null {
  const file = path.join(SITE_ROOT, "dist", relPath);
  if (!fs.existsSync(file)) return null;
  return fs.readFileSync(file, "utf-8");
}

function listPlayerIds(): string[] {
  const playersDir = path.join(SITE_ROOT, "dist", "players");
  if (!fs.existsSync(playersDir)) return [];
  return fs
    .readdirSync(playersDir, { withFileTypes: true })
    .filter((e) => e.isDirectory())
    .map((e) => e.name);
}

// A goalie page's hero strip renders its position pill as plain "G" --
// the one reliable, data-independent way to tell a goalie page from a
// skater page from rendered HTML alone (role itself isn't in the DOM).
function isGoaliePage(html: string): boolean {
  return /class="pos-pill"[^>]*>G<\/span>/.test(html);
}

describe("Player page — StreaksBlock", () => {
  it("every skater page shows the 'Point streaks' section; every goalie page never does", () => {
    const ids = listPlayerIds();
    if (ids.length === 0) return;
    let sawAtLeastOneSkater = false;
    let sawAtLeastOneGoalie = false;
    for (const id of ids) {
      const html = readDist(`players/${id}/index.html`);
      if (!html) continue;
      if (isGoaliePage(html)) {
        sawAtLeastOneGoalie = true;
        expect(html, `goalie ${id} should not show Point streaks`).not.toContain("Point streaks");
      } else {
        sawAtLeastOneSkater = true;
        expect(html, `skater ${id} should show Point streaks`).toContain("Point streaks");
      }
    }
    // The committed sample dataset and the real DET roster both have at
    // least one of each role -- a false pass (e.g. every id silently
    // skipped) would otherwise go unnoticed.
    expect(sawAtLeastOneSkater).toBe(true);
    expect(sawAtLeastOneGoalie).toBe(true);
  });
});

describe("Leaders page — Active point streaks list", () => {
  it("shows the section heading and, when the list is empty, an honest empty state", () => {
    // Team-home-page task (2026-12-30): this list lives on /leaders/
    // now -- the bare route is the new Team page instead.
    const html = readDist("leaders/index.html");
    if (!html) return;
    expect(html).toContain("Active point streaks");
    // Either a real entry (a player link inside the "Current point
    // streaks" leader list) or the explicit empty-state sentence -- an
    // honest list is never silently just missing both.
    const hasEmptyState = html.includes("No one on a notable point streak right now.");
    const heading = html.indexOf("Active point streaks");
    const sectionTail = html.slice(heading, heading + 2000);
    const hasEntry = /class="leader-list card"[^>]*>.*?<a [^>]*href="\/players\//s.test(sectionTail);
    expect(hasEmptyState || hasEntry).toBe(true);
  });
});
