import fs from "node:fs";
import { labelsPath } from "../paths.js";
import { validateAgainstSchema } from "../validation/ajv.js";
import { DataContractError } from "../validation/DataContractError.js";
import type { LabelsDoc } from "../../types/labels.js";

let cache: LabelsDoc | null = null;

/**
 * Loads + validates data/labels.json -- the only place the long-form "why
 * this label" text for form tags and style archetypes lives. The player
 * doc itself only ever carries the short label (e.g. "Defense first"), by
 * design (see docs/METRICS.md "Form/style display text lives in
 * config/labels.json, not in Python") -- so any page showing a style or
 * form tag needs this
 * file too, not just the player doc.
 */
export function loadLabels(): LabelsDoc {
  if (cache) return cache;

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

  cache = validateAgainstSchema<LabelsDoc>(parsed, "labels.schema.json", file);
  return cache;
}

export function _resetLabelsCacheForTests(): void {
  cache = null;
}
