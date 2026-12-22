// Mirrors data/schema/labels.schema.json (the published data/labels.json).
export interface TagText {
  label: string;
  description: string;
}

export interface FormScopeLabels {
  on_fire: TagText;
  ice_cold: TagText;
}

export interface Per60DetailText {
  label_prefix: string;
  explainer: string;
}

export interface HomeText {
  no_flags_text: string;
}

export interface InfoText {
  percentile: string;
  trend: string;
  career: string;
  last_n_games: string;
  data_limitations: string;
  leader_minimums: string;
  streak: string;
  confidence_tier: string;
  shot_zones: string;
}

// The four confidence_tier values that have display text (see
// config/labels.json's `confidence` block) -- "not_applicable"
// (types/player.ts's ConfidenceTier) never needs a badge, so it has no
// entry here.
export type ConfidenceLabelTier = "established" | "settling" | "early_read" | "insufficient";

export interface SampleDataBannerText {
  text: string;
}

export interface Last10TableLabels {
  explainer: string;
  row_labels: {
    last10: string;
    season: string;
  };
  columns: {
    games: string;
    goals: string;
    assists: string;
    points: string;
    shots: string;
    hits: string;
    blocked_shots: string;
    plus_minus: string;
    pim: string;
    avg_toi_seconds: string;
    shots_against: string;
    saves: string;
    goals_against: string;
    save_pct: string;
  };
  game_table_columns: {
    date: string;
    opponent: string;
    home_away: string;
  };
}

export interface ShotZonesLabels {
  skater_heading: string;
  goalie_heading: string;
  not_available_text: string;
  no_shots_recorded_text: string;
  zone_table_columns: {
    zone: string;
    shots: string;
    goals: string;
    shooting_pct: string;
    share_of_shots: string;
    shots_faced: string;
    goals_against: string;
    save_pct: string;
  };
  shot_type_heading: string;
  shot_type_table_columns: {
    shot_type: string;
    attempts: string;
    share: string;
  };
  // {zone} is filled in with the zone's own display label (looked up
  // from data/league_capabilities.json via lib/format/zoneLabel.ts),
  // {goals_against}/{shots_faced} with the insight's own numbers.
  insight_ok_template: string;
  insight_too_few_text: string;
  insight_not_available_text: string;
}

export interface PositionLabels {
  C: string;
  L: string;
  R: string;
  D: string;
  G: string;
}

export interface LabelsDoc {
  positions: PositionLabels;
  per60_detail: Per60DetailText;
  home: HomeText;
  info: InfoText;
  sample_data_banner: SampleDataBannerText;
  last10_table: Last10TableLabels;
  shot_zones: ShotZonesLabels;
  headline: {
    points_per_60: TagText;
    points_per_game: TagText;
    save_pct: TagText;
  };
  form: {
    last10: FormScopeLabels;
    season: FormScopeLabels;
  };
  style: Record<
    | "offensive_menace"
    | "defense_first"
    | "just_punching_things"
    | "offensive_black_hole"
    | "offensive_minded"
    | "cardio_merchant"
    | "defensive_black_hole"
    | "under_the_radar"
    | "balanced_presence",
    TagText
  >;
  confidence: Record<ConfidenceLabelTier, TagText>;
}
