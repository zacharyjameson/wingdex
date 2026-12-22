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
}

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
}
