import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase C, C3: the PWHL/HockeyTech feed's own response carries a
// required attribution line (docs/DATA-SOURCES.md 2.9.4) -- it must
// appear on Clutch pages, linking exactly where the feed declares
// ("required_link": "http://leaguestat.com" for the copyright line;
// hockeytech.com for "Powered by HockeyTech.com"), and the
// non-affiliation notice must cover the PWHL, the Detroit Clutch, and
// HockeyTech. NHL-only pages must not carry PWHL attribution they have
// nothing to do with.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function read(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

describe("Footer attribution", () => {
  it("Clutch pages carry both required PWHL/HockeyTech attribution lines, linked exactly as the feed declares", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    // Astro HTML-escapes an apostrophe in text content -- and does so
    // DIFFERENTLY depending on whether the text is a static template
    // literal (a bare "'") or, as of the public-launch-prep task, a
    // runtime string pulled from config/labels.json (rendered as the
    // multi-character entity "&#39;") -- match any of the real forms
    // rather than assuming a single-character substitution.
    expect(html).toMatch(
      /<a href="http:\/\/leaguestat\.com"[^>]*>Official statistics provided by Professional Women(?:'|&#39;|&#x27;)s Hockey League<\/a>/,
    );
    expect(html).toMatch(/<a href="https:\/\/hockeytech\.com"[^>]*>Powered by HockeyTech\.com<\/a>/);
  });

  it("every Clutch route carries the attribution, not just the home page", () => {
    for (const rel of ["clutch/index.html", "clutch/players/index.html"]) {
      const html = read(rel);
      if (!html) continue;
      expect(html).toContain("leaguestat.com");
      expect(html).toContain("hockeytech.com");
    }
  });

  it("NHL pages do NOT carry PWHL/HockeyTech attribution", () => {
    const html = read("index.html");
    if (!html) return;
    expect(html).not.toContain("leaguestat.com");
    expect(html).not.toContain("hockeytech.com");
  });

  it("the non-affiliation notice covers the PWHL, the Detroit Clutch, and HockeyTech", () => {
    const html = read("clutch/index.html");
    if (!html) return;
    const notice = html.match(/<p class="notice"[^>]*>[\s\S]*?<\/p>/);
    expect(notice).not.toBeNull();
    expect(notice![0]).toContain("PWHL");
    expect(notice![0]).toContain("Detroit Clutch");
    expect(notice![0]).toContain("HockeyTech");
  });
});
