import { describe, it, expect } from "vitest";
import { positionLabel } from "../src/lib/format/position.js";
import type { PositionLabels } from "../src/types/labels.js";

const labels = {
  positions: { C: "C", L: "LW", R: "RW", D: "D", G: "G" } satisfies PositionLabels,
};

describe("positionLabel", () => {
  it("expands wingers to LW/RW", () => {
    expect(positionLabel("L", labels)).toBe("LW");
    expect(positionLabel("R", labels)).toBe("RW");
  });

  it("passes center/defense/goalie through unchanged", () => {
    expect(positionLabel("C", labels)).toBe("C");
    expect(positionLabel("D", labels)).toBe("D");
    expect(positionLabel("G", labels)).toBe("G");
  });

  it("falls back to the raw code for an unrecognized value, never throws", () => {
    expect(positionLabel("LD", labels)).toBe("LD");
  });
});
