// ajv instance + schema-file validation, shared by every loader in lib/data/.
//
// The pipeline's schemas are JSON Schema draft 2020-12 ($schema:
// "https://json-schema.org/draft/2020-12/schema"), so this uses ajv's
// Ajv2020 class, not the default Ajv (draft-07) export -- using the wrong
// one silently mis-validates some keyword behavior instead of failing
// loudly, which would be exactly the kind of quiet bug this project's
// "fail closed" principle exists to avoid.
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import fs from "node:fs";
import path from "node:path";
import { schemaDir } from "../paths.js";
import { DataContractError } from "./DataContractError.js";

const ajv = new Ajv2020({ allErrors: true, strict: true });
addFormats(ajv);

const compiledCache = new Map<string, ReturnType<typeof ajv.compile>>();

function loadSchema(schemaFileName: string): ReturnType<typeof ajv.compile> {
  const cached = compiledCache.get(schemaFileName);
  if (cached) return cached;

  const fullPath = path.join(schemaDir(), schemaFileName);
  if (!fs.existsSync(fullPath)) {
    throw new DataContractError(
      `schema file is missing: ${fullPath} -- this is a repo problem (the schema is committed), not a data problem.`,
    );
  }
  const raw = fs.readFileSync(fullPath, "utf-8");
  let schema: unknown;
  try {
    schema = JSON.parse(raw);
  } catch (err) {
    throw new DataContractError(
      `schema file is not valid JSON: ${fullPath} (${(err as Error).message})`,
    );
  }
  const validateFn = ajv.compile(schema as Record<string, unknown>);
  compiledCache.set(schemaFileName, validateFn);
  return validateFn;
}

/**
 * Validates `data` against `schemaFileName` (a file in data/schema/).
 * Throws a DataContractError naming `describeFor` (e.g. a file path) and
 * every ajv error path/message on failure. Never returns a partial result
 * -- either `data` comes back unchanged (now known-valid) or this throws.
 */
export function validateAgainstSchema<T>(
  data: unknown,
  schemaFileName: string,
  describeFor: string,
): T {
  const validateFn = loadSchema(schemaFileName);
  const valid = validateFn(data);
  if (!valid) {
    const details = (validateFn.errors ?? [])
      .map((e) => `  - ${e.instancePath || "(root)"} ${e.message}`)
      .join("\n");
    throw new DataContractError(
      `${describeFor} failed validation against ${schemaFileName}:\n${details}`,
    );
  }
  return data as T;
}
