import { describe, it, expect } from "vitest";
import { rankTier, rankTierLabel } from "../src/lib/format/rankTier.js";

describe("rankTier", () => {
  it("puts the top third of a 32-team league in the top tier", () => {
    expect(rankTier(1, 32)).toBe("top");
    expect(rankTier(10, 32)).toBe("top");
    expect(rankTier(11, 32)).toBe("middle");
  });

  it("puts the bottom third of a 32-team league in the bottom tier", () => {
    // 2*32/3 ≈ 21.33 -- rank 21 is still "middle" (not > the boundary),
    // rank 22 crosses it into "bottom".
    expect(rankTier(21, 32)).toBe("middle");
    expect(rankTier(22, 32)).toBe("bottom");
    expect(rankTier(32, 32)).toBe("bottom");
  });

  it("handles a small league (PWHL, 12 teams) the same way", () => {
    expect(rankTier(1, 12)).toBe("top");
    expect(rankTier(4, 12)).toBe("top");
    expect(rankTier(5, 12)).toBe("middle");
    expect(rankTier(8, 12)).toBe("middle");
    expect(rankTier(9, 12)).toBe("bottom");
    expect(rankTier(12, 12)).toBe("bottom");
  });

  it("never divides by zero on a degenerate pool", () => {
    expect(rankTier(1, 0)).toBe("middle");
  });

  it("every tier has its own real text label, never just a color", () => {
    expect(rankTierLabel("top")).toMatch(/top/i);
    expect(rankTierLabel("middle")).toMatch(/middle/i);
    expect(rankTierLabel("bottom")).toMatch(/bottom/i);
  });
});
