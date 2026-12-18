from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.completeness import (
    CompletenessError,
    check_player_games_reconciliation,
    check_schedule_completeness,
)
from wingdex_pipeline.ingest import ingest_team_games
from wingdex_pipeline.io_paths import game_file_path
from wingdex_pipeline.sources.nhl import NHLFixtureSource

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _schedule(games: list[dict]) -> dict:
    return {"currentSeason": 20262027, "games": games}


class TestCheckScheduleCompleteness:
    def test_passes_when_every_finished_game_is_on_disk(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")  # writes exactly the 1 real fixture game
        schedule = source.get_team_schedule_season("DET")
        check_schedule_completeness(schedule, league="nhl", team="DET")  # must not raise

    def test_raises_naming_a_deliberately_missing_game(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")
        schedule = source.get_team_schedule_season("DET")

        # Deliberately delete the just-ingested game file, simulating a
        # write that silently failed or was removed after the fact.
        game_file_path("nhl", "DET", 2026020521).unlink()

        with pytest.raises(CompletenessError, match=r"Missing.*2026020521"):
            check_schedule_completeness(schedule, league="nhl", team="DET")

    def test_raises_naming_an_orphaned_extra_file(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")
        schedule = source.get_team_schedule_season("DET")

        # An orphaned file for a game id the schedule doesn't (or no
        # longer) report as finished.
        extra_path = game_file_path("nhl", "DET", 9999999)
        extra_path.write_text(json.dumps({"game_id": 9999999}))

        with pytest.raises(CompletenessError, match=r"Extra.*9999999"):
            check_schedule_completeness(schedule, league="nhl", team="DET")

    def test_ignores_preseason_and_unfinished_games(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")
        schedule = source.get_team_schedule_season("DET")
        # Fixture schedule already has 2 preseason rows alongside the 1
        # real regular-season game (see fixtures/nhl/README.md) -- this
        # passing (not raising over the preseason rows) is the real
        # regression case this test pins.
        check_schedule_completeness(schedule, league="nhl", team="DET")

    def test_empty_directory_and_empty_schedule_is_not_a_mismatch(
        self, tmp_data_dir: Path
    ) -> None:
        check_schedule_completeness(_schedule([]), league="nhl", team="DET")


class TestCheckPlayerGamesReconciliation:
    def _peer(self, player_id: int, *, name: str, team: str, games_played: int) -> dict:
        return {"player_id": player_id, "name": name, "team": team, "games_played": games_played}

    def _row(self, toi_seconds: int) -> dict:
        return {"toi_seconds": toi_seconds}

    def test_passes_when_own_games_equal_season_games(self) -> None:
        check_player_games_reconciliation(
            skater_rows_by_player={1: [self._row(1000), self._row(1100)]},
            goalie_rows_by_player={},
            skater_peers_by_id={1: self._peer(1, name="A", team="DET", games_played=2)},
            goalie_peers_by_id={},
        )

    def test_raises_naming_the_mismatched_player(self) -> None:
        with pytest.raises(CompletenessError, match=r"Lucas Raymond.*id=8482078"):
            check_player_games_reconciliation(
                skater_rows_by_player={8482078: [self._row(1000)]},
                goalie_rows_by_player={},
                skater_peers_by_id={
                    8482078: self._peer(
                        8482078, name="Lucas Raymond", team="DET", games_played=32
                    )
                },
                goalie_peers_by_id={},
            )

    def test_zero_toi_rows_do_not_count_as_games_played(self) -> None:
        # A row with toi_seconds == 0 (dressed, never appeared) must not
        # count toward "games played" -- own_games should read 1, not 2,
        # and therefore mismatch against a season total of 2.
        with pytest.raises(CompletenessError):
            check_player_games_reconciliation(
                skater_rows_by_player={1: [self._row(1000), self._row(0)]},
                goalie_rows_by_player={},
                skater_peers_by_id={1: self._peer(1, name="A", team="DET", games_played=2)},
                goalie_peers_by_id={},
            )

    def test_multi_team_season_is_a_documented_exception(self) -> None:
        # Real Kirby Dach case: traded MTL -> DET mid-season. Our own
        # DET-only files (1 game) are far fewer than his league-wide
        # season total (through both teams) -- that is expected, not a
        # data-loss bug, and must not raise.
        check_player_games_reconciliation(
            skater_rows_by_player={8481523: [self._row(1424)]},
            goalie_rows_by_player={},
            skater_peers_by_id={
                8481523: self._peer(8481523, name="Kirby Dach", team="MTL,DET", games_played=25)
            },
            goalie_peers_by_id={},
        )

    def test_multi_team_season_still_catches_an_impossible_overcount(self) -> None:
        # Even with the multi-team exception, own-team games can never
        # exceed the league-wide season total -- that would mean a game
        # is being double-counted, not explained by a trade.
        with pytest.raises(CompletenessError, match="impossible"):
            check_player_games_reconciliation(
                skater_rows_by_player={1: [self._row(1000)] * 5},
                goalie_rows_by_player={},
                skater_peers_by_id={1: self._peer(1, name="A", team="MTL,DET", games_played=3)},
                goalie_peers_by_id={},
            )

    def test_goalies_use_the_same_rule_as_skaters(self) -> None:
        with pytest.raises(CompletenessError, match=r"goalie Daniil Tarasov"):
            check_player_games_reconciliation(
                skater_rows_by_player={},
                goalie_rows_by_player={8480193: [self._row(3600)]},
                skater_peers_by_id={},
                goalie_peers_by_id={
                    8480193: self._peer(
                        8480193, name="Daniil Tarasov", team="DET", games_played=16
                    )
                },
            )

    def test_player_missing_from_peer_table_is_silently_skipped(self) -> None:
        # A different, already-fail-closed problem elsewhere
        # (compute_and_write_player_metrics raises ValueError for this) --
        # this check must not duplicate or race that error.
        check_player_games_reconciliation(
            skater_rows_by_player={1: [self._row(1000)]},
            goalie_rows_by_player={},
            skater_peers_by_id={},  # player 1 missing entirely
            goalie_peers_by_id={},
        )

    def test_reports_every_mismatched_player_not_just_the_first(self) -> None:
        with pytest.raises(CompletenessError) as exc_info:
            check_player_games_reconciliation(
                skater_rows_by_player={1: [self._row(1000)], 2: [self._row(1000)]},
                goalie_rows_by_player={},
                skater_peers_by_id={
                    1: self._peer(1, name="A", team="DET", games_played=5),
                    2: self._peer(2, name="B", team="DET", games_played=9),
                },
                goalie_peers_by_id={},
            )
        message = str(exc_info.value)
        assert "A (id=1" in message
        assert "B (id=2" in message
        assert "2 player(s)" in message
