import { describe, it, expect } from "vitest";
import { playerInitials } from "../src/lib/format/playerInitials.js";

describe("playerInitials", () => {
  it("takes the first letter of the first and last name tokens", () => {
    expect(playerInitials("Lucas Raymond")).toBe("LR");
    expect(playerInitials("Hilary Knight")).toBe("HK");
  });

  it("uses the first and LAST token with a middle name/suffix", () => {
    expect(playerInitials("Nina Jobst-Smith")).toBe("NJ");
  });

  it("uppercases regardless of input casing", () => {
    expect(playerInitials("lucas raymond")).toBe("LR");
  });

  it("falls back to one letter for a single-token name", () => {
    expect(playerInitials("Prospect")).toBe("P");
  });

  it("returns an empty string for an empty/blank name (defensive only)", () => {
    expect(playerInitials("")).toBe("");
    expect(playerInitials("   ")).toBe("");
  });

  it("handles an apostrophe in the last name", () => {
    expect(playerInitials("MK O'Brien")).toBe("MO");
  });
});
