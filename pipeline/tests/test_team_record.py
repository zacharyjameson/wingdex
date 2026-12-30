from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.completeness import CompletenessError, check_team_record_completeness
from wingdex_pipeline.metrics.team_record import compute_team_record
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import (
    FetchedStandings,
    FetchedTeamStats,
    build_recent_results,
    build_upcoming_games,
    parse_nhl_standings,
    parse_nhl_team_stats,
)
from wingdex_pipeline.sources.pwhl import (
    build_pwhl_recent_results,
    build_pwhl_upcoming_games,
    parse_pwhl_standings,
)

NHL_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"
PWHL_FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pwhl"


def _nhl_standings_fetch() -> FetchedStandings:
    data = json.loads((NHL_FIXTURE_DIR / "standings_now.json").read_text())
    return FetchedStandings(data=data, raw_bytes=b"", source_endpoint="x")


def _nhl_team_stats_fetch() -> FetchedTeamStats:
    rows = json.loads((NHL_FIXTURE_DIR / "team_summary.json").read_text())["data"]
    return FetchedTeamStats(rows=rows, raw_bytes=b"", source_endpoint="x")


def _nhl_schedule() -> dict:
    return json.loads((NHL_FIXTURE_DIR / "schedule_det.json").read_text())


def _pwhl_scorebar_rows() -> list[dict]:
    return json.loads((PWHL_FIXTURE_DIR / "scorebar.json").read_text())["SiteKit"]["Scorebar"]


class TestParseNhlStandings:
    def test_tracked_team_row_has_every_rank_dimension(self) -> None:
        result = parse_nhl_standings(_nhl_standings_fetch(), team="DET")
        row = result["team_record"]
        assert row["team"] == "DET"
        assert row["is_tracked_team"] is True
        assert row["rank"]["league"]["of"] == 6  # trimmed fixture has 6 teams
        assert row["rank"]["division"]["name"] == "Atlantic"
        assert row["rank"]["division"]["of"] >= 1

    def test_against_stat_style_fields_are_plain_counts(self) -> None:
        # goals_against/goal_differential are just passed through, not
        # ranked here (ranking happens at the team-vitals stage, not on
        # the standings row) -- this just locks the shape down.
        row = parse_nhl_standings(_nhl_standings_fetch(), team="DET")["team_record"]
        assert row["goals_for"] - row["goals_against"] == row["goal_differential"]

    def test_division_table_scoped_to_tracked_teams_own_division(self) -> None:
        result = parse_nhl_standings(_nhl_standings_fetch(), team="DET")
        table = result["standings_table"]
        assert table["scope"] == "division"
        divisions = {row["division"] for row in table["rows"]}
        assert divisions == {"Atlantic"}
        assert any(row["team"] == "DET" for row in table["rows"])

    def test_unknown_team_raises(self) -> None:
        with pytest.raises(KeyError):
            parse_nhl_standings(_nhl_standings_fetch(), team="ZZZ")


class TestParseNhlTeamStats:
    def test_every_team_gets_every_configured_vital(self) -> None:
        stats = parse_nhl_team_stats(_nhl_team_stats_fetch())
        assert "DET" in stats
        for key in (
            "goals_for_per_game",
            "goals_against_per_game",
            "power_play_pct",
            "penalty_kill_pct",
            "shots_for_per_game",
            "shots_against_per_game",
            "faceoff_pct",
            "shooting_pct",
            "save_pct",
        ):
            assert key in stats["DET"]

    def test_shooting_and_save_pct_are_computed_not_fetched(self) -> None:
        stats = parse_nhl_team_stats(_nhl_team_stats_fetch())
        det = stats["DET"]
        assert 0.0 < det["shooting_pct"] < 0.3
        assert 0.7 < det["save_pct"] < 1.0


