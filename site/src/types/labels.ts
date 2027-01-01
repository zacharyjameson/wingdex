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
  shot_summary: string;
  deployment: string;
  line_effectiveness: string;
  // Pre-existing gap, fixed in passing (2026-12-30): tier_scaling has
  // been a required schema field (and real rendered text, see
  // PlayersIndexPage.astro/LeadersPage.astro's own tier_scaling info
  // icons) since the tier-scaling task -- it was just never added to
  // this TS interface, so `labels.info.tier_scaling` type-checked as an
  // error despite always being present at runtime.
  tier_scaling: string;
  on_ice_impact: string;
  team_vitals: string;
  standings: string;
  // PWHL points-rule bug fix (2026-12-30): the PWHL's own real 3-2-1-0
  // points system and RW-OTW-OTL-RL record format -- shown only on
  // PWHL pages.
  pwhl_record_format: string;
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
  // {placed}/{total} placeholders (orientation-derivation task,
  // 2026-12-23).
  coverage_template: string;
  // Dot-shape legend text (CSS-only shot-filters task, 2026-12-23) --
  // each outcome has its own shape, not just color.
  legend: {
    goal: string;
    goal_against: string;
    save: string;
    miss: string;
    block: string;
  };
  // Outcome/Strength filter fieldset + "Show zone outlines" checkbox
  // text (CSS-only shot-filters task, 2026-12-23).
  filters: {
    outcome_legend: string;
    strength_legend: string;
    all_label: string;
    // Shot-chart-fixes task (2026-12-23): skater-only combined goal+save
    // filter ("every shot that reached the net"). Never shown for a
    // goalie -- his shot_zones already only ever contains shots that
    // reached him, so an SOG filter there would be a no-op dressed up
    // as a choice.
    sog_label: string;
    goal_label: string;
    goal_against_label: string;
    save_label: string;
    miss_label: string;
    block_label: string;
    // Same task: an (i) caveat next to the "Shot blocked" filter option
    // (skater-only) -- a bare "Blocks" label reads, to a casual fan, as
    // "blocks HE made," not "shots of HIS that got blocked." This text
    // corrects that.
    block_caveat: string;
    ev_label: string;
    pp_label: string;
    pk_label: string;
    show_zone_outlines_label: string;
    caveat: string;
  };
}

// Orientation-free shot-by-strength table (PWHL Phase 1, 2026-12-23) --
// the simpler counterpart to ShotZonesLabels above, shown instead of
// it for a league with capabilities.shot_events but not
// capabilities.shot_location (PWHL this round). strength_state_labels
// keys exactly match types/player.ts's StrengthState ("ev"/"pp"/"pk"/
// "other").
export interface ShotSummaryLabels {
  skater_heading: string;
  goalie_heading: string;
  not_available_text: string;
  no_shots_recorded_text: string;
  strength_state_labels: {
    ev: string;
    pp: string;
    pk: string;
    other: string;
  };
  table_columns: {
    strength_state: string;
    attempts: string;
    on_goal: string;
    goals: string;
    shooting_pct: string;
    shots_faced: string;
    goals_against: string;
    save_pct: string;
  };
}

