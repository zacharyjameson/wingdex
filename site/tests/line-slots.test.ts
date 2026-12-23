import { describe, it, expect } from "vitest";
import { orderForwardLine, orderDefensePair } from "../src/lib/format/lineSlots.js";
import type { LinePlayerEntry } from "../src/types/teamSummary.js";

function p(player_id: number, name: string, position: string | null): LinePlayerEntry {
  return { player_id, name, position };
}

describe("orderForwardLine", () => {
  it("orders a clean NHL trio (C/L/R) as LW-C-RW regardless of input order", () => {
    const center = p(1, "A. Copp", "C");
    const left = p(2, "L. Raymond", "L");
    const right = p(3, "A. DeBrincat", "R");
    const result = orderForwardLine([center, left, right]);
    expect(result.flexible).toBe(false);
    expect(result.players).toEqual([left, center, right]);
  });

  it("orders a clean PWHL trio (C/LW/RW)", () => {
    const left = p(1, "D. Watts", "LW");
    const center = p(2, "J. Compher", "C");
    const right = p(3, "H. Knight", "RW");
    const result = orderForwardLine([right, left, center]);
    expect(result.flexible).toBe(false);
    expect(result.players).toEqual([left, center, right]);
  });

  it("flags a trio with no center as flexible, keeping original order", () => {
    const players = [p(1, "A", "L"), p(2, "B", "R"), p(3, "C", "R")];
    const result = orderForwardLine(players);
    expect(result.flexible).toBe(true);
    expect(result.players).toEqual(players);
  });

  it("flags a trio with a defenseman mixed in (the real Borgiel-shaped case) as flexible", () => {
    const players = [p(1, "A", "C"), p(2, "B", "L"), p(3, "Borgiel", "RD")];
    const result = orderForwardLine(players);
    expect(result.flexible).toBe(true);
    expect(result.players).toEqual(players);
  });

  it("flags a trio with a null position as flexible", () => {
    const players = [p(1, "A", "C"), p(2, "B", "L"), p(3, "C", null)];
    const result = orderForwardLine(players);
    expect(result.flexible).toBe(true);
  });
});

describe("orderDefensePair", () => {
  it("orders a clean PWHL pair (LD/RD) as LD-RD regardless of input order", () => {
    const left = p(1, "S. Markowski", "LD");
    const right = p(2, "C. Barnes", "RD");
    const result = orderDefensePair([right, left]);
    expect(result.flexible).toBe(false);
    expect(result.players).toEqual([left, right]);
  });

  it("does NOT flag an NHL pair (bare 'D', no handedness) as flexible -- nothing to resolve", () => {
    const players = [p(1, "M. Seider", "D"), p(2, "B. Chiarot", "D")];
    const result = orderDefensePair(players);
    expect(result.flexible).toBe(false);
    expect(result.players).toEqual(players);
  });

  it("DOES flag a PWHL pair that fails to resolve (two RDs) as flexible", () => {
    const players = [p(1, "A", "RD"), p(2, "B", "RD")];
    const result = orderDefensePair(players);
    expect(result.flexible).toBe(true);
    expect(result.players).toEqual(players);
  });
});
