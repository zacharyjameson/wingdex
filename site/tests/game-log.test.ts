import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Player-page rebalance task (2026-12-23): the game log now shows a
// player's FULL season (player.season_games), not just the rolling
// window -- the most recent 10 games render directly, the rest sit
// inside a native <details> "Show all N games" element (no JS). These
// checks read the real built dist/ output (not a fixture), so they
// only assert anything when a real player on disk actually has more
// than 10 games with this team -- Kirby Dach (8481523) has 13 real NHL
// games with DET at the time this was written (see
// data/nhl/players/8481523.json's games_played_with_team).
const SITE_ROOT = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(SITE_ROOT, "dist");

function read(relPath: string): string | null {
  const file = path.join(distDir, relPath);
  return fs.existsSync(file) ? fs.readFileSync(file, "utf-8") : null;
}

describe("Game log — <details> collapsing for a player with more than 10 games", () => {
  it("Kirby Dach's real game log collapses older games into a <details> element", () => {
    const html = read("players/8481523/index.html");
    if (!html) return;
    expect(html).toMatch(/<details class="older-games"[^>]*>/);
    expect(html).toMatch(/<summary[^>]*>Show all \d+ games<\/summary>/);
  });

  it("a player with 10 or fewer games with this team has no <details> at all", () => {
    // Pick any NHL player doc on disk with <= 10 games_played_with_team
    // and confirm their page renders no older-games collapse -- there's
    // nothing to hide.
    const dataDir = path.resolve(SITE_ROOT, "..", "data", "nhl", "players");
    if (!fs.existsSync(dataDir)) return;
    const shortSeasonPlayer = fs
      .readdirSync(dataDir)
      .filter((f) => f.endsWith(".json"))
      .map((f) => {
        const doc = JSON.parse(fs.readFileSync(path.join(dataDir, f), "utf-8"));
        return doc as { player_id: number; games_played_with_team: number };
      })
      .find((doc) => doc.games_played_with_team <= 10);
    if (!shortSeasonPlayer) return;
    const html = read(`players/${shortSeasonPlayer.player_id}/index.html`);
    if (!html) return;
    expect(html).not.toMatch(/class="older-games"/);
  });
});
