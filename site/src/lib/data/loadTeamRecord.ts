import fs from "node:fs";
import { teamRecordPath, type League } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import type { TeamRecordDoc } from "../../types/teamRecord.js";

// Phase C convention (cached per league, same reasoning as loadPlayers.ts/
// loadTeamSummary.ts).
const cache = new Map<League, TeamRecordDoc>();

/**
 * Loads + validates data/<league>/<team>/team_record.json -- the new
 * team home page's data source (team-home-page task, 2026-12-30): full
 * standings (this team highlighted), team vitals where the league's own
 * feed supports them, and this team's recent/upcoming games. Fails
 * closed exactly like loadTeamSummary.ts: a missing file, invalid JSON,
 * or a schema failure all throw. This document carries no schema_version
 * field (unlike player/team-summary docs) -- it's fully rewritten every
 * run from whatever the pipeline fetched that run, so there's no stale
 * reused-across-runs shape to guard against the way career baselines
 * need.
 */
export function loadTeamRecord(league: League = "nhl"): TeamRecordDoc {
  const cached = cache.get(league);
  if (cached) return cached;

  const file = teamRecordPath(league);
  if (!fs.existsSync(file)) {
    throw new DataContractError(
      `${league} team record file does not exist: ${file}\n` +
        `Run the pipeline first (cd pipeline && uv run wingdex-pipeline run --source fixtures --league ${league}), ` +
        `or set WINGDEX_DATA_DIR=./sample-data to build against the committed sample dataset.`,
    );
  }

  const raw = fs.readFileSync(file, "utf-8");
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new DataContractError(`${file} is not valid JSON (${(err as Error).message})`);
  }

  const doc = validateAgainstSchema<TeamRecordDoc>(parsed, "team_record.schema.json", file);

  cache.set(league, doc);
  return doc;
}

/** Exposed for tests only, so each test run starts from a clean cache. */
export function _resetTeamRecordCacheForTests(): void {
  cache.clear();
}