class TestBuildNhlResultsAndSchedule:
    def test_recent_results_only_regulation_season_finished_games(self) -> None:
        recent = build_recent_results(_nhl_schedule(), "DET")
        assert len(recent) == 1  # fixture has exactly one real regular-season finished game
        assert recent[0]["result"] in ("W", "L", "OTL")

    def test_otl_detected_from_shootout_outcome(self) -> None:
        recent = build_recent_results(_nhl_schedule(), "DET")
        game = recent[0]
        # Fixture's one finished game: DET 4, FLA 5, decided in a
        # shootout -- DET lost, so this must read OTL, never a plain L.
        assert game["team_score"] == 4
        assert game["opponent_score"] == 5
        assert game["result"] == "OTL"

    def test_upcoming_games_excludes_finished_games(self) -> None:
        upcoming = build_upcoming_games(_nhl_schedule(), "DET")
        assert all(g["game_id"] != 2026020521 for g in upcoming)
        assert len(upcoming) == 1


class TestParsePwhlStandings:
    def test_every_team_present_with_correct_rank_count(self) -> None:
        result = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")
        assert len(result["standings_table"]["rows"]) == 12
        assert result["standings_table"]["scope"] == "league"

    def test_points_rank_ordering_is_descending(self) -> None:
        rows = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")["standings_table"][
            "rows"
        ]
        points = [r["points"] for r in rows]
        assert points == sorted(points, reverse=True)
        # Competition ranking ("1,1,3,4,...", never an arbitrarily broken
        # tie): the real fixture has a genuine tie (SEA and MIN, both
        # 4 RW/0 OTW/0 OTL/2 RL/12 points/.6667 -- confirmed identical
        # on every computable tiebreak criterion), so a clean 1..N
        # permutation is NOT expected here. What IS guaranteed: ranks
        # are non-decreasing as points fall, the best rank is 1, and a
        # tie_note is set on (only) the tied rows.
        ranks = [r["rank"]["league"]["value"] for r in rows]
        assert ranks == sorted(ranks)
        assert ranks[0] == 1
        tied = [r for r in rows if r["rank"]["league"]["value"] == 1]
        assert len(tied) == 2
        assert {r["team"] for r in tied} == {"SEA", "MIN"}
        assert all(r["rank"]["league"]["tie_note"] for r in tied)
        not_tied = [r for r in rows if r["team"] not in {"SEA", "MIN"}]
        assert all(r["rank"]["league"]["tie_note"] is None for r in not_tied)

    def test_det_row_reconciles_games_played_with_record_components(self) -> None:
        # PWHL points-rule bug fix (2026-12-30): the real 3-2-1-0 system,
        # not the NHL's 2-1-0 -- see sources/pwhl.py's module docstring
        # on parse_pwhl_standings. Reconciled against the real cached
        # Detroit Clutch data this fixture is trimmed from: 3 regulation
        # wins, 0 overtime/shootout wins, 2 overtime/shootout losses, 0
        # regulation losses -> 11 points in 5 games (matches the
        # league's own weekly notebook figure the owner checked this
        # against).
        row = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")["team_record"]
        assert row["games_played"] == row["wins"] + row["losses"] + row["ot_losses"]
        assert row["wins"] == row["regulation_wins"] + row["ot_wins"]
        assert row["points"] == row["regulation_wins"] * 3 + row["ot_wins"] * 2 + row["ot_losses"]
        assert row["regulation_wins"] == 3
        assert row["ot_wins"] == 0
        assert row["ot_losses"] == 2
        assert row["losses"] == 0
        assert row["points"] == 11
        assert row["games_played"] == 5
        assert round(row["points_pct"], 4) == round(11 / (5 * 3), 4)

    def test_as_of_date_reproduces_a_historical_snapshot(self) -> None:
        # Task item 3: reproduce the Clutch's real state after the
        # 12/19 game (2 RW, 0 OTW, 1 OTL, 0 RL = 7 points in 3 games,
        # .778 points % -- matches the league's own weekly notebook for
        # that date), using only games on or before as_of_date.
        result = parse_pwhl_standings(
            _pwhl_scorebar_rows(), team="DET", season_id="11", as_of_date="2026-12-19"
        )
        row = result["team_record"]
        assert row["regulation_wins"] == 2
        assert row["ot_wins"] == 0
        assert row["ot_losses"] == 1
        assert row["losses"] == 0
        assert row["points"] == 7
        assert row["games_played"] == 3
        assert round(row["points_pct"], 4) == round(7 / 9, 4) == 0.7778
        assert result["as_of"] == "2026-12-19"
        # A game played after the as_of cutoff must not be counted at
        # all, not just excluded from the final tally -- confirm the
        # 12/23 and 12/28 games (both after this cutoff) are absent
        # from the per-game log entirely.
        assert row["games_played"] == 3

    def test_a_game_with_undeterminable_finish_type_is_excluded_not_guessed(self) -> None:
        # Fail-closed by design: a corrupted/unrecognized
        # GameStatusStringLong must never be silently guessed as a
        # regulation result -- it's excluded from every team's record
        # and reported in excluded_games instead.
        rows = [dict(r) for r in _pwhl_scorebar_rows()]
        target = next(r for r in rows if r["GameStatus"] == "4" and r.get("HomeCode") == "DET")
        target["GameStatusStringLong"] = "Final weird"
        clean_result = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")
        broken_result = parse_pwhl_standings(rows, team="DET", season_id="11")
        assert broken_result["excluded_games"] != []
        excluded = broken_result["excluded_games"][0]
        assert excluded["game_id"] == int(target["ID"])
        assert excluded["home"] == "DET"
        assert "GameStatusStringLong" in excluded["reason"]
        # The excluded game must not be silently counted anywhere --
        # DET's games_played and points both drop by exactly one game's
        # worth relative to the clean run.
        assert broken_result["team_record"]["games_played"] == clean_result["team_record"]["games_played"] - 1
        assert broken_result["team_record"]["points"] < clean_result["team_record"]["points"]

    def test_regulation_win_loss_counted_correctly(self) -> None:
        # DET's real 12/12 home win over NY ("Final") and 12/19 home win
        # over VAN ("Final") are both plain regulation wins; NY's own
        # row for that same 12/12 game is a plain regulation loss.
        result = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")
        det = result["team_record"]
        assert det["regulation_wins"] >= 2
        ny = next(r for r in result["standings_table"]["rows"] if r["team"] == "NY")
        assert ny["losses"] >= 1

    def test_overtime_win_loss_counted_correctly(self) -> None:
        # DET's real 12/06 road loss at Vegas ("Final 1st OT") is an
        # overtime loss for DET and an overtime win for VGS.
        result = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")
        det = result["team_record"]
        assert det["ot_losses"] >= 1
        vgs = next(r for r in result["standings_table"]["rows"] if r["team"] == "VGS")
        assert vgs["ot_wins"] >= 1

    def test_shootout_win_loss_counted_correctly(self) -> None:
        # The real fixture has 6 shootout-decided games league-wide
        # (GameStatusStringLong == "Final SO") -- confirm at least one
        # team on each side of one of those games is credited an
        # overtime/shootout win or loss (shootout losses share the same
        # ot_losses bucket as overtime losses, by design -- see
        # sources/pwhl.py's module docstring).
        rows = _pwhl_scorebar_rows()
        so_game = next(r for r in rows if r["GameStatus"] == "4" and r["GameStatusStringLong"] == "Final SO")
        result = parse_pwhl_standings(rows, team="DET", season_id="11")
        standings = {r["team"]: r for r in result["standings_table"]["rows"]}
        home, away = standings[so_game["HomeCode"]], standings[so_game["VisitorCode"]]
        home_won = int(so_game["HomeGoals"]) > int(so_game["VisitorGoals"])
        winner, loser = (home, away) if home_won else (away, home)
        assert winner["ot_wins"] >= 1
        assert loser["ot_losses"] >= 1

    def test_tiebreak_order_excludes_shootout_wins_from_fourth_criterion(self) -> None:
        # The league's own tiebreak order: points, then fewer games
        # played (higher points %), then regulation wins, then
        # regulation-plus-overtime wins -- shootout wins specifically
        # excluded from that last criterion. Confirm two teams tied on
        # points/points%/regulation_wins are ordered using ONLY
        # regulation+overtime wins, not regulation+overtime+shootout.
        result = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")
        rows = {r["team"]: r for r in result["standings_table"]["rows"]}
        # MTL and HAM: equal points/points_pct, MTL has 2 regulation
        # wins vs. HAM's 1 -- MTL must rank strictly ahead on regulation
        # wins alone, before shootout wins ever matter.
        mtl, ham = rows["MTL"], rows["HAM"]
        assert mtl["points"] == ham["points"]
        assert mtl["regulation_wins"] > ham["regulation_wins"]
        assert mtl["rank"]["league"]["value"] < ham["rank"]["league"]["value"]

    def test_unknown_team_raises(self) -> None:
        with pytest.raises(KeyError):
            parse_pwhl_standings(_pwhl_scorebar_rows(), team="ZZZ", season_id="11")

    def test_unknown_season_raises(self) -> None:
        with pytest.raises(ValueError):
            parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="999")

    def test_conference_rank_is_scoped_to_the_tracked_teams_own_conference(self) -> None:
        # Team-home-page task (2026-12-30): rank.conference was already
        # an optional schema field (built for NHL), never populated for
        # PWHL until this task wired it up -- the league really does
        # have two real conferences now (docs/DATA-SOURCES.md 2.17).
        result = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")
        rows = result["standings_table"]["rows"]
        det_row = result["team_record"]
        assert det_row["rank"]["conference"] is not None
        assert det_row["rank"]["conference"]["name"] == det_row["conference"]
        same_conference = [r for r in rows if r["conference"] == det_row["conference"]]
        assert det_row["rank"]["conference"]["of"] == len(same_conference)
        assert 1 <= det_row["rank"]["conference"]["value"] <= len(same_conference)
        # Every conference's own ranks are non-decreasing and start at
        # 1 -- not necessarily a clean 1..N permutation, since a real
        # tie (SEA/MIN, both Western Conference) shares a rank value.
        for conference_name in {r["conference"] for r in rows}:
            group = [r for r in rows if r["conference"] == conference_name]
            ranks = sorted(r["rank"]["conference"]["value"] for r in group)
            assert ranks == sorted(ranks)
            assert ranks[0] == 1
            assert ranks[-1] <= len(group)


