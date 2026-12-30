from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.completeness import (
    GAME_TOI_HARD_HIGH_MULTIPLIER,
    GAME_TOI_HARD_LOW_MULTIPLIER,
    GAME_TOI_WARN_LOW_MULTIPLIER,
    TOI_RECONCILIATION_TOLERANCE_SECONDS,
    CompletenessError,
    check_game_toi_plausibility,
    check_player_games_reconciliation,
    check_schedule_completeness,
    check_toi_reconciliation,
)
from wingdex_pipeline.ingest import ingest_team_games
from wingdex_pipeline.io_paths import game_file_path
from wingdex_pipeline.sources.nhl import NHLFixtureSource, list_finished_games

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _schedule(games: list[dict]) -> dict:
    return {"currentSeason": 20262027, "games": games}


def _expected_ids(schedule: dict, team: str) -> set[int]:
    # check_schedule_completeness takes the already-computed expected-id
    # set now (league-agnostic -- see completeness.py's module docstring);
    # these tests compute it the same way ingest_team_games itself does.
    return {g["id"] for g in list_finished_games(schedule, team)}


class TestCheckScheduleCompleteness:
    def test_passes_when_every_finished_game_is_on_disk(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")  # writes exactly the 1 real fixture game
        schedule = source.get_team_schedule_season("DET")
        # must not raise
        check_schedule_completeness(_expected_ids(schedule, "DET"), league="nhl", team="DET")

    def test_raises_naming_a_deliberately_missing_game(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")
        schedule = source.get_team_schedule_season("DET")

        # Deliberately delete the just-ingested game file, simulating a
        # write that silently failed or was removed after the fact.
        game_file_path("nhl", "DET", 2026020521).unlink()

        with pytest.raises(CompletenessError, match=r"Missing.*2026020521"):
            check_schedule_completeness(_expected_ids(schedule, "DET"), league="nhl", team="DET")

    def test_raises_naming_an_orphaned_extra_file(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")
        schedule = source.get_team_schedule_season("DET")

        # An orphaned file for a game id the schedule doesn't (or no
        # longer) report as finished.
        extra_path = game_file_path("nhl", "DET", 9999999)
        extra_path.write_text(json.dumps({"game_id": 9999999}))

        with pytest.raises(CompletenessError, match=r"Extra.*9999999"):
            check_schedule_completeness(_expected_ids(schedule, "DET"), league="nhl", team="DET")

    def test_ignores_preseason_and_unfinished_games(self, tmp_data_dir: Path) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_games(source, team="DET")
        schedule = source.get_team_schedule_season("DET")
        # Fixture schedule already has 2 preseason rows alongside the 1
        # real regular-season game (see fixtures/nhl/README.md) -- this
        # passing (not raising over the preseason rows) is the real
        # regression case this test pins.
        check_schedule_completeness(_expected_ids(schedule, "DET"), league="nhl", team="DET")

    def test_empty_directory_and_empty_schedule_is_not_a_mismatch(self, tmp_data_dir: Path) -> None:
        check_schedule_completeness(_expected_ids(_schedule([]), "DET"), league="nhl", team="DET")


class TestCheckPlayerGamesReconciliation:
    def _peer(self, player_id: int, *, name: str, team: str, games_played: int) -> dict:
        return {"player_id": player_id, "name": name, "team": team, "games_played": games_played}

    def _row(self, toi_seconds: int) -> dict:
        return {"toi_seconds": toi_seconds}

    def _row_with_game(self, toi_seconds: int | None, *, game_id: int) -> dict:
        return {"toi_seconds": toi_seconds, "game_id": game_id}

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
                    8482078: self._peer(8482078, name="Lucas Raymond", team="DET", games_played=32)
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
                    8480193: self._peer(8480193, name="Daniil Tarasov", team="DET", games_played=16)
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

    def test_appearance_with_unknown_toi_counts_as_played_for_a_skater(self) -> None:
        # Real case, confirmed live 2026-12-30: Jessica Adolfsson
        # (player_id 215, PWHL game 398) is listed in the lineup
        # (gamesummary) with a real, zero-ish box-score row but has NO
        # entry at all in that game's gameshifts feed -- our own per-game
        # row has toi_seconds=None, not 0. The league's own peer table
        # still credits her with 3 games played (2 measured + this one).
        # This must pass, not raise, and must report exactly this one
        # (player, game) as a flagged appearance.
        flagged = check_player_games_reconciliation(
            skater_rows_by_player={
                215: [
                    self._row_with_game(281, game_id=391),
                    self._row_with_game(3, game_id=386),
                    self._row_with_game(None, game_id=398),
                ]
            },
            goalie_rows_by_player={},
            skater_peers_by_id={215: self._peer(215, name="Jessica Adolfsson", team="DET", games_played=3)},
            goalie_peers_by_id={},
        )
        assert len(flagged) == 1
        assert flagged[0].role == "skater"
        assert flagged[0].player_id == 215
        assert flagged[0].name == "Jessica Adolfsson"
        assert flagged[0].game_id == 398

    def test_a_genuinely_wrong_games_count_still_fails_even_with_an_unknown_toi_row(self) -> None:
        # The unknown-TOI exception must not become a loophole: if the
        # counts still don't match even after crediting the unknown-TOI
        # game, this is still a real data-loss bug and must still raise.
        with pytest.raises(CompletenessError, match=r"Jane Doe.*id=777"):
            check_player_games_reconciliation(
                skater_rows_by_player={
                    777: [
                        self._row_with_game(900, game_id=1),
                        self._row_with_game(None, game_id=2),
                    ]
                },
                goalie_rows_by_player={},
                # League says 4 games played; we only have 2 rows (one
                # measured, one unknown-TOI) -- still a real mismatch,
                # e.g. a missing third game file.
                skater_peers_by_id={777: self._peer(777, name="Jane Doe", team="DET", games_played=4)},
                goalie_peers_by_id={},
            )

    def test_goalies_do_not_get_the_unknown_toi_exception(self) -> None:
        # The exception is scoped to skaters only -- a goalie row with
        # toi_seconds=None (not expected in real data; both leagues'
        # parsers filter a falsy-TOI goalie row before it reaches disk)
        # must NOT be treated as played, so this still mismatches and
        # raises rather than silently widening the exception to goalies.
        with pytest.raises(CompletenessError, match=r"goalie Ann Backup.*id=888"):
            check_player_games_reconciliation(
                skater_rows_by_player={},
                goalie_rows_by_player={
                    888: [self._row_with_game(3600, game_id=1), self._row_with_game(None, game_id=2)]
                },
                skater_peers_by_id={},
                goalie_peers_by_id={888: self._peer(888, name="Ann Backup", team="DET", games_played=2)},
            )

    def test_unaffected_players_with_normal_measured_toi_are_unchanged(self) -> None:
        # A plain, fully-measured skater (no unknown-TOI rows at all)
        # must report zero flagged appearances and still pass exactly as
        # before this exception existed.
        flagged = check_player_games_reconciliation(
            skater_rows_by_player={
                1: [self._row_with_game(900, game_id=1), self._row_with_game(1100, game_id=2)]
            },
            goalie_rows_by_player={888: [self._row_with_game(3600, game_id=1)]},
            skater_peers_by_id={1: self._peer(1, name="A", team="DET", games_played=2)},
            goalie_peers_by_id={888: self._peer(888, name="Ann Backup", team="DET", games_played=1)},
        )
        assert flagged == []


class TestCheckGameToiPlausibility:
    def _doc(self, *, game_id: int, skater_toi: list[int], goalie_toi: int) -> dict:
        return {
            "league": "pwhl",
            "game_id": game_id,
            "team": "DET",
            "opponent": "NY",
            "game_date": "2026-12-12",
            "skater_toi_available": True,
            "skaters": [{"toi_seconds": t} for t in skater_toi],
            "goalies": [{"toi_seconds": goalie_toi}],
        }

    def test_passes_for_a_realistic_full_roster_game(self) -> None:
        # Real DET game 373 shape: 19 skaters summing to ~4.8x the
        # 3600s goalie-TOI proxy (docs/DATA-SOURCES.md 2.11, confirmed
        # against real gameshifts data) -- comfortably inside both bands.
        doc = self._doc(game_id=373, skater_toi=[900] * 19, goalie_toi=3600)
        assert check_game_toi_plausibility([doc], league="pwhl") == []

    def test_games_with_toi_unavailable_are_skipped_not_flagged(self) -> None:
        doc = {
            "league": "pwhl",
            "game_id": 999,
            "team": "DET",
            "opponent": "NY",
            "game_date": "2026-12-12",
            "skater_toi_available": False,
            "skaters": [{"toi_seconds": None}],
            "goalies": [{"toi_seconds": 3600}],
        }
        assert check_game_toi_plausibility([doc], league="pwhl") == []

    def test_warns_but_does_not_raise_just_outside_the_warn_band(self) -> None:
        # ratio just below GAME_TOI_WARN_LOW_MULTIPLIER (3.5x) but still
        # inside the hard band (2.0x-9.0x) -- a soft warning, not a
        # failure.
        goalie_toi = 3600
        skater_total = int((GAME_TOI_WARN_LOW_MULTIPLIER - 0.1) * goalie_toi)
        doc = self._doc(game_id=373, skater_toi=[skater_total], goalie_toi=goalie_toi)
        warnings = check_game_toi_plausibility([doc], league="pwhl")
        assert len(warnings) == 1
        assert "373" in warnings[0]

    def test_raises_outside_the_hard_band(self) -> None:
        goalie_toi = 3600
        skater_total = int((GAME_TOI_HARD_LOW_MULTIPLIER - 0.5) * goalie_toi)
        doc = self._doc(game_id=373, skater_toi=[skater_total], goalie_toi=goalie_toi)
        with pytest.raises(CompletenessError, match="373"):
            check_game_toi_plausibility([doc], league="pwhl")

    def test_high_outlier_also_raises(self) -> None:
        goalie_toi = 3600
        skater_total = int((GAME_TOI_HARD_HIGH_MULTIPLIER + 0.5) * goalie_toi)
        doc = self._doc(game_id=373, skater_toi=[skater_total], goalie_toi=goalie_toi)
        with pytest.raises(CompletenessError, match="373"):
            check_game_toi_plausibility([doc], league="pwhl")

    def test_zero_goalie_toi_proxy_is_skipped_not_a_divide_by_zero(self) -> None:
        doc = self._doc(game_id=373, skater_toi=[1000], goalie_toi=0)
        assert check_game_toi_plausibility([doc], league="pwhl") == []


class TestCheckToiReconciliation:
    def _peer(self, player_id: int, *, name: str, team: str, toi_seconds: int) -> dict:
        return {"player_id": player_id, "name": name, "team": team, "toi_seconds": toi_seconds}

    def _row(self, toi_seconds: int | None) -> dict:
        return {"toi_seconds": toi_seconds}

    def test_passes_on_an_exact_match(self) -> None:
        # Real case confirmed live: Hilary Knight's 3-game sum (4351s)
        # matched her season-aggregate TOI to the second (docs/
        # DATA-SOURCES.md 2.11.1).
        warnings = check_toi_reconciliation(
            skater_rows_by_player={13: [self._row(1537), self._row(1484), self._row(1330)]},
            skater_peers_by_id={13: self._peer(13, name="Hilary Knight", team="DET", toi_seconds=4351)},
            goalie_rows_by_player={},
            goalie_peers_by_id={},
        )
        assert warnings == []

    def test_passes_within_tolerance(self) -> None:
        warnings = check_toi_reconciliation(
            skater_rows_by_player={1: [self._row(1000)]},
            skater_peers_by_id={
                1: self._peer(
                    1, name="A", team="DET", toi_seconds=1000 + TOI_RECONCILIATION_TOLERANCE_SECONDS
                )
            },
            goalie_rows_by_player={},
            goalie_peers_by_id={},
        )
        assert warnings == []

    def test_soft_warning_above_tolerance_but_below_hard_threshold(self) -> None:
        warnings = check_toi_reconciliation(
            skater_rows_by_player={1: [self._row(1000)]},
            skater_peers_by_id={1: self._peer(1, name="A", team="DET", toi_seconds=1030)},
            goalie_rows_by_player={},
            goalie_peers_by_id={},
        )
        assert len(warnings) == 1
        assert "A (id=1" in warnings[0]

    def test_hard_failure_above_the_hard_threshold(self) -> None:
        with pytest.raises(CompletenessError, match=r"A \(id=1"):
            check_toi_reconciliation(
                skater_rows_by_player={1: [self._row(1000)]},
                skater_peers_by_id={1: self._peer(1, name="A", team="DET", toi_seconds=5000)},
                goalie_rows_by_player={},
                goalie_peers_by_id={},
            )

    def test_any_game_missing_toi_skips_the_player_entirely(self) -> None:
        # An incomplete own-games TOI log would look like a false
        # undercount -- must not warn OR raise.
        warnings = check_toi_reconciliation(
            skater_rows_by_player={1: [self._row(1000), self._row(None)]},
            skater_peers_by_id={1: self._peer(1, name="A", team="DET", toi_seconds=5000)},
            goalie_rows_by_player={},
            goalie_peers_by_id={},
        )
        assert warnings == []

    def test_multi_team_season_tolerates_an_undercount(self) -> None:
        warnings = check_toi_reconciliation(
            skater_rows_by_player={1: [self._row(1000)]},
            skater_peers_by_id={1: self._peer(1, name="A", team="MTL,DET", toi_seconds=5000)},
            goalie_rows_by_player={},
            goalie_peers_by_id={},
        )
        assert warnings == []

    def test_multi_team_season_still_catches_an_impossible_overcount(self) -> None:
        with pytest.raises(CompletenessError, match="impossible"):
            check_toi_reconciliation(
                skater_rows_by_player={1: [self._row(5000)]},
                skater_peers_by_id={1: self._peer(1, name="A", team="MTL,DET", toi_seconds=3000)},
                goalie_rows_by_player={},
                goalie_peers_by_id={},
            )

    def test_skater_toi_tracked_false_skips_skaters_but_not_goalies(self) -> None:
        with pytest.raises(CompletenessError, match=r"goalie B \(id=2"):
            check_toi_reconciliation(
                # Would otherwise raise for skater A -- must be silently
                # skipped when skater TOI isn't tracked at all.
                skater_rows_by_player={1: [self._row(1000)]},
                skater_peers_by_id={1: self._peer(1, name="A", team="DET", toi_seconds=5000)},
                goalie_rows_by_player={2: [self._row(3600)]},
                goalie_peers_by_id={2: self._peer(2, name="B", team="DET", toi_seconds=9000)},
                skater_toi_tracked=False,
            )

    def test_player_missing_from_peer_table_is_silently_skipped(self) -> None:
        warnings = check_toi_reconciliation(
            skater_rows_by_player={1: [self._row(1000)]},
            skater_peers_by_id={},
            goalie_rows_by_player={},
            goalie_peers_by_id={},
        )
        assert warnings == []
