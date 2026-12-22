import { describe, it, expect } from "vitest";
import { perGameStatPairs, nonPerGameStats, PER_GAME_STAT_ORDER } from "../src/lib/format/perGameStats.js";
import type { PlayerDoc, StatEntry } from "../src/types/player.js";

function stat(key: string, overrides: Partial<StatEntry> = {}): StatEntry {
  return {
    key,
    label: key,
    category: "production",
    headline: key === "points_per_60",
    caveat: null,
    comparability: null,
    higher_is_better: true,
    season_value: 1,
    status: "ranked",
    percentile: 50,
    trend: {
      rolling_value: 1,
      season_with_team_value: 1,
      rolling_games_count: 10,
      status: "ok",
      direction: "no_clear_change",
      direction_label: "no clear change",
    },
    form: {
      last10: { status: "ok", tag: null, label: null, basis: null },
      season: { status: "ok", tag: null, label: null, basis: null },
    },
    career: {
      status: "ok",
      direction: "no_clear_change",
      direction_label: "in line with his career norm",
      reason: null,
      career_value: 1,
      season_value_for_comparison: 1,
      prior_games: 200,
    },
    ...overrides,
  };
}

function player(stats: StatEntry[]): PlayerDoc {
  return {
    schema_version: 5,
    league: "nhl",
    season: "20262027",
    player_id: 1,
    name: "Test Player",
    team: "DET",
    position: "C",
    position_group: "forward",
    role: "skater",
    multi_team_season: false,
    games_played_season_all_teams: 20,
    games_played_with_team: 20,
    meets_min_sample: true,
    min_sample: { metric: "skater_toi_seconds", threshold: 9000, actual: 20000 },
    last10_window: { games_count: 10, start_date: "2026-11-01", end_date: "2026-12-01", is_full_window: true },
    last10_totals: {
      games: 10,
      goals: 5,
      assists: 5,
      points: 10,
      shots: 20,
      hits: 10,
      blocked_shots: 5,
      plus_minus: 2,
      pim: 2,
      avg_toi_seconds: 1000,
      shots_against: null,
      saves: null,
      goals_against: null,
      save_pct: null,
    },
    season_totals_with_team: {
      games: 20,
      goals: 10,
      assists: 10,
      points: 20,
      shots: 40,
      hits: 20,
      blocked_shots: 10,
      plus_minus: 4,
      pim: 4,
      avg_toi_seconds: 1000,
      shots_against: null,
      saves: null,
      goals_against: null,
      save_pct: null,
    },
    last10_games: [],
    data_source: "live",
    generated_at: "2026-12-17T00:00:00Z",
    stats,
    style: {
      season: {
        status: "not_applicable",
        archetype: null,
        label: null,
        axes: { offense: null, shots: null, hits: null, blocks: null },
        toi_percentile: null,
        relative_plus_minus_per_60: null,
      },
      last10: {
        status: "not_applicable",
        archetype: null,
        label: null,
        axes: { offense: null, shots: null, hits: null, blocks: null },
        toi_percentile: null,
        relative_plus_minus_per_60: null,
      },
    },
    headline_form: null,
    streaks: {
      status: "ok",
      current_point_streak: { games: 0, goals: 0, assists: 0, points: 0, start_date: null },
      longest_point_streak: { games: 0, start_date: null, end_date: null },
      current_pointless_streak: { games: 0 },
    },
  };
}

const ALL_SKATER_KEYS = [
  "points_per_game",
  "points_per_60",
  "shots_per_game",
  "shots_per_60",
  "hits_per_game",
  "hits_per_60",
  "blocked_shots_per_game",
  "blocked_shots_per_60",
  "giveaway_takeaway_diff",
];

describe("perGameStatPairs", () => {
  it("pairs every per-game stat with its per-60 counterpart, in order", () => {
    const doc = player(ALL_SKATER_KEYS.map((k) => stat(k)));
    const pairs = perGameStatPairs(doc);
    expect(pairs.map((p) => p.perGame.key)).toEqual(PER_GAME_STAT_ORDER);
    expect(pairs.map((p) => p.per60.key)).toEqual([
      "points_per_60",
      "shots_per_60",
      "hits_per_60",
      "blocked_shots_per_60",
    ]);
  });

  it("each pair's per-game and per-60 status are independent, not copied", () => {
    const doc = player([
      stat("points_per_game", { status: "ranked", percentile: 90 }),
      stat("points_per_60", { status: "limited_sample", percentile: null }),
      ...ALL_SKATER_KEYS.filter((k) => k !== "points_per_game" && k !== "points_per_60").map((k) => stat(k)),
    ]);
    const pairs = perGameStatPairs(doc);
    const pointsPair = pairs.find((p) => p.perGame.key === "points_per_game")!;
    expect(pointsPair.perGame.status).toBe("ranked");
    expect(pointsPair.perGame.percentile).toBe(90);
    expect(pointsPair.per60.status).toBe("limited_sample");
    expect(pointsPair.per60.percentile).toBeNull();
  });

  it("skips a per-game stat with no per-60 counterpart on this doc, rather than throwing (PWHL: a league with no per-60 stats at all)", () => {
    const doc = player([stat("points_per_game")]); // no points_per_60, and no per-60 stats exist at all
    expect(perGameStatPairs(doc)).toEqual([]);
  });

  it("a PWHL-shaped doc (every per-game stat, no per-60 counterparts) pairs nothing", () => {
    const pwhlKeys = ["points_per_game", "goals_per_game", "assists_per_game", "shots_per_game", "hits_per_game", "blocked_shots_per_game"];
    const doc = player(pwhlKeys.map((k) => stat(k)));
    expect(perGameStatPairs(doc)).toEqual([]);
  });
});

describe("nonPerGameStats", () => {
  it("returns only the stats not involved in a per-game/per-60 pairing", () => {
    const doc = player(ALL_SKATER_KEYS.map((k) => stat(k)));
    const rest = nonPerGameStats(doc);
    expect(rest.map((s) => s.key)).toEqual(["giveaway_takeaway_diff"]);
  });

  it("a PWHL-shaped doc (no per-60 stats at all) returns every stat as a plain, unpaired row", () => {
    const pwhlKeys = ["points_per_game", "goals_per_game", "assists_per_game", "shots_per_game", "hits_per_game", "blocked_shots_per_game"];
    const doc = player(pwhlKeys.map((k) => stat(k)));
    expect(nonPerGameStats(doc).map((s) => s.key)).toEqual(pwhlKeys);
  });
});
