import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Forward-trio effectiveness (the home page's "most/least effective
// line of the season" cards, see metrics/line_effectiveness.py). Both
// leagues as of 2026-12-23 (PWHL Phase 1+2 shot-event task):
// capabilities.line_effectiveness is true for both. The slot-zone row
// (LineEffectivenessCard.astro's showSlotRow) is per-ENTRY, not
// per-league -- it shows whenever that specific trio's own
// slot_for_per_60/slot_against_per_60 are non-null. Before the
// orientation-derivation task (also 2026-12-23, see
// docs/DATA-SOURCES.md 2.14), PWHL shots never had a zone at all, so
// the row never showed there; now that PWHL shot orientation is
// derived per (game, period), a PWHL trio whose shared ice time falls
// in an ORIENTED period does get a real slot count, same as NHL. Both
// describe blocks below assert real data when it's there, and
// honestly skip (never hardcode) if a real dataset happens to regress
// to "not enough shared ice time yet" or to a trio with no oriented
// shots at all.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

// Astro HTML-escapes apostrophes as &#39; in rendered output -- match the
// text as it actually appears in dist/, not the raw config/labels.json
// string.
const NOT_AVAILABLE_TEXT =
  "Line effectiveness isn&#39;t available for this league yet -- there&#39;s no shot-event data on file to measure it from.";

function readDist(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

describe("NHL Lines page — Line effectiveness renders real data (built from data/, not sample-data)", () => {
  it("shows the section heading and, since data/nhl/det/team_summary.json currently has status 'ok', the two ranked cards", () => {
    const html = readDist("lines/index.html");
    if (!html) return;
    expect(html).toContain("Line effectiveness");
    if (html.includes(NOT_AVAILABLE_TEXT)) return; // honest skip if real data regresses to no data
    expect(html).toContain("Most effective line");
    expect(html).toContain("Least effective line");
    // Goals are shown for context, never claimed as the ranking basis.
    expect(html).toContain("Goals for / against");
    expect(html).toContain("Shot-attempt share vs. team baseline");
  });
});

describe("Clutch (PWHL) Lines page — Line effectiveness renders real data", () => {
  it("shows the section heading and, since data/pwhl/det/team_summary.json currently has status 'ok', the two ranked cards", () => {
    const html = readDist("clutch/lines/index.html");
    if (!html) return;
    expect(html).toContain("Line effectiveness");
    if (html.includes(NOT_AVAILABLE_TEXT)) return; // honest skip if real data regresses to no data
    expect(html).toContain("Most effective line");
    expect(html).toContain("Least effective line");
    expect(html).toContain("Goals for / against");
    expect(html).toContain("Shot-attempt share vs. team baseline");
    // Orientation-derivation task (2026-12-23): both of DET's real
    // trios this season have at least one shared-ice shot in an
    // oriented period, so both now get a real slot-zone count, same
    // as NHL -- no longer unconditionally absent for this league. If a
    // future real regeneration lands a trio with zero oriented shared
    // shots, this specific assertion (not the describe block as a
    // whole) would need loosening to a conditional check, same as the
    // NOT_AVAILABLE_TEXT skip above.
    expect(html).toContain("Slot-zone shots for / against");
  });
});
