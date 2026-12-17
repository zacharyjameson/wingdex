import type { TrendEntry } from "../../types/player.js";

// Teaching note (shown the first time a reader hits a trend, via the
// player page's own copy, not duplicated here): a "trend" compares a
// player's last 10 games against his own season rate. A small sample
// bounces around by chance alone, the same way 10 coin flips don't always
// land 5-5 even with a fair coin -- so this label is only ever "up" or
// "down" when the gap is big enough to clear a statistical noise
// threshold, never from a raw eyeball of the two numbers.
//
// Every TrendEntry already carries a plain-language direction_label from
// the pipeline (pipeline/wingdex_pipeline/metrics/trend.py's
// DIRECTION_LABELS / NOT_ENOUGH_GAMES_LABEL) for every status except
// `no_data` and `not_applicable`, which the pipeline leaves null on
// purpose (nothing meaningful to say). This function's only job is to
// supply a fallback for those two, and to format the status plainly if
// the author never got a label (defensive -- should never happen for a
// schema-valid doc, but malformed data must never crash a page build).
export function resolveTrendText(trend: TrendEntry): string {
  if (trend.direction_label) return trend.direction_label;
  switch (trend.status) {
    case "not_applicable":
      return "no trend is shown for this stat.";
    case "no_data":
      return "not enough data to show a trend.";
    default:
      return "trend unavailable.";
  }
}
