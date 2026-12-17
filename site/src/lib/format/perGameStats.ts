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
 * This skater's four per-game stats, each paired with its own per-60
 * counterpart, in display order. Throws (rather than silently skipping)
 * if a player doc is missing one of these keys -- that means the
 * pipeline/site are out of sync on the stat contract, exactly the kind
 * of thing that should fail a build loudly, not render a blank row.
 */
export function perGameStatPairs(player: PlayerDoc): PerGamePair[] {
  const byKey = new Map(player.stats.map((s) => [s.key, s]));
  return PER_GAME_STAT_ORDER.map((key) => {
    const perGame = byKey.get(key);
    const per60Key = PER_GAME_TO_PER_60[key]!;
    const per60 = byKey.get(per60Key);
    if (!perGame || !per60) {
      throw new Error(
        `player ${player.player_id} (${player.name}) is missing stat "${key}" or its per-60 ` +
          `counterpart "${per60Key}" -- pipeline/site stat contract is out of sync.`,
      );
    }
    return { perGame, per60 };
  });
}

/** Every OTHER skater stat (currently just giveaway_takeaway_diff) --
 * shown as its own row, unaffected by the per-game/per-60 pairing. */
export function nonPerGameStats(player: PlayerDoc): StatEntry[] {
  const pairedKeys = new Set([...PER_GAME_STAT_ORDER, ...Object.values(PER_GAME_TO_PER_60)]);
  return player.stats.filter((s) => !pairedKeys.has(s.key));
}
