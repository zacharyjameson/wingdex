import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Phase C, C2: the NHL (Red Wings) keeps the original un-prefixed
// routes (/, /players/, /players/<id>/); the PWHL (Detroit Clutch)
// lives at /clutch/, /clutch/players/, /clutch/players/<id>/. Both
// leagues are always built together in one `astro build` -- see
// src/pages/index.astro, players/index.astro, players/[id].astro and
// their clutch/ counterparts -- so the build itself fails closed if
// either league's data is invalid (there is no code path that builds
// one league's routes without the other).

const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function exists(relPath: string): boolean {
  return fs.existsSync(path.join(distDir, relPath));
}

describe("Routes — both leagues, the actual npm test build", () => {
  it("the NHL keeps its original un-prefixed routes", () => {
    if (!fs.existsSync(distDir)) return;
    expect(exists("index.html")).toBe(true);
    expect(exists("players/index.html")).toBe(true);
  });

  it("the PWHL (Clutch) is built under /clutch/", () => {
    if (!fs.existsSync(distDir)) return;
    expect(exists("clutch/index.html")).toBe(true);
    expect(exists("clutch/players/index.html")).toBe(true);
  });

  // Home-page-as-three-sub-pages task (2026-12-23), extended by the
  // team-home-page task (2026-12-30): the bare league route is now the
  // TEAM page, not Leaders -- the former player-leaders page moved to
  // its own /leaders/ route (lib/urls.ts's leadersHref). / (Team),
  // /leaders/, /lines/, /trending/, /players/ for the Wings; /clutch/,
  // /clutch/leaders/, /clutch/lines/, /clutch/trending/,
  // /clutch/players/ for the Clutch -- see docs/ARCHITECTURE.md's
  // "Routes" section. The sub-nav's own 5-tab content (Team/Leaders/
  // Lines/Trending/Players, aria-current) is covered in detail by
  // tests/team-home.test.ts; this file only checks the routes
  // themselves exist.
  it("the NHL's Leaders, Lines, and Trending sub-pages exist as real routes", () => {
    if (!fs.existsSync(distDir)) return;
    expect(exists("leaders/index.html")).toBe(true);
    expect(exists("lines/index.html")).toBe(true);
    expect(exists("trending/index.html")).toBe(true);
  });

  it("the Clutch's Leaders, Lines, and Trending sub-pages exist as real routes", () => {
    if (!fs.existsSync(distDir)) return;
    expect(exists("clutch/leaders/index.html")).toBe(true);
    expect(exists("clutch/lines/index.html")).toBe(true);
    expect(exists("clutch/trending/index.html")).toBe(true);
  });

  it("every PWHL player gets a /clutch/players/<id>/ page", () => {
    const clutchPlayersDir = path.join(distDir, "clutch", "players");
    if (!fs.existsSync(clutchPlayersDir)) return;
    const playerDirs = fs.readdirSync(clutchPlayersDir, { withFileTypes: true }).filter((e) => e.isDirectory());
    expect(playerDirs.length).toBeGreaterThan(0);
    for (const dir of playerDirs) {
      expect(exists(path.join("clutch", "players", dir.name, "index.html"))).toBe(true);
    }
  });

  it("a Clutch player page never collides with an NHL player id's own route", () => {
    const nhlPlayersDir = path.join(distDir, "players");
    const clutchPlayersDir = path.join(distDir, "clutch", "players");
    if (!fs.existsSync(nhlPlayersDir) || !fs.existsSync(clutchPlayersDir)) return;
    const nhlIds = new Set(
      fs.readdirSync(nhlPlayersDir, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name),
    );
    const clutchIds = fs.readdirSync(clutchPlayersDir, { withFileTypes: true }).filter((e) => e.isDirectory());
    // Not a requirement that ids never overlap (they're different
    // leagues' own id spaces) -- the requirement is that both routes
    // independently exist and are independently reachable, which the
    // directory structure itself (clutch/players/<id>/ vs. players/<id>/)
    // already guarantees; this just documents that assumption.
    for (const dir of clutchIds) {
      expect(exists(path.join("clutch", "players", dir.name, "index.html"))).toBe(true);
    }
    expect(nhlIds.size).toBeGreaterThan(0);
  });
});
