import { describe, it, expect, afterEach } from "vitest";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { loadTeamSummary, _resetTeamSummaryCacheForTests } from "../src/lib/data/loadTeamSummary.js";
import { DataContractError } from "../src/lib/validation/DataContractError.js";

const FIXTURES = path.resolve(fileURLToPath(new URL("./fixtures/", import.meta.url)));
const ORIGINAL_DATA_DIR = process.env.WINGDEX_DATA_DIR;

function useFixture(name: string) {
  process.env.WINGDEX_DATA_DIR = path.join(FIXTURES, name);
  _resetTeamSummaryCacheForTests();
}

afterEach(() => {
  process.env.WINGDEX_DATA_DIR = ORIGINAL_DATA_DIR;
  _resetTeamSummaryCacheForTests();
});

// Replaces the removed lines.test.ts (data/lines.yml is gone -- see
// docs/ROADMAP.md and docs/METRICS.md "Home page: team overview"). This is the
// home page's only data source now; the site performs no stat logic of
// its own when rendering it.
describe("loadTeamSummary — build-time validation (fail closed)", () => {
  it("loads and validates the committed sample dataset without throwing", () => {
    useFixture("../../sample-data");
    const doc = loadTeamSummary();
    expect(doc.team).toBe("DET");
    expect(doc.leaders.points.length).toBeGreaterThan(0);
    // Real committed sample data: only one game has ever been ingested,
    // so every form highlight list is honestly empty (see
    // pipeline/tests/test_team_summary.py's matching integration test).
    expect(doc.form).toEqual({
      heating_up: [],
      cooling_off: [],
      standout_season: [],
      down_year: [],
    });
  });

  it("throws when the team summary file does not exist", () => {
    useFixture("missing-players-dir"); // any fixture dir without a team_summary.json
    expect(() => loadTeamSummary()).toThrow(DataContractError);
    expect(() => loadTeamSummary()).toThrow(/does not exist/);
  });

  it("throws on a schema_version this site build does not support", () => {
    useFixture("wrong-team-summary-schema-version");
    expect(() => loadTeamSummary()).toThrow(DataContractError);
    expect(() => loadTeamSummary()).toThrow(/schema_version 1/);
  });
});
