import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Header.astro's league switch (Phase C, C1): a two-option pill (no
// JavaScript -- each option is a real <a>) that must appear in the same
// place on every page, correctly reflect which league the current page
// belongs to (aria-current="page" on the active option, and the
// data-league attribute driving the CSS thumb position), and link each
// option to that league's OWN home page -- never carrying a player id
// across leagues, since player ids differ between them (see urls.ts).
//
// Same build-ordering convention as the other dist-dependent tests in
// this suite: `npm test` always builds first; a bare `vitest run`
// during local dev may not have a dist/ yet, so these skip rather than
// fail in that case.

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));

function readDist(relPath: string): string | null {
  const file = path.join(SITE_ROOT, "dist", relPath);
  if (!fs.existsSync(file)) return null;
  return fs.readFileSync(file, "utf-8");
}

function extractSwitch(html: string): string {
  const match = html.match(/<div class="league-switch"[\s\S]*?<\/div>\s*<\/div>/);
  if (!match) throw new Error("league-switch markup not found");
  return match[0];
}

describe("League switch — present on every page, correct per-page state", () => {
  it("the NHL home page marks Red Wings as the active, current option", () => {
    const html = readDist("index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toContain('data-league="nhl"');
    expect(switchHtml).toMatch(/<a class="league-option" href="\/" aria-current="page"[^>]*>Red Wings<\/a>/);
    // The other option is present, keyboard-reachable (a real <a>, not
    // disabled/removed), but not marked current.
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/"[^>]*>Clutch<\/a>/);
    expect(switchHtml).not.toMatch(/href="\/clutch\/"[^>]*aria-current/);
  });

  it("the Clutch (PWHL) home page marks Clutch as the active, current option", () => {
    const html = readDist("clutch/index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toContain('data-league="pwhl"');
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/" aria-current="page"[^>]*>Clutch<\/a>/);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/"[^>]*>Red Wings<\/a>/);
  });

  it("switching league from a player page goes to that league's home, never to a player id in the other league", () => {
    const playersDistDir = path.join(SITE_ROOT, "dist", "players");
    if (!fs.existsSync(playersDistDir)) return;
    const first = fs.readdirSync(playersDistDir, { withFileTypes: true }).find((e) => e.isDirectory());
    if (!first) return;
    const html = fs.readFileSync(path.join(playersDistDir, first.name, "index.html"), "utf-8");
    const switchHtml = extractSwitch(html);
    // Both options still point at a league HOME, not at this player's
    // id carried into the other league.
    expect(switchHtml).toMatch(/href="\/"/);
    expect(switchHtml).toMatch(/href="\/clutch\/"/);
    expect(switchHtml).not.toMatch(new RegExp(`href="/clutch/players/${first.name}/`));
  });

  // Home-page-as-three-sub-pages task (2026-12-23): switching league from
  // /lines/ or /trending/ must land on that OTHER league's matching
  // sub-page, not always back to its Leaders/home page -- see
  // Header.astro's leagueHomeHref.
  it("switching league from /lines/ goes to the other league's own Lines page", () => {
    const html = readDist("lines/index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/lines\/" aria-current="page"[^>]*>Red Wings<\/a>/);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/lines\/"[^>]*>Clutch<\/a>/);
  });

  it("switching league from /trending/ goes to the other league's own Trending page", () => {
    const html = readDist("trending/index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toMatch(
      /<a class="league-option" href="\/trending\/" aria-current="page"[^>]*>Red Wings<\/a>/,
    );
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/trending\/"[^>]*>Clutch<\/a>/);
  });

  it("switching league from /clutch/lines/ goes back to the Wings' own Lines page", () => {
    const html = readDist("clutch/lines/index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/lines\/"[^>]*>Red Wings<\/a>/);
    expect(switchHtml).toMatch(
      /<a class="league-option" href="\/clutch\/lines\/" aria-current="page"[^>]*>Clutch<\/a>/,
    );
  });

  it("switching league from the Team/home page still goes to the other league's Team/home page", () => {
    const html = readDist("index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/"[^>]*>Clutch<\/a>/);
  });

  // Team-home-page task (2026-12-30): /leaders/ and /players/ are new
  // subpage cases for Header.astro's leagueHomeHref -- switching league
  // from either must preserve that same sub-page, not fall back to the
  // Team page.
  it("switching league from /leaders/ goes to the other league's own Leaders page", () => {
    const html = readDist("leaders/index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/leaders\/" aria-current="page"[^>]*>Red Wings<\/a>/);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/leaders\/"[^>]*>Clutch<\/a>/);
  });

  it("switching league from /players/ goes to the other league's own Players page", () => {
    const html = readDist("players/index.html");
    if (!html) return;
    const switchHtml = extractSwitch(html);
    expect(switchHtml).toMatch(/<a class="league-option" href="\/clutch\/players\/"[^>]*>Clutch<\/a>/);
  });

  it("is in the same place (inside the site header) on every route", () => {
    for (const rel of [
      "index.html",
      "lines/index.html",
      "trending/index.html",
      "players/index.html",
      "clutch/index.html",
      "clutch/lines/index.html",
      "clutch/trending/index.html",
      "clutch/players/index.html",
    ]) {
      const html = readDist(rel);
      if (!html) continue;
      const headerMatch = html.match(/<header class="site-header"[\s\S]*?<\/header>/);
      expect(headerMatch).not.toBeNull();
      expect(headerMatch![0]).toContain('class="league-switch"');
    }
  });
});
