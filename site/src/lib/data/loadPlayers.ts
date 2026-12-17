import fs from "node:fs";
import path from "node:path";
import { playersDir } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import { SUPPORTED_SCHEMA_VERSION } from "../schemaVersion.js";
import type { PlayerDoc } from "../../types/player.js";

let cache: PlayerDoc[] | null = null;

/**
 * Loads + validates every data/nhl/players/*.json file. Fails closed:
 * a missing directory, an empty directory, a file that isn't valid JSON,
 * a file that fails schema validation, or a schema_version this site
 * doesn't support all throw -- there is no "skip the bad one and keep
 * going" path, because a player page silently missing from the site with
 * no error is exactly the kind of failure that's easy to not notice.
 */
export function loadPlayers(): PlayerDoc[] {
  if (cache) return cache;

  const dir = playersDir();
  if (!fs.existsSync(dir)) {
    throw new DataContractError(
      `players directory does not exist: ${dir}\n` +
        `Run the pipeline first (cd pipeline && uv run wingdex-pipeline run --source fixtures), ` +
        `or set WINGDEX_DATA_DIR=./sample-data to build against the committed sample dataset.`,
    );
  }

  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".json"));
  if (files.length === 0) {
    throw new DataContractError(`players directory is empty: ${dir} -- nothing to build player pages from.`);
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

    players.push(doc);
  }

  players.sort((a, b) => a.name.localeCompare(b.name));
  cache = players;
  return players;
}

export function findPlayer(playerId: number): PlayerDoc | undefined {
  return loadPlayers().find((p) => p.player_id === playerId);
}

/** Exposed for tests only, so each test run starts from a clean cache. */
export function _resetPlayersCacheForTests(): void {
  cache = null;
}
