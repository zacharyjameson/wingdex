import { describe, it, expect } from "vitest";
import {
  activePointStreakDisplayValue,
  activePointStreakSecondaryNote,
  describeCurrentPointlessStreak,
  describeCurrentPointStreak,
  describeLongestPointStreak,
  hasStreaksToShow,
} from "../src/lib/format/streaks.js";
import type {
  CurrentPointlessStreak,
  CurrentPointStreak,
  LongestPointStreak,
  Streaks,
} from "../src/types/player.js";
import type { ActivePointStreakEntry } from "../src/types/teamSummary.js";

// Phase A, point streaks. The hand-summed real example this was built
// against (see pipeline/tests/test_streaks.py and the owner's own
// check): a 4-game stretch, goals=3/assists=3/points=6.
describe("describeCurrentPointStreak", () => {
  it("a real active streak names games, G/A/P, and the start date", () => {
    const streak: CurrentPointStreak = {
      games: 4,
      goals: 3,
      assists: 3,
      points: 6,
      start_date: "2026-11-05",
    };
    expect(describeCurrentPointStreak(streak, "nhl")).toBe("4 games: 3 G, 3 A (6 pts), since Nov 5, 2026.");
  });

  it("singular 'game' for a 1-game streak", () => {
    const streak: CurrentPointStreak = {
      games: 1,
      goals: 1,
      assists: 0,
      points: 1,
      start_date: "2026-12-12",
    };
    expect(describeCurrentPointStreak(streak, "nhl")).toContain("1 game:");
  });

  it("zero games (his last game had no point) is stated plainly, not as '0 games'", () => {
    const streak: CurrentPointStreak = { games: 0, goals: 0, assists: 0, points: 0, start_date: null };
    expect(describeCurrentPointStreak(streak, "nhl")).toBe(
      "No active point streak -- his last game with this team had no point.",
    );
  });

  // Pronoun fix (2026-12-23): the PWHL (Detroit Clutch) is a women's
  // league -- this sentence must say "her", never "his".
  it("the PWHL gets 'her', never 'his' (zero games)", () => {
    const streak: CurrentPointStreak = { games: 0, goals: 0, assists: 0, points: 0, start_date: null };
    expect(describeCurrentPointStreak(streak, "pwhl")).toBe(
      "No active point streak -- her last game with this team had no point.",
    );
  });
});

describe("describeLongestPointStreak", () => {
  it("a multi-game season-long streak renders a date range", () => {
    const streak: LongestPointStreak = { games: 7, start_date: "2026-11-01", end_date: "2026-11-14" };
    expect(describeLongestPointStreak(streak)).toBe("7 games, Nov 1, 2026–Nov 14, 2026.");
  });

  it("a single-game longest streak collapses to one date", () => {
    const streak: LongestPointStreak = { games: 1, start_date: "2026-12-12", end_date: "2026-12-12" };
    expect(describeLongestPointStreak(streak)).toBe("1 game, Dec 12, 2026.");
  });

  it("zero games (no streak yet this season) is stated plainly", () => {
    const streak: LongestPointStreak = { games: 0, start_date: null, end_date: null };
    expect(describeLongestPointStreak(streak)).toBe("No point streak yet this season.");
  });
});

describe("describeCurrentPointlessStreak", () => {
  it("null (no text to show) when he is not currently pointless", () => {
    const streak: CurrentPointlessStreak = { games: 0 };
    expect(describeCurrentPointlessStreak(streak)).toBeNull();
  });

  it("names the stretch plainly when he is currently pointless", () => {
    const streak: CurrentPointlessStreak = { games: 3 };
    expect(describeCurrentPointlessStreak(streak)).toBe("Currently on a 3-game stretch without a point.");
  });
});

describe("hasStreaksToShow", () => {
  it("true for a skater (status ok)", () => {
    const streaks: Streaks = {
      status: "ok",
      current_point_streak: { games: 0, goals: 0, assists: 0, points: 0, start_date: null },
      longest_point_streak: { games: 0, start_date: null, end_date: null },
      current_pointless_streak: { games: 0 },
    };
    expect(hasStreaksToShow(streaks)).toBe(true);
  });

  it("false for a goalie (status not_applicable)", () => {
    const streaks: Streaks = {
      status: "not_applicable",
      current_point_streak: null,
      longest_point_streak: null,
      current_pointless_streak: null,
    };
    expect(hasStreaksToShow(streaks)).toBe(false);
  });
});

describe("home page 'Active point streaks' row formatting", () => {
  const entry: ActivePointStreakEntry = {
    player_id: 1,
    name: "Jane Example",
    position: "L",
    games: 7,
    goals: 5,
    assists: 6,
    points: 11,
    start_date: "2026-11-05",
  };

  it("displayValue is the game count with a trailing comma, for the 'X games, Y G Z A (N pts)' sentence", () => {
    expect(activePointStreakDisplayValue(entry)).toBe("7 games,");
  });

  it("secondaryNote is the G/A/P breakdown", () => {
    expect(activePointStreakSecondaryNote(entry)).toBe("5 G 6 A (11 pts)");
  });

  it("the two pieces concatenate to the brief's exact example row", () => {
    const row = `${activePointStreakDisplayValue(entry)} ${activePointStreakSecondaryNote(entry)}`;
    expect(row).toBe("7 games, 5 G 6 A (11 pts)");
  });
});
