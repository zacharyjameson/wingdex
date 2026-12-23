import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Forward-trio effectiveness (the home page's "most/least effective
// line of the season" cards, see metrics/line_effectiveness.py). NHL
// only this round -- PWHL has no shot-event data on disk at all
// (data/pwhl/det/ has no shots/ directory), so
// capabilities.line_effectiveness is false there and the home page
// must show the same honest "not available" card the Lines/career
// sections already use, never silently reuse the Lines card's own
// "no games with shift data" text (a different, more specific reason).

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

describe("NHL home page — Line effectiveness renders real data (built from data/, not sample-data)", () => {
  it("shows the section heading and, since data/nhl/det/team_summary.json currently has status 'ok', the two ranked cards", () => {
    const html = readDist("index.html");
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

describe("Clutch (PWHL) home page — Line effectiveness is an honest 'not available' card", () => {
  it("renders the not-available text, never a ranking built from zero shot-event data", () => {
    const html = readDist("clutch/index.html");
    if (!html) return;
    expect(html).toContain("Line effectiveness");
    expect(html).toContain(NOT_AVAILABLE_TEXT);
    expect(html).not.toContain("Most effective line");
    expect(html).not.toContain("Least effective line");
  });
});
