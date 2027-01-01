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
  // New 2026-12-23 (PWHL Phase 1 shot-event task): real per-game shot
  // events, independent of shot_location (zone/orientation
  // derivation) -- true for both leagues now. The site uses this
  // (alongside shot_location being false) to decide whether to render
  // ShotSummarySection.astro, the simpler by-strength table, instead
  // of ShotZoneSection.astro's richer zone/rink view.
  shot_events: boolean;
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

// One zone's display label and ice-coordinate bounds (metrics/shots.py's
// zone_for) -- only `key`/`label` are read by this site (the rink SVG
// draws its own fixed background, it doesn't need the raw bounds); the
// bounds are still published because league_capabilities.json is a
// verbatim republish of config/leagues.json, not a site-trimmed copy.
export interface ShotZoneDef {
  key: string;
  label: string;
  x_min: number;
  x_max: number;
  y_min: number;
  y_max: number;
}

export interface LeagueShotZones {
  zones: ShotZoneDef[];
}

// Which raw position codes (as stored on a player doc / peer-table row)
// belong to which group -- used for percentile-pool grouping on the
// pipeline side, and on the site side (team-themes task, 2026-12-23) to
// decide a position pill's color group (see lib/format/position.ts's
// positionPillGroup). Forwards (C/L/R for NHL, C/LW/RW for PWHL) are
// never split further here; see CLAUDE.md "Percentiles within position
// pools."
export interface LeaguePositionGroups {
  forward: string[];
  defense: string[];
  goalie: string[];
}

// This league's own on-page site brand (two-brand-config task,
// 2027-01-01) -- distinct from display_name (the league's own real
// name, e.g. "National Hockey League") and from LeagueCapabilitiesDoc's
// own project_slug (the repo/URL identity, never league-specific). Read
// by lib/brand.ts's brandFor() for the header wordmark, every <title>,
// the meta description, and the footer.
export interface LeagueBrand {
  name: string;
  wordmark: string;
  tagline: string;
}

export interface LeagueEntry {
  display_name: string;
  status: "active" | "probed_only";
  brand: LeagueBrand;
  capabilities: LeagueCapabilities;
  position_groups: LeaguePositionGroups;
  window_games: number;
  streak_form: LeagueStreakForm;
  shot_zones?: LeagueShotZones;
}

export interface LeagueCapabilitiesDoc {
  // The repo name and GitHub Pages URL path, always this value
  // regardless of which league's own `brand` (above) is showing --
  // see config/leagues.json's own project_slug_comment.
  project_slug: string;
  leagues: Record<string, LeagueEntry>;
}
