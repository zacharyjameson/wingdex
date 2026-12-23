import { describe, it, expect } from "vitest";
import {
  findTopMate,
  formatShotSharePct,
  shiftLengthComparisonPhrase,
  withWithoutHeading,
} from "../src/lib/format/impactGrid.js";
import type { LinemateEntry, WithWithoutTopLinemate } from "../src/types/player.js";

const SHIFT_LENGTH_WORDS = {
  shift_length_longer_word: "longer than",
  shift_length_shorter_word: "shorter than",
  shift_length_typical_word: "about the same as",
};

describe("formatShotSharePct", () => {
  it("rounds a fraction to a whole-number percent", () => {
    expect(formatShotSharePct(0.378)).toBe("38");
    expect(formatShotSharePct(0.5)).toBe("50");
  });

  it("renders an em dash, not a misleading 0%, when there were zero attempts", () => {
    expect(formatShotSharePct(null)).toBe("—");
  });
});

describe("shiftLengthComparisonPhrase", () => {
  it("picks the right phrase per label, each reading naturally before 'his group's'", () => {
    expect(shiftLengthComparisonPhrase("longer", SHIFT_LENGTH_WORDS)).toBe("longer than");
    expect(shiftLengthComparisonPhrase("shorter", SHIFT_LENGTH_WORDS)).toBe("shorter than");
    expect(shiftLengthComparisonPhrase("typical", SHIFT_LENGTH_WORDS)).toBe("about the same as");
    // null label (insufficient_data status) falls back to the typical
    // phrase rather than throwing -- callers only render this cell at
    // all when status is "ok" (label is never actually null then), but
    // the helper itself must not crash either way.
    expect(shiftLengthComparisonPhrase(null, SHIFT_LENGTH_WORDS)).toBe("about the same as");
  });
});

describe("withWithoutHeading", () => {
  const template = "With vs. without {mate_name}";

  it("fills in the mate's name when present", () => {
    expect(withWithoutHeading("M. Seider (D)", template)).toBe("With vs. without M. Seider (D)");
  });

  it("drops the placeholder and its leading space when there's no mate", () => {
    expect(withWithoutHeading(null, template)).toBe("With vs. without");
  });
});

describe("findTopMate", () => {
  const topLinemates: LinemateEntry[] = [
    { player_id: 1, shared_seconds: 600, share_of_own_time: 0.5, name: "A", position: "C" },
    { player_id: 2, shared_seconds: 300, share_of_own_time: 0.25, name: "B", position: "L" },
  ];

  function withoutBlock(matePlayerId: number | null): WithWithoutTopLinemate {
    return {
      status: matePlayerId === null ? "not_applicable" : "ok",
      games_used: 1,
      mate_player_id: matePlayerId,
      confidence_tier: null,
      with_mate: null,
      without_mate: null,
    };
  }

  it("resolves the mate's own LinemateEntry by id", () => {
    expect(findTopMate(withoutBlock(2), topLinemates)).toEqual(topLinemates[1]);
  });

  it("returns null when there's no mate at all", () => {
    expect(findTopMate(withoutBlock(null), topLinemates)).toBeNull();
  });

  it("returns null (defensively) if the id isn't actually in top_linemates_5v5", () => {
    expect(findTopMate(withoutBlock(999), topLinemates)).toBeNull();
  });
});
