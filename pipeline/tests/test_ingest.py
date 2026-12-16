from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.ingest import ingest_team_games
from wingdex_pipeline.io_paths import game_file_path
from wingdex_pipeline.sources.nhl import NHLFixtureSource

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def test_ingest_writes_finished_games_and_validates(tmp_data_dir: Path) -> None:
    source = NHLFixtureSource(FIXTURE_DIR)
    result = ingest_team_games(source, team="DET")

    assert result.season == "20262027"
    # Fixture schedule has exactly 1 real finished regular-season DET game.
    assert result.written_game_ids == [2026020521]
    assert result.skipped_game_ids == []

    written_path = game_file_path("nhl", "DET", 2026020521)
    assert written_path.exists()

    with written_path.open() as f:
        doc = json.load(f)
    assert doc["game_id"] == 2026020521
    assert doc["team"] == "DET"
    assert len(doc["skaters"]) == 5


def test_second_run_skips_already_ingested_games(tmp_data_dir: Path) -> None:
    source = NHLFixtureSource(FIXTURE_DIR)
    first = ingest_team_games(source, team="DET")
    second = ingest_team_games(source, team="DET")

    assert second.written_game_ids == []
    assert set(second.skipped_game_ids) == set(first.written_game_ids)
