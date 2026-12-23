from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.ingest import enrich_pwhl_games_with_shifts, ingest_pwhl_team_games
from wingdex_pipeline.io_paths import game_file_path, shifts_file_path
from wingdex_pipeline.peers import refresh_pwhl_league_peers
from wingdex_pipeline.sources.pwhl import FetchedGameShifts, PWHLFixtureSource

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pwhl"

# Real values from tests/fixtures/pwhl/gameshifts_373.json (trimmed live
# response, docs/DATA-SOURCES.md 2.11.1) -- not invented.
BARNES_TOI_SECONDS = 375
BIOTTI_TOI_SECONDS = 259
MARKOWSKI_TOI_SECONDS = 381


def test_ingest_writes_the_one_finished_game_and_validates(tmp_data_dir: Path) -> None:
    source = PWHLFixtureSource(FIXTURE_DIR)
    result = ingest_pwhl_team_games(source, team_code="DET", check_toi_plausibility=False)

    assert result.season_id == "11"
    assert result.team_id == "10"
    assert result.written_game_ids == [373]
    assert result.skipped_game_ids == []
    # Phase C: the gameshifts enrichment pass ran for the one finished
    # game as part of the same ingest call.
    assert result.shifts.fetched_game_ids == [373]
    assert result.shifts.already_done_game_ids == []
    assert result.shifts.unavailable_game_ids == []

    written_path = game_file_path("pwhl", "DET", 373)
    assert written_path.exists()

    with written_path.open() as f:
        doc = json.load(f)
    assert doc["league"] == "pwhl"
    assert doc["game_id"] == 373
    assert doc["team"] == "DET"
    # All 3 trimmed home skaters appeared (lineup presence IS the "did
    # she play" signal for a PWHL skater -- no TOI to filter on).
    assert len(doc["skaters"]) == 3
    # Only the real, full-TOI goalie survives the zero-TOI exclusion.
    assert len(doc["goalies"]) == 1
    # Real per-game TOI (gameshifts), not a guess or season aggregate.
    assert doc["skater_toi_available"] is True
    assert doc["skater_toi_source_endpoint"] is not None
    assert doc["skater_toi_raw_response_hash"] is not None
    toi_by_player = {s["player_id"]: s["toi_seconds"] for s in doc["skaters"]}
    assert toi_by_player[196] == BARNES_TOI_SECONDS
    assert toi_by_player[254] == BIOTTI_TOI_SECONDS
    assert toi_by_player[219] == MARKOWSKI_TOI_SECONDS

    # Phase 3 (linemates/deployment): the SAME gameshifts fetch above
    # also produces a separate per-game shift-interval document, at
    # zero extra live-call cost -- see
    # ingest._write_pwhl_shift_intervals_if_missing.
    shifts_path = shifts_file_path("pwhl", "DET", 373)
    assert shifts_path.exists()
    with shifts_path.open() as f:
        shifts_doc = json.load(f)
    assert shifts_doc["source"] == "gameshifts"
    assert shifts_doc["reconciliation_max_diff_seconds"] == 0
    tracked_total = sum(
        s["duration_seconds"] for s in shifts_doc["shifts"] if s["is_tracked_team"] and s["player_id"] == 196
    )
    assert tracked_total == BARNES_TOI_SECONDS


def test_second_run_skips_already_ingested_game(tmp_data_dir: Path) -> None:
    source = PWHLFixtureSource(FIXTURE_DIR)
    first = ingest_pwhl_team_games(source, team_code="DET", check_toi_plausibility=False)
    second = ingest_pwhl_team_games(source, team_code="DET", check_toi_plausibility=False)

    assert second.written_game_ids == []
    assert second.skipped_game_ids == first.written_game_ids
    # The shifts enrichment pass is keyed on `skater_toi_available`
    # already being present on disk, independent of the base
    # write/skip loop -- the second run must recognize game 373 as
    # already-done, not refetch or re-mark-unavailable it.
    assert second.shifts.fetched_game_ids == []
    assert second.shifts.already_done_game_ids == [373]
    assert second.shifts.unavailable_game_ids == []


