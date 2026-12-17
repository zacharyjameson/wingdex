import { describe, it, expect } from "vitest";
import { resolveFormChip } from "../src/lib/format/form.js";
import { loadLabels, _resetLabelsCacheForTests } from "../src/lib/data/loadLabels.js";
import type { FormEntry } from "../src/types/player.js";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SAMPLE_DATA = path.resolve(fileURLToPath(new URL("../sample-data/", import.meta.url)));

function form(overrides: Partial<FormEntry>): FormEntry {
  return { status: "ok", tag: null, label: null, ...overrides };
}

describe("resolveFormChip — the two scopes are independent and may disagree", () => {
  const originalDataDir = process.env.WINGDEX_DATA_DIR;
  process.env.WINGDEX_DATA_DIR = SAMPLE_DATA;
  _resetLabelsCacheForTests();
  const labels = loadLabels();
  process.env.WINGDEX_DATA_DIR = originalDataDir;

  it("a real on_fire tag resolves to the labels.json text for that scope", () => {
    const chip = resolveFormChip(form({ tag: "on_fire", label: "On fire (last 10)" }), "last10", labels);
    expect(chip.active).toBe(true);
    expect(chip.text).toBe("On fire (last 10)");
    expect(chip.description).toContain("last 10 games");
  });

  it("a real ice_cold tag at season scope resolves to 'Cold season', independently of last10", () => {
    const chip = resolveFormChip(form({ tag: "ice_cold", label: "Cold season" }), "season", labels);
    expect(chip.active).toBe(true);
    expect(chip.text).toBe("Cold season");
  });

  it("last10 on_fire + season ice_cold can be resolved side by side without one affecting the other", () => {
    const last10 = resolveFormChip(form({ tag: "on_fire", label: "On fire (last 10)" }), "last10", labels);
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
});
