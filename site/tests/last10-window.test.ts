import { describe, it, expect } from "vitest";
import { describeLast10Window, formatWindowDateRange } from "../src/lib/format/last10Window.js";
import type { Last10Window } from "../src/types/player.js";

function window(overrides: Partial<Last10Window>): Last10Window {
  return { games_count: 0, start_date: null, end_date: null, is_full_window: false, ...overrides };
}

// Real case this was built for (owner's Raymond last-10 investigation,
// 2026-12-17): the site must say explicitly how many games are in the
// window, never silently imply a full 10-game look.
describe("describeLast10Window", () => {
  it("single-game window: same start/end date, explicit count, flags not-full", () => {
    const text = describeLast10Window(
      window({ games_count: 1, start_date: "2026-12-12", end_date: "2026-12-12", is_full_window: false }),
    );
    expect(text).toContain("1 game in window");
    expect(text).toContain("Dec 12, 2026");
    expect(text).toContain("not yet a full 10-game look");
  });

  it("a real multi-game range renders both dates", () => {
    const text = describeLast10Window(
      window({ games_count: 10, start_date: "2026-11-02", end_date: "2026-12-12", is_full_window: true }),
    );
    expect(text).toBe("10 games in window, Nov 2, 2026–Dec 12, 2026.");
    expect(text).not.toContain("not yet a full 10-game look");
  });

  it("zero games (no games with this team yet) is stated plainly", () => {
    const text = describeLast10Window(window({ games_count: 0, start_date: null, end_date: null }));
    expect(text).toBe("0 games in window (no games with this team yet this season).");
  });
});

describe("formatWindowDateRange", () => {
  it("returns null when there is no window at all", () => {
    expect(formatWindowDateRange(window({}))).toBeNull();
  });

  it("collapses to a single date when start and end are the same day", () => {
    expect(
      formatWindowDateRange(window({ start_date: "2026-12-12", end_date: "2026-12-12" })),
    ).toBe("Dec 12, 2026");
  });
});
