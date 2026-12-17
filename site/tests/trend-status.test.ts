import { describe, it, expect } from "vitest";
import { resolveTrendText } from "../src/lib/format/trend.js";
import type { TrendEntry } from "../src/types/player.js";

function trend(overrides: Partial<TrendEntry>): TrendEntry {
  return {
    rolling_value: null,
    season_with_team_value: null,
    rolling_games_count: 0,
    status: "ok",
    direction: null,
    direction_label: null,
    ...overrides,
  };
}

describe("resolveTrendText — one honest string per trend.status", () => {
  it("ok: passes through the pipeline's own direction_label", () => {
    expect(resolveTrendText(trend({ status: "ok", direction: "up", direction_label: "trending up" }))).toBe(
      "trending up",
    );
  });

  it("insufficient_games: passes through 'not enough games yet'", () => {
    expect(
      resolveTrendText(trend({ status: "insufficient_games", direction_label: "not enough games yet" })),
    ).toBe("not enough games yet");
  });

  it("insufficient_power: passes through 'too few events to call a trend'", () => {
    expect(
      resolveTrendText(trend({ status: "insufficient_power", direction_label: "too few events to call a trend" })),
    ).toBe("too few events to call a trend");
  });

  it("no_data: has no pipeline label, falls back to a plain site-level string", () => {
    expect(resolveTrendText(trend({ status: "no_data", direction_label: null }))).toBe(
      "not enough data to show a trend.",
    );
  });

  it("not_applicable: has no pipeline label, falls back to a plain site-level string", () => {
    expect(resolveTrendText(trend({ status: "not_applicable", direction_label: null }))).toBe(
      "no trend is shown for this stat.",
    );
  });
});
