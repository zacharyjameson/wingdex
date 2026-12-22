import fs from "node:fs";
import { teamSummaryPath, type League } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import { SUPPORTED_SCHEMA_VERSION } from "../schemaVersion.js";
import type { TeamSummaryDoc } from "../../types/teamSummary.js";

// Phase C: cached per league, same reasoning as loadPlayers.ts.
const cache = new Map<League, TeamSummaryDoc>();

/**
 * Loads + validates data/<league>/<team>/team_summary.json -- the home
 * page's only data source (2026-12-17, replacing the removed lines.yml).
 * Fails closed exactly like loadPlayers.ts: a missing file, invalid JSON,
 * a schema failure, or an unsupported schema_version all throw. The site
 * performs NO stat logic when rendering this -- every leader/form list
 * already arrives sorted, floored, and empty-when-nobody-qualifies.
 */
export function loadTeamSummary(league: League = "nhl"): TeamSummaryDoc {
  const cached = cache.get(league);
  if (cached) return cached;

  const file = teamSummaryPath(league);
  if (!fs.existsSync(file)) {
    throw new DataContractError(
      `${league} team summary file does not exist: ${file}\n` +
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

  const doc = validateAgainstSchema<TeamSummaryDoc>(parsed, "team_summary.schema.json", file);

  if (doc.schema_version !== SUPPORTED_SCHEMA_VERSION) {
    throw new DataContractError(
      `${file} has schema_version ${doc.schema_version}, but this site build only supports ` +
        `schema_version ${SUPPORTED_SCHEMA_VERSION} (see lib/schemaVersion.ts). ` +
        `Re-run the pipeline to regenerate it, or update the site to the new shape.`,
    );
  }

  cache.set(league, doc);
  return doc;
}

/** Exposed for tests only, so each test run starts from a clean cache. */
export function _resetTeamSummaryCacheForTests(): void {
  cache.clear();
}
