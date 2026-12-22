import { describe, it, expect } from "vitest";
import { describeMinSample } from "../src/lib/format/minSample.js";

describe("describeMinSample", () => {
  it("skater_toi_seconds: converts to minutes", () => {
    expect(describeMinSample({ metric: "skater_toi_seconds", threshold: 9000, actual: 3000 })).toBe(
      "50 of 150 minutes of ice time needed this season.",
    );
  });

  it("goalie_shots_against: shown as a plain count", () => {
    expect(describeMinSample({ metric: "goalie_shots_against", threshold: 250, actual: 80 })).toBe(
      "80 of 250 shots faced needed this season.",
    );
  });

  it("skater_games_played (PWHL, Phase B/C): plain language, not the raw metric key", () => {
    expect(describeMinSample({ metric: "skater_games_played", threshold: 3, actual: 1 })).toBe(
      "1 of 3 games played needed this season.",
    );
  });

  it("a null threshold (no floor configured) still reads in plain language", () => {
    expect(describeMinSample({ metric: "skater_games_played", threshold: null, actual: 2 })).toBe(
      "2 games played so far this season.",
    );
  });

  it("singular count, singular threshold: never '1 games played'", () => {
    expect(describeMinSample({ metric: "skater_games_played", threshold: 1, actual: 1 })).toBe(
      "1 of 1 game played needed this season.",
    );
  });

  it("a null threshold with a singular actual count stays singular too", () => {
    expect(describeMinSample({ metric: "skater_games_played", threshold: null, actual: 1 })).toBe(
      "1 game played so far this season.",
    );
  });

  it("an unrecognized metric falls back to the raw key rather than crashing", () => {
    expect(describeMinSample({ metric: "some_future_metric", threshold: 5, actual: 2 })).toBe(
      "2 of 5 some_future_metric needed this season.",
    );
  });
});