def test_enrichment_backfills_a_preexisting_game_file_missing_shifts(
    tmp_data_dir: Path,
) -> None:
    # Simulates a game file written by a pre-Phase-C pipeline run (no
    # skater_toi_available key at all) -- the enrichment pass must
    # still pick it up and merge real shift data in, not skip it as
    # "already done" just because the base file already exists.
    source = PWHLFixtureSource(FIXTURE_DIR)
    ingest_pwhl_team_games(source, team_code="DET", check_toi_plausibility=False)

    written_path = game_file_path("pwhl", "DET", 373)
    doc = json.loads(written_path.read_text())
    del doc["skater_toi_available"]
    del doc["skater_toi_source_endpoint"]
    del doc["skater_toi_raw_response_hash"]
    for row in doc["skaters"]:
        row["toi_seconds"] = None
        row["shifts"] = None
    written_path.write_text(json.dumps(doc))

    result = enrich_pwhl_games_with_shifts(
        source, league="pwhl", team_code="DET", game_ids=[373]
    )
    assert result.fetched_game_ids == [373]
    assert result.already_done_game_ids == []
    assert result.unavailable_game_ids == []

    refreshed = json.loads(written_path.read_text())
    assert refreshed["skater_toi_available"] is True
    toi_by_player = {s["player_id"]: s["toi_seconds"] for s in refreshed["skaters"]}
    assert toi_by_player[196] == BARNES_TOI_SECONDS


class _ExplodingShiftsSource:
    """Stub: get_game_shifts always raises, everything else delegates to
    a real PWHLFixtureSource -- exercises the "mark unavailable rather
    than guess" path without needing a second live-shaped fixture.
    """

    def __init__(self, delegate: PWHLFixtureSource) -> None:
        self._delegate = delegate

    def __getattr__(self, name: str):
        return getattr(self._delegate, name)

    def get_game_shifts(self, game_id: int) -> FetchedGameShifts:
        raise ValueError("simulated: gameshifts response had an unexpected shape")


def test_shifts_fetch_failure_marks_one_game_unavailable_not_fatal(
    tmp_data_dir: Path,
) -> None:
    delegate = PWHLFixtureSource(FIXTURE_DIR)
    ingest_pwhl_team_games(delegate, team_code="DET", check_toi_plausibility=False)

    written_path = game_file_path("pwhl", "DET", 373)
    doc = json.loads(written_path.read_text())
    del doc["skater_toi_available"]
    del doc["skater_toi_source_endpoint"]
    del doc["skater_toi_raw_response_hash"]
    for row in doc["skaters"]:
        row["toi_seconds"] = None
        row["shifts"] = None
    written_path.write_text(json.dumps(doc))

    source = _ExplodingShiftsSource(delegate)
    result = enrich_pwhl_games_with_shifts(
        source, league="pwhl", team_code="DET", game_ids=[373]
    )
    assert result.fetched_game_ids == []
    assert result.already_done_game_ids == []
    assert result.unavailable_game_ids == [373]

    refreshed = json.loads(written_path.read_text())
    assert refreshed["skater_toi_available"] is False
    assert refreshed["skater_toi_source_endpoint"] is None
    assert all(s["toi_seconds"] is None for s in refreshed["skaters"])


def test_refresh_pwhl_league_peers_writes_validated_tables(tmp_data_dir: Path) -> None:
    source = PWHLFixtureSource(FIXTURE_DIR)
    result = refresh_pwhl_league_peers(source, season_id="11")

    assert result.season == "11"
    assert result.skater_count == 12
    assert result.goalie_count == 4

    from wingdex_pipeline.io_paths import goalie_peers_path, skater_peers_path

    skater_doc = json.loads(skater_peers_path("pwhl", "11").read_text())
    goalie_doc = json.loads(goalie_peers_path("pwhl", "11").read_text())
    assert skater_doc["league"] == "pwhl"
    assert goalie_doc["league"] == "pwhl"
    # Phase C: PWHL now has real per-game skater TOI (gameshifts).
    # Tier-scaling task (2026-12-23): the exposure floor is now scaled
    # to PWHL's season length rather than reusing NHL's exact number --
    # see config/leagues.json's pwhl.min_sample.skater_toi_seconds_note.
    assert skater_doc["min_sample"]["skater_toi_seconds"] == 3300
