import fs from "node:fs";
import { labelsPath } from "../paths.js";
import type { League } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import { resolvePronounsDeep } from "../format/pronouns.js";
import type { LabelsDoc } from "../../types/labels.js";

// Keyed by league, not a single value -- `astro build` builds BOTH
// leagues' routes in the same process, and (pronoun fix, 2026-12-23) the
// resolved text now differs by league (he/him/his for the NHL, she/her/
// her for the PWHL), so a single shared cache would serve one league's
// pronouns on the other's pages depending on build order.
const cache = new Map<League, LabelsDoc>();

/**
 * Loads + validates data/labels.json -- the only place the long-form "why
 * this label" text for form tags and style archetypes lives. The player
 * doc itself only ever carries the short label (e.g. "Defense first"), by
 * design (see docs/METRICS.md "Form/style display text lives in
 * config/labels.json, not in Python") -- so any page showing a style or
 * form tag needs this
 * file too, not just the player doc.
 *
 * `league` resolves this file's `{he}`/`{him}`/`{his}`/... pronoun
 * placeholder tokens (see lib/format/pronouns.ts) before returning -- every
 * caller must pass the league whose page it's rendering, never a shared
 * "generic" read.
 */
export function loadLabels(league: League): LabelsDoc {
  const cached = cache.get(league);
  if (cached) return cached;

  const file = labelsPath();
  if (!fs.existsSync(file)) {
    throw new DataContractError(
      `labels file does not exist: ${file}\n` +
        `Run the pipeline first (it republishes config/labels.json to data/labels.json), ` +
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

  const validated = validateAgainstSchema<LabelsDoc>(parsed, "labels.schema.json", file);
  const resolved = resolvePronounsDeep(validated, league);
  cache.set(league, resolved);
  return resolved;
}

export function _resetLabelsCacheForTests(): void {
  cache.clear();
}
