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

export interface SampleDataBannerText {
  text: string;
}

export interface LabelsDoc {
  per60_detail: Per60DetailText;
  home: HomeText;
  sample_data_banner: SampleDataBannerText;
  headline: {
    points_per_60: TagText;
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
