import { describe, it, expect, afterEach } from "vitest";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { loadLines, _resetLinesCacheForTests } from "../src/lib/data/loadLines.js";
import { _resetPlayersCacheForTests } from "../src/lib/data/loadPlayers.js";
import { DataContractError } from "../src/lib/validation/DataContractError.js";

const FIXTURES = path.resolve(fileURLToPath(new URL("./fixtures/", import.meta.url)));
const ORIGINAL_DATA_DIR = process.env.WINGDEX_DATA_DIR;

function useFixture(name: string) {
  process.env.WINGDEX_DATA_DIR = path.join(FIXTURES, name);
  _resetLinesCacheForTests();
  _resetPlayersCacheForTests();
}

afterEach(() => {
  process.env.WINGDEX_DATA_DIR = ORIGINAL_DATA_DIR;
  _resetLinesCacheForTests();
  _resetPlayersCacheForTests();
});

describe("loadLines — lines.yml cross-referenced against player docs", () => {
  it("loads the committed sample lines.yml without throwing", () => {
    useFixture("../../sample-data");
    const lines = loadLines();
    expect(lines.as_of).toBe("2026-12-17");
    expect(lines.goalies.starter).toBe(8480193);
  });

  it("build fails closed when lines.yml references a playerId with no player doc", () => {
    useFixture("bad-lines-ref");
    expect(() => loadLines()).toThrow(DataContractError);
    expect(() => loadLines()).toThrow(/9999999/);
  });
});
