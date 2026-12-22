import { describe, it, expect, beforeEach, afterEach } from "vitest";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  loadLeagueCapabilities,
  leagueEntry,
  _resetLeagueCapabilitiesCacheForTests,
} from "../src/lib/data/loadLeagueCapabilities.js";

const SAMPLE_DATA = path.resolve(fileURLToPath(new URL("../sample-data/", import.meta.url)));

describe("loadLeagueCapabilities / leagueEntry", () => {
  const originalDataDir = process.env.WINGDEX_DATA_DIR;

  beforeEach(() => {
    process.env.WINGDEX_DATA_DIR = SAMPLE_DATA;
    _resetLeagueCapabilitiesCacheForTests();
  });

  afterEach(() => {
    process.env.WINGDEX_DATA_DIR = originalDataDir;
    _resetLeagueCapabilitiesCacheForTests();
  });

  it("loads and validates against data/schema/league_capabilities.schema.json without throwing", () => {
    const doc = loadLeagueCapabilities();
    expect(doc.leagues.nhl).toBeTruthy();
    expect(doc.leagues.pwhl).toBeTruthy();
  });

  it("nhl has rate_form/style/career all true (rates, trend, style, career all exist)", () => {
    const entry = leagueEntry("nhl");
    expect(entry.capabilities.rate_form).toBe(true);
    expect(entry.capabilities.style).toBe(true);
    expect(entry.capabilities.career).toBe(true);
  });

  it("pwhl has rate_form/style true (Phase C gameshifts) but career false (no career endpoint wired up)", () => {
    const entry = leagueEntry("pwhl");
    expect(entry.capabilities.rate_form).toBe(true);
    expect(entry.capabilities.style).toBe(true);
    expect(entry.capabilities.career).toBe(false);
  });

  it("each league entry carries its own display_name and rolling window size", () => {
    const nhl = leagueEntry("nhl");
    const pwhl = leagueEntry("pwhl");
    expect(typeof nhl.display_name).toBe("string");
    expect(typeof pwhl.display_name).toBe("string");
    expect(nhl.window_games).toBeGreaterThan(0);
    expect(pwhl.window_games).toBeGreaterThan(0);
  });

  it("an unknown league throws a clear DataContractError rather than returning undefined", () => {
    // @ts-expect-error -- deliberately an invalid League to exercise the guard
    expect(() => leagueEntry("khl")).toThrow(/no entry for league/);
  });
});