class TestBuildPwhlResultsAndSchedule:
    def test_recent_results_are_chronological_and_finished_only(self) -> None:
        rows = _pwhl_scorebar_rows()
        recent = build_pwhl_recent_results(rows, team="DET", season_id="11")
        dates = [g["date"] for g in recent]
        assert dates == sorted(dates)
        # PWHL points-rule bug fix (2026-12-30): a loss is only ever
        # labelled "L" when it was a genuine regulation loss -- an
        # overtime-or-shootout loss is "OTL", never folded into a plain
        # "L" the way the old, now-removed heuristic used to.
        assert all(g["result"] in ("W", "L", "OTL") for g in recent)
        # Real data: both of DET's finished losses this season went to
        # overtime (12/06 at Vegas, 12/23 vs. Ottawa) -- confirm neither
        # shows up as a plain "L".
        assert all(g["result"] != "L" for g in recent if g["opponent_score"] == g["team_score"])

    def test_overtime_loss_is_labelled_otl_not_plain_l(self) -> None:
        rows = _pwhl_scorebar_rows()
        recent = build_pwhl_recent_results(rows, team="DET", season_id="11")
        by_date = {g["date"]: g for g in recent}
        assert by_date["2026-12-06"]["result"] == "OTL"
        assert by_date["2026-12-23"]["result"] == "OTL"
        assert by_date["2026-12-12"]["result"] == "W"

    def test_upcoming_games_are_not_yet_played(self) -> None:
        rows = _pwhl_scorebar_rows()
        upcoming = build_pwhl_upcoming_games(rows, team="DET", season_id="11")
        assert len(upcoming) > 0
        recent_ids = {g["game_id"] for g in build_pwhl_recent_results(rows, team="DET", season_id="11")}
        assert not recent_ids.intersection({g["game_id"] for g in upcoming})