// Phase 3 (linemates/lines, 2026-12-22). Shared by the player page's
// Deployment section and the home page's Lines card -- see
// metrics/lines.py. cut_template has four placeholders the site fills
// in -- {games_with_shift_data}, {games_played}, {since_date},
// {through_date}; last_n_heading_template has three --
// {window_games}, {since_date}, {through_date} (forward-trio-
// effectiveness bump, schema_version 16 -- real dates instead of a
// bare count, since "last N games" means the last N games THAT HAVE
// shift data, not the team's literal last N games on the schedule).
// stale_window_text has one -- {through_date} -- shown when that date
// is older than the team's own latest_game_date.
export interface DeploymentLabels {
  player_heading: string;
  team_heading: string;
  not_available_text: string;
  not_applicable_text: string;
  no_shift_data_player_text: string;
  no_games_team_text: string;
  cut_template: string;
  stale_window_text: string;
  role_label: string;
  pp_unit_label: string;
  pk_partner_label: string;
  linemates_heading_forward: string;
  linemates_heading_defense: string;
  toi_split_heading: string;
  toi_ev_label: string;
  toi_pp_label: string;
  toi_pk_label: string;
  forward_lines_heading: string;
  defense_pairs_heading: string;
  pp_units_heading: string;
  last_n_heading_template: string;
  season_heading: string;
  flexible_positions_note: string;
  // Deployment-card new-insights task (2026-12-23): the compact stat
  // grid below the TOI split -- see types/player.ts's
  // SpecialTeamsRank/ShiftLengthVsGroup/PlayerImpact.
  insights_heading: string;
  special_teams_rank_label: string;
  special_teams_rank_pp_template: string;
  special_teams_rank_pk_template: string;
  special_teams_rank_not_applicable_text: string;
  shift_length_label: string;
  shift_length_template: string;
  shift_length_longer_word: string;
  shift_length_shorter_word: string;
  shift_length_typical_word: string;
  shift_length_insufficient_text: string;
  on_ice_impact_label: string;
  on_ice_impact_template: string;
  on_ice_impact_insufficient_text: string;
  on_ice_impact_not_available_text: string;
  with_without_label_template: string;
  with_without_template: string;
  with_without_not_applicable_text: string;
  with_without_insufficient_text: string;
  with_without_not_available_text: string;
}

// Forward-trio effectiveness (the home page's "most/least effective
// line of the season" cards) -- see metrics/line_effectiveness.py.
// cut_template has four placeholders -- {games_with_shift_and_shot_data},
// {games_played}, {since_date}, {through_date}.
export interface LineEffectivenessLabels {
  team_heading: string;
  most_effective_heading: string;
  least_effective_heading: string;
  not_available_text: string;
  insufficient_text: string;
  cut_template: string;
  shared_toi_label: string;
  attempt_share_label: string;
  attempts_label: string;
  slot_label: string;
  goals_for_against_label: string;
  style_drives_offense: string;
  style_suppresses_chances: string;
  style_two_way: string;
  style_getting_outshot: string;
  style_balanced: string;
}

// Team home page (team-home-page task, 2026-12-30) -- see
// components/pages/TeamHomePage.astro.
export interface TeamHomeLabels {
  intro_template: string;
  standings_heading: string;
  vitals_heading: string;
  vitals_based_on_games_template: string;
  strengths_heading: string;
  weaknesses_heading: string;
  strengths_weaknesses_empty_text: string;
  recent_results_heading: string;
  upcoming_games_heading: string;
  no_recent_results_text: string;
  no_upcoming_games_text: string;
  team_leaders_heading: string;
  view_full_leaders_label: string;
  as_of_label: string;
  wildcard_template: string;
  full_table_disclosure_label: string;
}

export interface PositionLabels {
  C: string;
  L: string;
  R: string;
  D: string;
  G: string;
}

// Public-launch-prep task (2026-12-30) -- see Footer.astro.
export interface FooterLabels {
  unaffiliated_notice: string;
  non_commercial_notice: string;
  data_source_notice: string;
  about_link_text: string;
  pwhl_attribution_text: string;
  pwhl_attribution_url: string;
  pwhl_powered_by_text: string;
  pwhl_powered_by_url: string;
}

// Public-launch-prep task (2026-12-30) -- see pages/about.astro.
export interface AboutLabels {
  title: string;
  what_is_this: string;
  data_source: string;
  update_cadence: string;
  data_as_of_note: string;
  methods_link_text: string;
  methods_link_url: string;
  report_problem_text: string;
  report_problem_url: string;
}

export interface LabelsDoc {
  positions: PositionLabels;
  per60_detail: Per60DetailText;
  home: HomeText;
  info: InfoText;
  sample_data_banner: SampleDataBannerText;
  last10_table: Last10TableLabels;
  shot_zones: ShotZonesLabels;
  shot_summary: ShotSummaryLabels;
  deployment: DeploymentLabels;
  line_effectiveness: LineEffectivenessLabels;
  team_home: TeamHomeLabels;
  footer: FooterLabels;
  about: AboutLabels;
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
