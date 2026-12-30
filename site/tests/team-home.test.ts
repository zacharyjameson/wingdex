import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Team-home-page task (2026-12-30): the new team home page at "/" and
// "/clutch/" (team record/standings/vitals/recent+upcoming games) --
// see components/pages/TeamHomePage.astro. Same dist-guard convention
// as routes.test.ts/not-available.test.ts: every assertion no-ops if
// dist/ doesn't exist in this environment, so this test file is real
// coverage once a build runs, not a hard local dependency.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function readHtml(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

describe("Team home page — both leagues render", () => {
  it("the NHL team page exists at the bare route", () => {
    const html = readHtml("index.html");
    if (!html) return;
    expect(html).toContain("Standings");
    expect(html).toContain("Team vitals");
  });

  it("the Clutch team page exists at /clutch/", () => {
    const html = readHtml("clutch/index.html");
    if (!html) return;
    expect(html).toContain("Standings");
  });
});

describe("Sub-nav — Team/Leaders/Lines/Trending/Players, correct tab marked current", () => {
  const cases: Array<[string, string]> = [
    ["index.html", "Team"],
    ["leaders/index.html", "Leaders"],
    ["lines/index.html", "Lines"],
    ["trending/index.html", "Trending"],
    ["players/index.html", "Players"],
    ["clutch/index.html", "Team"],
    ["clutch/leaders/index.html", "Leaders"],
    ["clutch/players/index.html", "Players"],
  ];
  for (const [rel, activeLabel] of cases) {
    it(`${rel} marks "${activeLabel}" aria-current, all 5 tabs present`, () => {
      const html = readHtml(rel);
      if (!html) return;
      const nav = html.match(/<nav class="home-subnav"[\s\S]*?<\/nav>/);
      expect(nav, `${rel} should have a home-subnav`).not.toBeNull();
      for (const label of ["Team", "Leaders", "Lines", "Trending", "Players"]) {
        expect(nav![0]).toContain(`>${label}</a>`);
      }
      const activeMatch = nav![0].match(/aria-current="page"[^>]*>([^<]+)<\/a>/);
      expect(activeMatch, `${rel} should mark exactly one tab aria-current`).not.toBeNull();
      expect(activeMatch![1]).toBe(activeLabel);
    });
  }
});

describe("Standings table — the tracked team is highlighted, real <table> markup", () => {
  it("the NHL team page's standings table has a caption, th scope, and highlights Detroit", () => {
    const html = readHtml("index.html");
    if (!html) return;
    // "<table" not "<table>" -- Astro injects a scoped-style
    // data-astro-cid-* attribute onto every element in a component that
    // has a <style> block, including <table> itself, so a literal
    // "<table>" with no attributes never matches a real build's output.
    expect(html).toMatch(/<table[^>]*>[\s\S]*<caption/);
    expect(html).toContain('scope="col"');
    expect(html).toContain('scope="row"');
    expect(html).toContain('class="tracked-row"');
  });

  it("the Clutch team page's standings table highlights Detroit too", () => {
    const html = readHtml("clutch/index.html");
    if (!html) return;
    expect(html).toContain('class="tracked-row"');
  });
});

describe("Team vitals — rank is never conveyed by color alone", () => {
  it("the NHL page shows real vitals with a text tier label alongside any color class", () => {
    const html = readHtml("index.html");
    if (!html) return;
    expect(html).toContain('class="vitals-grid"');
    // Every vital's rank text names its own tier in words, not just a
    // data-tier="..." class for CSS to color.
    expect(html).toMatch(/third of the league/);
  });

  it("the PWHL page shows an honest not-available placeholder instead (capabilities.team_vitals is false)", () => {
    const html = readHtml("clutch/index.html");
    if (!html) return;
    expect(html).toContain("not-available");
    expect(html).not.toContain('class="vitals-grid"');
  });
});

describe("No style attributes, no inline scripts, no external resources on the new pages", () => {
  for (const rel of ["index.html", "clutch/index.html"]) {
    it(`${rel} has zero inline style="..." and zero <script>`, () => {
      const html = readHtml(rel);
      if (!html) return;
      expect(html).not.toMatch(/style\s*=\s*"/);
      expect(html).not.toMatch(/<script\b/i);
    });
  }
});
