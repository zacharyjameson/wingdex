// Mirrors data/schema/labels.schema.json (the published data/labels.json).
export interface TagText {
  label: string;
  description: string;
}

export interface FormScopeLabels {
  on_fire: TagText;
  ice_cold: TagText;
}

export interface LabelsDoc {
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
