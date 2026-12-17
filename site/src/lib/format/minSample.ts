import type { MinSample } from "../../types/player.js";

// Teaching note (shown on the player page when meets_min_sample is
// false): a handful of games is too small a sample to rank a per-60 rate
// stat reliably -- a lucky bounce in 20 minutes of ice time would swing
// the number as much as a whole game's worth of play. Below a fixed
// exposure floor (ice time for skaters, shots faced for goalies -- see
// config/leagues.json's min_sample), every rankable stat on this page
// shows "limited sample" instead of a percentile, rather than a
// precise-looking number built on too little data.
const METRIC_LABELS: Record<string, string> = {
  skater_toi_seconds: "minutes of ice time",
  goalie_shots_against: "shots faced",
};

function secondsOrCountToDisplay(metric: string, value: number): number {
  return metric === "skater_toi_seconds" ? Math.round(value / 60) : value;
}

export function describeMinSample(minSample: MinSample): string {
  const unit = METRIC_LABELS[minSample.metric] ?? minSample.metric;
  const actual = secondsOrCountToDisplay(minSample.metric, minSample.actual);
  if (minSample.threshold === null) {
    return `${actual} ${unit} so far this season.`;
  }
  const threshold = secondsOrCountToDisplay(minSample.metric, minSample.threshold);
  return `${actual} of ${threshold} ${unit} needed this season.`;
}