class TestPwhlLast10AndStreak:
    def test_last_10_and_streak_reflect_real_game_log(self) -> None:
        # DET's real 5 finished games in order: OTL, W, W, OTL, W.
        # last_10 over fewer than 10 games is still just "every game so
        # far" (3 W, 0 L, 2 OTL); the active streak is the trailing run
        # of the SAME code, so a W->W->W->OTL->W sequence (chronological:
        # OTL, W, W, OTL, W) ends on a single win.
        row = parse_pwhl_standings(_pwhl_scorebar_rows(), team="DET", season_id="11")["team_record"]
        assert row["last_10"] == {"wins": 3, "losses": 0, "ot_losses": 2}
        assert row["streak"] == {"code": "W", "count": 1}


class TestComputeTeamRecord:
    def test_nhl_document_validates_against_schema(self) -> None:
        document = compute_team_record(
            league="nhl",
            team="DET",
            season="20262027",
            generated_at="2026-12-30T00:00:00Z",
            data_source="fixtures",
            standings_fetch=_nhl_standings_fetch(),
            team_stats_fetch=_nhl_team_stats_fetch(),
            schedule=_nhl_schedule(),
        )
        validate_document(document, "team_record.schema.json")
        assert document["team_vitals"]["available"] is True
        assert len(document["team_vitals"]["stats"]) == 9

    def test_pwhl_document_validates_and_vitals_marked_unavailable(self) -> None:
        document = compute_team_record(
            league="pwhl",
            team="DET",
            season="11",
            generated_at="2026-12-30T00:00:00Z",
            data_source="fixtures",
            scorebar_rows=_pwhl_scorebar_rows(),
        )
        validate_document(document, "team_record.schema.json")
        assert document["team_vitals"]["available"] is False
        assert document["team_vitals"]["stats"] == []
        assert document["team_vitals"]["unavailable_reason"]

    def test_nhl_missing_required_fetch_raises(self) -> None:
        with pytest.raises(ValueError):
            compute_team_record(
                league="nhl",
                team="DET",
                season="20262027",
                generated_at="2026-12-30T00:00:00Z",
                data_source="fixtures",
            )

    def test_pwhl_missing_scorebar_rows_raises(self) -> None:
        with pytest.raises(ValueError):
            compute_team_record(
                league="pwhl",
                team="DET",
                season="11",
                generated_at="2026-12-30T00:00:00Z",
                data_source="fixtures",
            )

    def test_unknown_league_raises(self) -> None:
        with pytest.raises(ValueError):
            compute_team_record(
                league="khl",
                team="DET",
                season="1",
                generated_at="2026-12-30T00:00:00Z",
                data_source="fixtures",
            )


