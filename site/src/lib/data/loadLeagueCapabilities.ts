import fs from "node:fs";
import { leagueCapabilitiesPath, type League } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import type { LeagueCapabilitiesDoc, LeagueEntry } from "../../types/leagueCapabilities.js";

let cache: LeagueCapabilitiesDoc | null = null;

/**
 * Loads + validates data/league_capabilities.json -- the pipeline's
 * verbatim republish of config/leagues.json (see
 * pipeline/wingdex_pipeline/league_config.py's publish_league_capabilities).
 * League-agnostic (one file, both leagues' entries) and not versioned by
 * SUPPORTED_SCHEMA_VERSION like player/team-summary docs are: this file
 * has no schema_version field of its own, by design (same as labels.json)
 * -- ajv validation against the committed data/schema/league_capabilities.schema.json
 * is the only contract check it needs.
 */
export function loadLeagueCapabilities(): LeagueCapabilitiesDoc {
  if (cache) return cache;

  const file = leagueCapabilitiesPath();
  if (!fs.existsSync(file)) {
    throw new DataContractError(
      `league capabilities file does not exist: ${file}\n` +
        `Run the pipeline first (it republishes config/leagues.json to data/league_capabilities.json), ` +
        `or set WINGDEX_DATA_DIR=./sample-data.`,
    );
  }

  const raw = fs.readFileSync(file, "utf-8");
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new DataContractError(`${file} is not valid JSON (${(err as Error).message})`);
  }

  cache = validateAgainstSchema<LeagueCapabilitiesDoc>(parsed, "league_capabilities.schema.json", file);
  return cache;
}

export function leagueEntry(league: League): LeagueEntry {
  const doc = loadLeagueCapabilities();
  const entry = doc.leagues[league];
  if (!entry) {
    throw new DataContractError(`league_capabilities.json has no entry for league ${JSON.stringify(league)}.`);
  }
  return entry;
}

/** Exposed for tests only, so each test run starts from a clean cache. */
export function _resetLeagueCapabilitiesCacheForTests(): void {
  cache = null;
}
