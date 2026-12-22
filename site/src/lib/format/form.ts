import type { FormEntry } from "../../types/player.js";
import type { LabelsDoc } from "../../types/labels.js";

// A form tag ("On fire" / "Ice cold") is a STRONGER, narrower claim than
// either the percentile or the trend alone: it requires BOTH a top/bottom
// percentile among position peers AND a noise-cleared directional move
// from a baseline (last10 scope: from this player's own season rate;
// season scope: from his own career rate). The two scopes are genuinely
// independent and are allowed to disagree -- a player can be "on fire"
// this season (a career year) while "ice cold" the last 10 games (a
// recent cold stretch off that career year). See docs/METRICS.md "Form tags".
//
// Every FormEntry's `label` field already carries the short display text
// when tag is non-null (resolved by the pipeline from config/labels.json).
// This function's job is the common case the schema deliberately allows:
// `status: "ok"` with `tag: null` -- evaluated, but didn't clear the
// hot/cold bar, i.e. unremarkable form -- plus a plain fallback for every
// non-ok status, reusing the SAME wording this site already uses for
// trend/career (see format/trend.ts, format/career.ts) so a reader sees
// one consistent vocabulary across the page instead of three slightly
// different phrasings for "not enough data."
const STATUS_FALLBACK: Record<string, string> = {
  insufficient_games: "not enough games yet to call",
  insufficient_power: "too few events to call",
  insufficient_window_toi: "not enough ice time in this stretch to call",
  limited_sample: "not enough ice time this season to call",
  no_prior_seasons: "no prior seasons to compare to",
  not_enough_career_data: "not enough career data yet",
  career_baseline_unavailable: "career data temporarily unavailable",
  no_data: "not enough data",
  not_applicable: "not tracked for this stat",
};

// `not_available_for_league` is reached two different ways (see
// config/leagues.json's capabilities.rate_form/.career, split in Phase
// C): a last10-scope form tag needs rate_form (per-game ice time --
// PWHL has this now, via gameshifts); a season-scope one needs career
// (a career-history endpoint -- PWHL still doesn't have one). The old
// single fallback string ("no ice-time data") was simply wrong for a
// league with rate_form=true but career=false, which is exactly PWHL's
// situation today -- these two scope-specific messages replace it so
// the displayed reason always matches the actual gap.
const NOT_AVAILABLE_FALLBACK: Record<"last10" | "season", string> = {
  last10: "not available for this league yet (no per-game ice-time data)",
  season: "career comparison not available (no prior seasons tracked for this league yet)",
};

export interface ResolvedFormChip {
  /** True only when there's an active on_fire/ice_cold tag to show as a chip. */
  active: boolean;
  /** Chip text when active, else a plain-language reason. Always non-empty. */
  text: string;
  /** Long-form "why" text, resolved from labels.json, only present when active. */
  description: string | null;
}

/** Phase A, point streaks: when an on_fire tag's `basis` is "streak" or
 * "both" (metrics/form.py/streaks.py), the "why" text should say so
 * concretely -- e.g. "On fire: 7-game point streak" -- rather than only
 * the generic labels.json description. `currentPointStreakGames` is the
 * player's own PlayerDoc.streaks.current_point_streak.games (pass null
 * for a goalie, or when not known/relevant -- the suffix is simply
 * omitted). Only ever applies at last10 scope (season form entries
 * never carry a streak basis).
 */
function streakWhySuffix(form: FormEntry, currentPointStreakGames: number | null): string {
  if (form.tag !== "on_fire") return "";
  if (form.basis !== "streak" && form.basis !== "both") return "";
  if (!currentPointStreakGames) return "";
  return ` Also reflects an active ${currentPointStreakGames}-game point streak.`;
}

export function resolveFormChip(
  form: FormEntry,
  scope: "last10" | "season",
  labels: LabelsDoc,
  currentPointStreakGames: number | null = null,
): ResolvedFormChip {
  if (form.tag) {
    const tagText = labels.form[scope][form.tag];
    const description = `${tagText.description}${streakWhySuffix(form, currentPointStreakGames)}`;
    return { active: true, text: form.label ?? tagText.label, description };
  }
  if (form.status === "ok") {
    return { active: false, text: "no notable hot or cold form right now", description: null };
  }
  if (form.status === "not_available_for_league") {
    return { active: false, text: NOT_AVAILABLE_FALLBACK[scope], description: null };
  }
  return { active: false, text: STATUS_FALLBACK[form.status] ?? "form unavailable", description: null };
}
