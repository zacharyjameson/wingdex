from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.peers import build_skater_peer_document, merge_skater_peers
from wingdex_pipeline.schema_validate import SchemaValidationError, validate_document
from wingdex_pipeline.sources.nhl import NHLFixtureSource, parse_boxscore

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _load(filename: str) -> dict:
    with (FIXTURE_DIR / filename).open("r", encoding="utf-8") as f:
        return json.load(f)


def _fetched_boxscore(game_id: int = 2026020521):
    return NHLFixtureSource(FIXTURE_DIR).get_boxscore(game_id)


def _valid_game_doc() -> dict:
    fetched = _fetched_boxscore()
    doc = parse_boxscore(fetched, season="20262027", team="DET", fetched_at="now")
    return doc.to_dict()


def test_valid_game_document_passes_validation() -> None:
    validate_document(_valid_game_doc(), "game_player_stats.schema.json")  # should not raise


def test_valid_skater_peer_document_passes_validation() -> None:
    summary = _load("skater_summary.json")["data"]
    realtime = _load("skater_realtime.json")["data"]
    peers = merge_skater_peers(summary, realtime, league="nhl")
    doc = build_skater_peer_document(
        league="nhl", season="20262027", min_toi_seconds=9000, peers=peers
    )
    validate_document(doc, "skater_season_peer.schema.json")  # should not raise


def test_missing_required_field_fails_validation() -> None:
    doc = _valid_game_doc()
    del doc["skaters"][0]["toi_seconds"]  # required field, even if nullable
    with pytest.raises(SchemaValidationError):
        validate_document(doc, "game_player_stats.schema.json")


def test_wrong_type_fails_validation() -> None:
    doc = _valid_game_doc()
    doc["skaters"][0]["goals"] = "two"  # should be an integer
    with pytest.raises(SchemaValidationError):
        validate_document(doc, "game_player_stats.schema.json")


def test_additional_unexpected_field_fails_validation() -> None:
    # A changed/expanded API response should fail loudly, not silently
    # pass through an unvalidated new field -- this is the "never ships a
    # bad API response" guarantee the schema is there to enforce.
    doc = _valid_game_doc()
    doc["skaters"][0]["mysteriousNewField"] = 42
    with pytest.raises(SchemaValidationError):
        validate_document(doc, "game_player_stats.schema.json")


def test_missing_provenance_field_fails_validation() -> None:
    doc = _valid_game_doc()
    del doc["raw_response_hash"]
    with pytest.raises(SchemaValidationError):
        validate_document(doc, "game_player_stats.schema.json")


def test_malformed_hash_fails_validation() -> None:
    doc = _valid_game_doc()
    doc["raw_response_hash"] = "not-a-sha256-hash"
    with pytest.raises(SchemaValidationError):
        validate_document(doc, "game_player_stats.schema.json")


def test_league_capabilities_config_validates_against_its_own_schema() -> None:
    from wingdex_pipeline.league_config import load_leagues_config

    load_leagues_config()  # raises SchemaValidationError internally if invalid
