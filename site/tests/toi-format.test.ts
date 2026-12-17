import { describe, it, expect } from "vitest";
import { formatToiPerGame, formatSavePct } from "../src/lib/format/toi.js";

describe("formatToiPerGame", () => {
  it("formats seconds as MM:SS", () => {
    expect(formatToiPerGame(1191.875)).toBe("19:52"); // 19*60+52=1192, rounds up
    expect(formatToiPerGame(1200)).toBe("20:00");
  });

  it("pads single-digit seconds", () => {
    expect(formatToiPerGame(65)).toBe("1:05");
  });
});

describe("formatSavePct", () => {
  it("drops the leading zero, keeps three digits", () => {
    expect(formatSavePct(0.89373)).toBe(".894");
    expect(formatSavePct(0.9)).toBe(".900");
  });
});
