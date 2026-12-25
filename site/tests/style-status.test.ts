import { describe, it, expect } from "vitest";
import { resolveStyle } from "../src/lib/format/style.js";
import { loadLabels, _resetLabelsCacheForTests } from "../src/lib/data/loadLabels.js";
import type { StyleEntry } from "../src/types/player.js";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SAMPLE_DATA = path.resolve(fileURLToPath(new URL("../sample-data/", import.meta.url)));

function style(overrides: Partial<StyleEntry>): StyleEntry {
  return {
    status: "ok",
    archetype: null,
    label: null,
    axes: { offense: 0, shots: 0, hits: 0, blocks: 0 },
    toi_percentile: 0,
    relative_plus_minus_per_60: null,
    ...overrides,
  };
}

// Every style.status value in player_metrics.schema.json's style_entry
// must resolve to honest, non-empty text -- never a blank reader-facing
// gap. Style describes WHAT KIND of game a skater plays, never how
// good he is at it.
describe("resolveStyle — one honest string per style.status", () => {
  const originalDataDir = process.env.WINGDEX_DATA_DIR;
  process.env.WINGDEX_DATA_DIR = SAMPLE_DATA;
  _resetLabelsCacheForTests();
  const labels = loadLabels("nhl");
  process.env.WINGDEX_DATA_DIR = originalDataDir;

  it("ok with an archetype resolves to the labels.json entry for that archetype", () => {
    const resolved = resolveStyle(style({ status: "ok", archetype: "offensive_menace", label: "Offensive menace" }), labels);
    expect(resolved.active).toBe(true);
    expect(resolved.label).toBe("Offensive menace");
    expect(resolved.description).toBeTruthy();
  });

  it("not_applicable (goalies): a plain, honest reason, not a blank style", () => {
    const resolved = resolveStyle(style({ status: "not_applicable" }), labels);
    expect(resolved.active).toBe(false);
    expect(resolved.label).toBe("style is not shown for goalies");
  });

  // Phase B/C: style is computed from per-60 rates, gated on
  // capabilities.style (false for a league with no per-60 stats; true
  // for PWHL as of Phase C gameshifts) -- see metrics/style.py's
  // style_supported. Distinct from every other fallback here, which
  // all mean "evaluated, but not enough signal."
  it("not_available_for_league: says so, not enough-signal text", () => {
    const resolved = resolveStyle(style({ status: "not_available_for_league" }), labels);
    expect(resolved.active).toBe(false);
    expect(resolved.label).toBe("not available for this league yet (no per-game ice-time data)");
  });
});
