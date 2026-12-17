/**
 * Thrown for any build-time data problem: a missing file, a file that
 * fails schema validation, or a schema_version mismatch. Astro lets an error thrown
 * during the build (including inside getStaticPaths) fail the whole build
 * -- that's the point. There is no "render partial data" path anywhere in
 * this site; every loader in lib/data/ either returns fully validated data
 * or throws one of these.
 */
export class DataContractError extends Error {
  constructor(message: string) {
    super(`[wingdex data contract] ${message}`);
    this.name = "DataContractError";
  }
}
