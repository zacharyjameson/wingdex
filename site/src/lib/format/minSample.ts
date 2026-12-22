import type { MinSample } from "../../types/player.js";
import { countWithUnit, pluralize } from "./pluralize.js";

// Teaching note (shown on the player page when meets_min_sample is
// false): a handful of games is too small a sample to rank a per-60 rate
// stat reliably -- a lucky bounce in 20 minutes of ice time would swing
// the number as much as a whole game's worth of play. Below a fixed
// exposure floor (ice time for skaters, shots faced for goalies -- see
// config/leagues.json's min_sample), every rankable stat on this page
// shows "limited sample" instead of a percentile, rather than a
// precise-looking number built on too little data.
// Each entry is [singular, plural] -- "1 game played", never "1 games
// played".
const METRIC_LABELS: Record<string, [string, string]> = {
  skater_toi_seconds: ["minute of ice time", "minutes of ice time"],
  goalie_shots_against: ["shot faced", "shots faced"],
  // PWHL (Phase B): no per-game skater ice time exists to gate on (see
  // config/leagues.json's pwhl.min_sample.skater_toi_seconds, always
  // null for this league) -- skaters are qualified on games played with
  // this team instead. See docs/DATA-SOURCES.md 2.9.5.
  skater_games_played: ["game played", "games played"],
};

function secondsOrCountToDisplay(metric: string, value: number): number {
  return metric === "skater_toi_seconds" ? Math.round(value / 60) : value;
}

export function describeMinSample(minSample: MinSample): string {
  const [singular, plural] = METRIC_LABELS[minSample.metric] ?? [minSample.metric, minSample.metric];
  const actual = secondsOrCountToDisplay(minSample.metric, minSample.actual);
  if (minSample.threshold === null) {
    return `${countWithUnit(actual, singular, plural)} so far this season.`;
  }
  const threshold = secondsOrCountToDisplay(minSample.metric, minSample.threshold);
  // "X of Y unit[s]" pluralizes off the denominator (Y) -- "1 of 10
  // games needed" is the natural English fraction phrasing regardless
  // of the numerator, same as "1 of 1 game needed" stays singular.
  return `${actual} of ${threshold} ${pluralize(threshold, singular, plural)} needed this season.`;
}
