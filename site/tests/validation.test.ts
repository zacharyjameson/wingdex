import { describe, it, expect, afterEach } from "vitest";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { loadPlayers, _resetPlayersCacheForTests } from "../src/lib/data/loadPlayers.js";
import { DataContractError } from "../src/lib/validation/DataContractError.js";

const FIXTURES = path.resolve(fileURLToPath(new URL("./fixtures/", import.meta.url)));
const ORIGINAL_DATA_DIR = process.env.WINGDEX_DATA_DIR;

function useFixture(name: string) {
  process.env.WINGDEX_DATA_DIR = path.join(FIXTURES, name);
  _resetPlayersCacheForTests();
}

afterEach(() => {
  process.env.WINGDEX_DATA_DIR = ORIGINAL_DATA_DIR;
  _resetPlayersCacheForTests();
});

describe("loadPlayers — build-time validation (fail closed)", () => {
  it("loads and validates the committed sample dataset without throwing", () => {
    useFixture("../../sample-data");
    const players = loadPlayers();
    expect(players.length).toBe(7);
  });

  it("throws when the players directory does not exist", () => {
    useFixture("missing-players-dir");
    expect(() => loadPlayers()).toThrow(DataContractError);
    expect(() => loadPlayers()).toThrow(/does not exist/);
  });

  it("throws when a player doc is missing a required field", () => {
    useFixture("invalid-player");
    expect(() => loadPlayers()).toThrow(DataContractError);
    expect(() => loadPlayers()).toThrow(/failed validation/);
  });

  it("throws on a schema_version this site build does not support", () => {
    useFixture("wrong-schema-version");
    expect(() => loadPlayers()).toThrow(DataContractError);
    expect(() => loadPlayers()).toThrow(/schema_version 1/);
  });

  it("never returns a partial player list — a bad file fails the whole load, not just that file", () => {
    useFixture("invalid-player");
    try {
      loadPlayers();
      expect.unreachable("expected loadPlayers to throw");
    } catch (err) {
      expect(err).toBeInstanceOf(DataContractError);
    }
  });
});
