// Mirrors data/schema/league_capabilities.schema.json (the published
// data/league_capabilities.json, itself a verbatim republish of the
// hand-maintained config/leagues.json -- see league_config.py's
// publish_league_capabilities). Kept intentionally narrow: only the
// fields the site actually reads are typed here (the schema's own
// `additionalProperties: true` at several levels allows plenty this
// site never needs, e.g. per-stat_definition caveats, which live on
// each player doc's own `stats[]` entries instead and never need a
// second copy here).
export interface LeagueCapabilities {
  skater_game_level_toi: boolean;
  skater_game_level_giveaways_takeaways: boolean;
  skater_game_level_hits_blocks: boolean;
  goalie_game_level_toi: boolean;
  shot_location: boolean;
  season_aggregate_toi: boolean;
  // Split from one combined `advanced_metrics` flag (Phase C, PWHL
  // gameshifts): rate_form/style depend only on per-60 (ice-time-
  // adjusted) math, which PWHL now has too; career depends on a
  // career-history endpoint, which isn't wired up for PWHL yet -- see
  // config/leagues.json's own capabilities and this type's callers
  // (the home page's "not available" sections for a league without a
  // given one).
  rate_form: boolean;
  style: boolean;
  career: boolean;
}

export interface LeagueStreakForm {
  show_streak_min_games: number;
  on_fire_min_streak_games: number;
  require_multipoint_game_in_streak: boolean;
}

export interface LeagueEntry {
  display_name: string;
  status: "active" | "probed_only";
  capabilities: LeagueCapabilities;
  window_games: number;
  streak_form: LeagueStreakForm;
}

export interface LeagueCapabilitiesDoc {
  leagues: Record<string, LeagueEntry>;
}
