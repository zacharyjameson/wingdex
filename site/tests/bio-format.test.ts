import { describe, it, expect } from "vitest";
import { formatBioLine } from "../src/lib/format/bio.js";

describe("formatBioLine", () => {
  it("joins all three pieces for a skater with full bio", () => {
    expect(formatBioLine(73, 200, "L", "skater")).toBe("6'1\" \u2013 200 lb \u2013 Shoots L");
  });

  it("uses Catches instead of Shoots for a goalie", () => {
    expect(formatBioLine(75, 209, "L", "goalie")).toBe("6'3\" \u2013 209 lb \u2013 Catches L");
  });

  it("omits whichever piece is missing", () => {
    expect(formatBioLine(null, 200, "L", "skater")).toBe("200 lb \u2013 Shoots L");
    expect(formatBioLine(73, null, "L", "skater")).toBe("6'1\" \u2013 Shoots L");
    expect(formatBioLine(73, 200, null, "skater")).toBe("6'1\" \u2013 200 lb");
  });

  it("returns null (render nothing) when all three are missing", () => {
    expect(formatBioLine(null, null, null, "skater")).toBeNull();
  });

  it("handles an exact-foot height with no leftover inches", () => {
    expect(formatBioLine(72, null, null, "skater")).toBe("6'0\"");
  });
});