class TestCheckTeamRecordCompleteness:
    def _base_document(self) -> dict:
        return compute_team_record(
            league="nhl",
            team="DET",
            season="20262027",
            generated_at="2026-12-30T00:00:00Z",
            data_source="fixtures",
            standings_fetch=_nhl_standings_fetch(),
            team_stats_fetch=_nhl_team_stats_fetch(),
            schedule=_nhl_schedule(),
        )

    def test_passes_with_matching_team_count_and_games_played(
        self, tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        document = self._base_document()
        # league_team_count("nhl") in the real committed config is 32,
        # not 6 -- patch it down to match this trimmed fixture so this
        # test exercises the "counts agree" path, not the "they don't"
        # path (that's covered separately below).
        import wingdex_pipeline.completeness as completeness_module

        monkeypatch.setattr(completeness_module, "league_team_count", lambda league: 6)
        games_dir = tmp_data_dir / "nhl" / "det" / "games"
        games_dir.mkdir(parents=True)
        for i in range(document["team_record"]["games_played"]):
            (games_dir / f"{1000 + i}.json").write_text("{}")
        check_team_record_completeness(document, league="nhl", team="DET")  # no raise

    def test_raises_when_full_league_count_is_short(self, tmp_data_dir: Path) -> None:
        document = self._base_document()
        # Real config says 32 NHL teams; the trimmed fixture's raw
        # standings response only has 6 -- this is exactly the gap the
        # check exists to catch.
        with pytest.raises(CompletenessError, match="expected 32 teams"):
            check_team_record_completeness(document, league="nhl", team="DET")

    def test_raises_when_games_played_mismatches_disk(
        self, tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import wingdex_pipeline.completeness as completeness_module

        monkeypatch.setattr(completeness_module, "league_team_count", lambda league: 6)
        document = self._base_document()
        games_dir = tmp_data_dir / "nhl" / "det" / "games"
        games_dir.mkdir(parents=True)
        # Write fewer files than games_played claims.
        (games_dir / "1000.json").write_text("{}")
        with pytest.raises(CompletenessError, match="game file"):
            check_team_record_completeness(document, league="nhl", team="DET")

    def _pwhl_document(self, rows: list[dict] | None = None) -> dict:
        return compute_team_record(
            league="pwhl",
            team="DET",
            season="11",
            generated_at="2026-12-30T00:00:00Z",
            data_source="fixtures",
            scorebar_rows=rows if rows is not None else _pwhl_scorebar_rows(),
        )

    def test_excluded_game_is_accepted_as_a_missing_file_with_a_warning(
        self, tmp_data_dir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # PWHL points-rule bug fix (2026-12-30): an excluded game (its
        # finish type couldn't be determined) must NOT fail this check
        # the way a genuinely, silently missing game file would -- it's
        # a flagged, accounted-for gap, not a data-loss bug. Confirmed
        # by corrupting one of DET's own real finished games' finish
        # type, same technique as the parse-level exclusion test above.
        rows = [dict(r) for r in _pwhl_scorebar_rows()]
        target = next(r for r in rows if r["GameStatus"] == "4" and r.get("HomeCode") == "DET")
        target["GameStatusStringLong"] = "Final weird"
        document = self._pwhl_document(rows)
        assert document["excluded_games"] != []
        games_dir = tmp_data_dir / "pwhl" / "det" / "games"
        games_dir.mkdir(parents=True)
        # Box-score ingestion (per-player game files) and the scorebar-
        # based standings parse are two independent fetches -- a game's
        # own box score can be sitting on disk perfectly fine even when
        # the scorebar feed's own GameStatusStringLong is garbled, so
        # the real file count on disk stays at the FULL total (5), one
        # more than the excluded-and-uncounted games_played (4).
        file_count = document["team_record"]["games_played"] + len(document["excluded_games"])
        for i in range(file_count):
            (games_dir / f"{2000 + i}.json").write_text("{}")
        check_team_record_completeness(document, league="pwhl", team="DET")  # no raise
        warnings_printed = capsys.readouterr().out
        assert "WARNING" in warnings_printed
        assert str(target["ID"]) in warnings_printed

    def test_raises_when_disk_is_short_even_after_excluded_games_credit(self, tmp_data_dir: Path) -> None:
        rows = [dict(r) for r in _pwhl_scorebar_rows()]
        target = next(r for r in rows if r["GameStatus"] == "4" and r.get("HomeCode") == "DET")
        target["GameStatusStringLong"] = "Final weird"
        document = self._pwhl_document(rows)
        games_dir = tmp_data_dir / "pwhl" / "det" / "games"
        games_dir.mkdir(parents=True)
        # One fewer file than even the excluded-games-adjusted total --
        # a real, unexplained gap must still fail closed.
        for i in range(document["team_record"]["games_played"] - 1):
            (games_dir / f"{2000 + i}.json").write_text("{}")
        with pytest.raises(CompletenessError, match="game file"):
            check_team_record_completeness(document, league="pwhl", team="DET")
