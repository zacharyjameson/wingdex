import type { CareerEntry } from "../../types/player.js";
import type { League } from "../paths.js";
import { resolvePronouns } from "./pronouns.js";

// Teaching note (also shown on the player page itself): this compares this
// season's rate against the player's own ratio-of-sums rate across every
// PRIOR completed season -- a different question from the rolling trend
// ("is this season unusual for him, over his whole career" vs. "has he
// moved recently relative to his own season so far"). It is not
// age-adjusted or era-adjusted (see docs/METRICS.md's "Known limitations"
// note under "Season vs. career baseline").
//
// Every CareerEntry already carries a plain-language direction_label for
// every status except `no_data` and `not_applicable` (see
// metrics/career.py's classify_career_direction -- same pattern as
// trend.py). This function supplies the fallback for those two, and
// appends the `reason` detail when status is insufficient_power, since
// the pipeline keeps that as a separate structured field rather than
// baking it into the label text.
//
// `{his}` tokens below are resolved by `league` (pronoun fix, 2026-12-23) --
// see lib/format/pronouns.ts.
const REASON_SUFFIX: Record<string, string> = {
  season_thin: " (not enough games this season yet to tell)",
  career_thin: " (not enough of this stat across {his} career to tell)",
  both: " (not enough games this season or across {his} career to tell)",
};

export function resolveCareerText(career: CareerEntry, league: League): string {
  let text: string;
  if (career.direction_label) {
    text = career.direction_label;
  } else {
    switch (career.status) {
      case "not_applicable":
        text = "no career comparison is shown for this stat.";
        break;
      case "no_data":
        text = "not enough data to compare to {his} career.";
        break;
      default:
        text = "career comparison unavailable.";
    }
  }
  if (career.status === "insufficient_power" && career.reason) {
    text += REASON_SUFFIX[career.reason] ?? "";
  }
  return resolvePronouns(text, league);
}
