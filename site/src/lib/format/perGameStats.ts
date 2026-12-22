import type { PlayerDoc, StatEntry } from "../../types/player.js";

// Per-game headline / per-60 detail pairing (owner-approved 2026-12-17):
// "per-game as the headline, per-60 as the ice-time-adjusted detail." The
// pairing itself is hardcoded here, the same way lib/format/style.ts
// already hardcodes which per-60 stat feeds which style axis -- these are
// fixed, known NHL skater stat keys (config/leagues.json's
// per_60_counterpart/per_game_counterpart fields are the pipeline's copy
// of this same pairing, kept for the Python side's own clarity; the site
// doesn't read config/leagues.json directly, per the pipeline/site
// boundary contract, so it keeps its own small copy here).
//
// Order matches config/leagues.json's stat_definitions order: production
// before activity, points before shots before hits before blocks.
export const PER_GAME_STAT_ORDER: readonly string[] = [
  "points_per_game",
  "shots_per_game",
  "hits_per_game",
  "blocked_shots_per_game",
];

export const PER_GAME_TO_PER_60: Readonly<Record<string, string>> = {
  points_per_game: "points_per_60",
  shots_per_game: "shots_per_60",
  hits_per_game: "hits_per_60",
  blocked_shots_per_game: "blocked_shots_per_60",
};

export interface PerGamePair {
  perGame: StatEntry;
  per60: StatEntry;
}

/**
 * This skater's per-game stats that have a per-60 counterpart ON THIS
 * PLAYER'S OWN DOC, each paired with it, in display order. A league
 * with no per-60 stat_definitions at all would have its player docs
 * carry the per-game stats as plain, unpaired rows instead (see
 * nonPerGameStats below) -- as of Phase C gameshifts, PWHL has real
 * per-60 stats too and is no longer such a league. Reading "does the
 * counterpart exist on this doc" rather than reaching for
 * config/leagues.json directly keeps this function working for any
 * league without the site needing its own copy of which leagues have
 * per-60 stats.
 */
export function perGameStatPairs(player: PlayerDoc): PerGamePair[] {
  const byKey = new Map(player.stats.map((s) => [s.key, s]));
  const pairs: PerGamePair[] = [];
  for (const key of PER_GAME_STAT_ORDER) {
    const perGame = byKey.get(key);
    if (!perGame) continue;
    const per60Key = PER_GAME_TO_PER_60[key]!;
    const per60 = byKey.get(per60Key);
    if (per60) pairs.push({ perGame, per60 });
  }
  return pairs;
}

/** Every stat NOT already shown as a per-game/per-60 pair above --
 * for NHL, that's just giveaway_takeaway_diff; for a league with no
 * per-60 stats at all (PWHL this version), every per-game stat lands
 * here instead, as its own plain row (no "adjusted for ice time"
 * detail line, since there's nothing to adjust by). */
export function nonPerGameStats(player: PlayerDoc): StatEntry[] {
  const pairedKeys = new Set(perGameStatPairs(player).flatMap((p) => [p.perGame.key, p.per60.key]));
  return player.stats.filter((s) => !pairedKeys.has(s.key));
}
