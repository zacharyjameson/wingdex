import { describe, it, expect } from "vitest";
import { resolveCareerText } from "../src/lib/format/career.js";
import type { CareerEntry } from "../src/types/player.js";

function career(overrides: Partial<CareerEntry>): CareerEntry {
  return {
    status: "ok",
    direction: null,
    direction_label: null,
    reason: null,
    career_value: null,
    season_value_for_comparison: null,
    prior_games: 0,
    ...overrides,
  };
}

// Every career.status value defined in player_metrics.schema.json's
// career_entry must render some honest, non-empty text -- a reader should
// never see a blank line or a raw status code.
describe("resolveCareerText — one honest string per career.status", () => {
  it("ok: passes through the pipeline's own direction_label", () => {
    const text = resolveCareerText(career({ status: "ok", direction: "up", direction_label: "above his career norm" }));
    expect(text).toBe("above his career norm");
  });

  it("no_prior_seasons: passes through the pipeline's label", () => {
    const text = resolveCareerText(career({ status: "no_prior_seasons", direction_label: "no prior NHL seasons" }));
    expect(text).toBe("no prior NHL seasons");
  });

  it("not_enough_career_data: passes through the pipeline's label", () => {
    const text = resolveCareerText(
      career({ status: "not_enough_career_data", direction_label: "not enough career data yet" }),
    );
    expect(text).toBe("not enough career data yet");
  });

  it("career_baseline_unavailable: passes through the pipeline's label", () => {
    const text = resolveCareerText(
      career({ status: "career_baseline_unavailable", direction_label: "career data temporarily unavailable" }),
    );
    expect(text).toBe("career data temporarily unavailable");
  });

  it("insufficient_power with reason season_thin appends the season-side detail", () => {
    const text = resolveCareerText(
      career({
        status: "insufficient_power",
        direction_label: "too few events to compare to his career",
        reason: "season_thin",
      }),
    );
    expect(text).toContain("too few events to compare to his career");
    expect(text).toContain("not enough games this season yet");
  });

  it("insufficient_power with reason career_thin appends the career-side detail", () => {
    const text = resolveCareerText(
      career({
        status: "insufficient_power",
        direction_label: "too few events to compare to his career",
        reason: "career_thin",
      }),
    );
    expect(text).toContain("not enough of this stat across his career");
  });

  it("insufficient_power with reason both appends the combined detail", () => {
    const text = resolveCareerText(
      career({ status: "insufficient_power", direction_label: "too few events to compare to his career", reason: "both" }),
    );
    expect(text).toContain("not enough games this season or across his career");
  });

  it("no_data: has no pipeline label, falls back to a plain site-level string", () => {
    const text = resolveCareerText(career({ status: "no_data", direction_label: null }));
    expect(text).toBe("not enough data to compare to his career.");
  });

  it("not_applicable: has no pipeline label, falls back to a plain site-level string", () => {
    const text = resolveCareerText(career({ status: "not_applicable", direction_label: null }));
    expect(text).toBe("no career comparison is shown for this stat.");
  });

  // Phase B/C (PWHL): the pipeline already supplies a direction_label
  // for this status (metrics/career.py), unlike no_data/not_applicable
  // -- so this passes straight through resolveCareerText's existing
  // direction_label branch, with no site-side fallback text needed.
  it("not_available_for_league: passes through the pipeline's own label (no site fallback needed)", () => {
    const text = resolveCareerText(
      career({
        status: "not_available_for_league",
        direction_label: "career comparison not available for this league yet",
      }),
    );
    expect(text).toBe("career comparison not available for this league yet");
  });
});
