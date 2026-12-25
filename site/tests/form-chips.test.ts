import { describe, it, expect } from "vitest";
import { resolveFormChip } from "../src/lib/format/form.js";
import { loadLabels, _resetLabelsCacheForTests } from "../src/lib/data/loadLabels.js";
import type { FormEntry } from "../src/types/player.js";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SAMPLE_DATA = path.resolve(fileURLToPath(new URL("../sample-data/", import.meta.url)));

function form(overrides: Partial<FormEntry>): FormEntry {
  return { status: "ok", tag: null, label: null, basis: null, ...overrides };
}

describe("resolveFormChip — the two scopes are independent and may disagree", () => {
  const originalDataDir = process.env.WINGDEX_DATA_DIR;
  process.env.WINGDEX_DATA_DIR = SAMPLE_DATA;
  _resetLabelsCacheForTests();
  const labels = loadLabels("nhl");
  process.env.WINGDEX_DATA_DIR = originalDataDir;

  it("a real on_fire tag resolves to the labels.json text for that scope", () => {
    // The stored label carries no window number ("On fire", not "On fire
    // (last 10)") -- the site appends its own league-correct window size
    // separately (see FormChip.astro's scopeLabel), since a label baked
    // into config/labels.json can't know which league it's being shown
    // for (10 games for the NHL, 3 for the PWHL).
    const chip = resolveFormChip(form({ tag: "on_fire", label: "On fire" }), "last10", labels);
    expect(chip.active).toBe(true);
    expect(chip.text).toBe("On fire");
    expect(chip.description).toContain("recent games");
  });

  it("a real ice_cold tag at season scope resolves to 'Cold season', independently of last10", () => {
    const chip = resolveFormChip(form({ tag: "ice_cold", label: "Cold season" }), "season", labels);
    expect(chip.active).toBe(true);
    expect(chip.text).toBe("Cold season");
  });

  it("last10 on_fire + season ice_cold can be resolved side by side without one affecting the other", () => {
    const last10 = resolveFormChip(form({ tag: "on_fire", label: "On fire" }), "last10", labels);
    const season = resolveFormChip(form({ tag: "ice_cold", label: "Cold season" }), "season", labels);
    expect(last10.active).toBe(true);
    expect(season.active).toBe(true);
    expect(last10.text).not.toBe(season.text);
  });

  it("status ok with no tag is a neutral, non-empty 'no notable form' state", () => {
    const chip = resolveFormChip(form({ status: "ok", tag: null }), "last10", labels);
    expect(chip.active).toBe(false);
    expect(chip.text).toBe("no notable hot or cold form right now");
  });

  it("a non-ok status with no tag falls back to a plain reason, not a blank chip", () => {
    const chip = resolveFormChip(form({ status: "insufficient_games", tag: null }), "last10", labels);
    expect(chip.active).toBe(false);
    expect(chip.text).toBe("not enough games yet to call");
  });

  it("career_baseline_unavailable passes through at season scope with no tag", () => {
    const chip = resolveFormChip(form({ status: "career_baseline_unavailable", tag: null }), "season", labels);
    expect(chip.active).toBe(false);
    expect(chip.text).toBe("career data temporarily unavailable");
  });

  // Phase B/C (PWHL): the rate-based path to a form tag (capabilities.
  // rate_form) or season-vs-career comparison (capabilities.career)
  // doesn't exist at all for a league without that capability -- see
  // metrics/form.py's rate_form_supported/career_supported. Distinct
  // from every other status here, which all mean "evaluated, but
  // didn't clear a bar."
  it("not_available_for_league at last10 scope falls back to an honest, scope-specific reason, not a blank chip", () => {
    const chip = resolveFormChip(form({ status: "not_available_for_league", tag: null }), "last10", labels);
    expect(chip.active).toBe(false);
    expect(chip.text).toBe("not available for this league yet (no per-game ice-time data)");
  });

  it("not_available_for_league at season scope names the career comparison specifically, not ice time", () => {
    const chip = resolveFormChip(form({ status: "not_available_for_league", tag: null }), "season", labels);
    expect(chip.active).toBe(false);
    expect(chip.text).toBe("career comparison not available (no prior seasons tracked for this league yet)");
  });
});

// Phase A, point streaks: an on_fire chip whose basis is "streak" or
// "both" names the streak concretely in its description, instead of
// only the generic labels.json text -- see
// pipeline/wingdex_pipeline/metrics/form.py's basis field and
// lib/format/form.ts's streakWhySuffix.
describe("resolveFormChip — streak-aware 'why' text (basis field)", () => {
  const originalDataDir = process.env.WINGDEX_DATA_DIR;
  process.env.WINGDEX_DATA_DIR = SAMPLE_DATA;
  _resetLabelsCacheForTests();
  const labels = loadLabels("nhl");
  process.env.WINGDEX_DATA_DIR = originalDataDir;

  it("basis 'streak' appends the concrete streak length to the description", () => {
    const chip = resolveFormChip(
      form({ tag: "on_fire", label: "On fire", basis: "streak" }),
      "last10",
      labels,
      7,
    );
    expect(chip.description).toContain("active 7-game point streak");
  });

  it("basis 'both' also appends the streak sentence", () => {
    const chip = resolveFormChip(
      form({ tag: "on_fire", label: "On fire", basis: "both" }),
      "last10",
      labels,
      5,
    );
    expect(chip.description).toContain("active 5-game point streak");
  });

  it("basis 'rate' does not append a streak sentence, even if a streak count is passed", () => {
    const chip = resolveFormChip(
      form({ tag: "on_fire", label: "On fire", basis: "rate" }),
      "last10",
      labels,
      7,
    );
    expect(chip.description).not.toContain("point streak");
  });

  it("no streak count available (null) omits the sentence even with basis 'streak'", () => {
    const chip = resolveFormChip(
      form({ tag: "on_fire", label: "On fire", basis: "streak" }),
      "last10",
      labels,
      null,
    );
    expect(chip.description).not.toContain("point streak");
  });

  it("ice_cold never gets a streak sentence regardless of basis", () => {
    const chip = resolveFormChip(
      form({ tag: "ice_cold", label: "Cold season", basis: "rate" }),
      "season",
      labels,
      7,
    );
    expect(chip.description).not.toContain("point streak");
  });
});
