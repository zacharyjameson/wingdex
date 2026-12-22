import fs from "node:fs";
import path from "node:path";
import { playersDir, type League } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import { SUPPORTED_SCHEMA_VERSION } from "../schemaVersion.js";
import type { PlayerDoc } from "../../types/player.js";

// Phase C: cached per league (both "nhl" and "pwhl" are read in the same
// build, since the site now always generates both leagues' static
// routes -- see docs/ARCHITECTURE.md). A single flat cache would have
// silently returned the wrong league's roster to the second caller.
const cache = new Map<League, PlayerDoc[]>();

/**
 * Loads + validates every data/<league>/players/*.json file. Fails closed:
 * a missing directory, an empty directory, a file that isn't valid JSON,
 * a file that fails schema validation, or a schema_version this site
 * doesn't support all throw -- there is no "skip the bad one and keep
 * going" path, because a player page silently missing from the site with
 * no error is exactly the kind of failure that's easy to not notice.
 */
export function loadPlayers(league: League = "nhl"): PlayerDoc[] {
  const cached = cache.get(league);
  if (cached) return cached;

  const dir = playersDir(league);
  if (!fs.existsSync(dir)) {
    throw new DataContractError(
      `${league} players directory does not exist: ${dir}\n` +
        `Run the pipeline first (cd pipeline && uv run wingdex-pipeline run --source fixtures --league ${league}), ` +
        `or set WINGDEX_DATA_DIR=./sample-data to build against the committed sample dataset.`,
    );
  }

  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".json"));
  if (files.length === 0) {
    throw new DataContractError(
      `${league} players directory is empty: ${dir} -- nothing to build player pages from.`,
    );
  }

  const players: PlayerDoc[] = [];
  for (const file of files) {
    const fullPath = path.join(dir, file);
    const raw = fs.readFileSync(fullPath, "utf-8");
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch (err) {
      throw new DataContractError(`${fullPath} is not valid JSON (${(err as Error).message})`);
    }

    const doc = validateAgainstSchema<PlayerDoc>(parsed, "player_metrics.schema.json", fullPath);

    if (doc.schema_version !== SUPPORTED_SCHEMA_VERSION) {
      throw new DataContractError(
        `${fullPath} has schema_version ${doc.schema_version}, but this site build only supports ` +
          `schema_version ${SUPPORTED_SCHEMA_VERSION} (see lib/schemaVersion.ts). ` +
          `Re-run the pipeline to regenerate it, or update the site to the new shape.`,
      );
    }

    if (doc.league !== league) {
      throw new DataContractError(
        `${fullPath} has league ${JSON.stringify(doc.league)}, but was read from the ${league} players ` +
          `directory -- the pipeline and site have disagreed about where this file belongs.`,
      );
    }

    players.push(doc);
  }

  players.sort((a, b) => a.name.localeCompare(b.name));
  cache.set(league, players);
  return players;
}

export function findPlayer(playerId: number, league: League = "nhl"): PlayerDoc | undefined {
  return loadPlayers(league).find((p) => p.player_id === playerId);
}

/** Exposed for tests only, so each test run starts from a clean cache. */
export function _resetPlayersCacheForTests(): void {
  cache.clear();
}
