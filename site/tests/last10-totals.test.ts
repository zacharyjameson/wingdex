import { describe, it, expect } from "vitest";
import {
  SKATER_TOTALS_COLUMNS,
  GOALIE_TOTALS_COLUMNS,
  SKATER_GAME_COLUMNS,
  GOALIE_GAME_COLUMNS,
  totalsColumnsFor,
  gameColumnsFor,
  formatPlusMinus,
  formatStatValue,
  lastNGamesHeading,
  last10RowLabel,
  columnLabel,
} from "../src/lib/format/last10Totals.js";
import type { Last10Window } from "../src/types/player.js";
import type { Last10TableLabels } from "../src/types/labels.js";

const COLUMNS: Last10TableLabels["columns"] = {
  games: "GP",
  goals: "G",
  assists: "A",
  points: "PTS",
  shots: "SOG",
  hits: "HIT",
  blocked_shots: "BLK",
  plus_minus: "+/-",
  pim: "PIM",
  avg_toi_seconds: "TOI",
  shots_against: "SA",
  saves: "SV",
  goals_against: "GA",
  save_pct: "SV%",
};

function window(overrides: Partial<Last10Window> = {}): Last10Window {
  return { games_count: 10, start_date: "2026-11-25", end_date: "2026-12-15", is_full_window: true, ...overrides };
}

describe("totalsColumnsFor / gameColumnsFor — role picks the right column set", () => {
  it("skater gets the skater column set", () => {
    expect(totalsColumnsFor("skater")).toBe(SKATER_TOTALS_COLUMNS);
    expect(gameColumnsFor("skater")).toBe(SKATER_GAME_COLUMNS);
  });

  it("goalie gets the goalie column set", () => {
    expect(totalsColumnsFor("goalie")).toBe(GOALIE_TOTALS_COLUMNS);
    expect(gameColumnsFor("goalie")).toBe(GOALIE_GAME_COLUMNS);
  });

  it("matches the owner's requested skater column order exactly", () => {
    expect(SKATER_TOTALS_COLUMNS).toEqual([
      "games",
      "goals",
      "assists",
      "points",
      "shots",
      "hits",
      "blocked_shots",
      "plus_minus",
      "pim",
      "avg_toi_seconds",
    ]);
  });

  it("matches the owner's requested goalie column order exactly", () => {
    expect(GOALIE_TOTALS_COLUMNS).toEqual([
      "games",
      "shots_against",
      "saves",
      "goals_against",
      "save_pct",
      "avg_toi_seconds",
    ]);
  });
});

describe("formatPlusMinus", () => {
  it("adds an explicit + sign for a positive value", () => {
    expect(formatPlusMinus(3)).toBe("+3");
  });
  it("shows zero bare, no sign", () => {
    expect(formatPlusMinus(0)).toBe("0");
  });
  it("shows a negative value with its own minus sign, no double sign", () => {
    expect(formatPlusMinus(-2)).toBe("-2");
  });
});

describe("formatStatValue", () => {
  it("renders null as an em dash, regardless of key", () => {
    expect(formatStatValue("goals", null)).toBe("—");
    expect(formatStatValue("save_pct", null)).toBe("—");
  });
  it("formats avg_toi_seconds and toi_seconds as MM:SS", () => {
    expect(formatStatValue("avg_toi_seconds", 1188.7)).toBe("19:49");
    expect(formatStatValue("toi_seconds", 1424)).toBe("23:44");
  });
  it("formats save_pct the conventional hockey way", () => {
    expect(formatStatValue("save_pct", 0.927)).toBe(".927");
  });
  it("formats plus_minus with an explicit sign", () => {
    expect(formatStatValue("plus_minus", 2)).toBe("+2");
    expect(formatStatValue("plus_minus", -1)).toBe("-1");
  });
  it("formats every other key as a plain number", () => {
    expect(formatStatValue("goals", 3)).toBe("3");
    expect(formatStatValue("games", 10)).toBe("10");
  });
});

describe("lastNGamesHeading", () => {
  it("says 'Last 10 games' once the window is full", () => {
    const heading = lastNGamesHeading(window({ is_full_window: true, games_count: 10 }), "Nov 25–Dec 15, 2026");
    expect(heading).toBe("Last 10 games (Nov 25–Dec 15, 2026)");
  });

  it("says the honest N below a full window, never implying 10", () => {
    const heading = lastNGamesHeading(window({ is_full_window: false, games_count: 3 }), "Nov 1–Nov 5, 2026");
    expect(heading).toBe("3 games (Nov 1–Nov 5, 2026)");
  });

  it("uses singular 'game' for exactly one game", () => {
    const heading = lastNGamesHeading(window({ is_full_window: false, games_count: 1 }), "Dec 12, 2026");
    expect(heading).toBe("1 game (Dec 12, 2026)");
  });

  it("says plainly when there's no window at all (zero games, null date range)", () => {
    const heading = lastNGamesHeading(
      window({ is_full_window: false, games_count: 0, start_date: null, end_date: null }),
      null,
    );
    expect(heading).toBe("0 games (no games with this team yet this season)");
  });
});

describe("last10RowLabel", () => {
  it("uses the configured 'Last 10' label once the window is full", () => {
    expect(last10RowLabel(window({ is_full_window: true, games_count: 10 }), "Last 10")).toBe("Last 10");
  });

  it("overrides with the honest 'Last N' below a full window, never claiming 10", () => {
    expect(last10RowLabel(window({ is_full_window: false, games_count: 3 }), "Last 10")).toBe("Last 3 games");
  });

  it("uses singular 'game' for exactly one game", () => {
    expect(last10RowLabel(window({ is_full_window: false, games_count: 1 }), "Last 10")).toBe("Last 1 game");
  });
});

describe("columnLabel", () => {
  it("looks up an ordinary column directly", () => {
    expect(columnLabel("goals", COLUMNS)).toBe("G");
    expect(columnLabel("save_pct", COLUMNS)).toBe("SV%");
  });

  it("maps the game-table's toi_seconds onto avg_toi_seconds's label (same concept, shared text)", () => {
    expect(columnLabel("toi_seconds", COLUMNS)).toBe(COLUMNS.avg_toi_seconds);
  });
});
