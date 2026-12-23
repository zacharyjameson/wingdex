from __future__ import annotations

from pathlib import Path

import pytest

from wingdex_pipeline.peers import merge_pwhl_skater_peers, parse_pwhl_goalie_peers
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.pwhl import (
    FetchedGameShifts,
    PWHLFixtureSource,
    latest_regular_season,
    list_finished_game_ids,
    parse_game_shift_intervals,
    parse_game_summary,
    resolve_team_id,
    strip_jsonp,
    team_code_by_id,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pwhl"

# Real values from tests/fixtures/pwhl/gameshifts_373.json (same fixture
# test_pwhl_ingest.py reconciles against) -- not invented.
BARNES_TOI_SECONDS = 375
BIOTTI_TOI_SECONDS = 259
MARKOWSKI_TOI_SECONDS = 381


def _real_source() -> PWHLFixtureSource:
    return PWHLFixtureSource(FIXTURE_DIR)


class TestStripJsonp:
    def test_strips_the_wrapper(self) -> None:
        # The exact shape every real PWHL/HockeyTech response has
        # (docs/DATA-SOURCES.md section 2): a leading '(' and trailing
        # ')' around otherwise-valid JSON, with no callback= param ever
        # sent. Synthetic text here, but the wrapper shape itself is
        # real and confirmed live.
        assert strip_jsonp('({"a": 1})') == {"a": 1}

    def test_also_accepts_a_plain_unwrapped_body(self) -> None:
        # Confirmed live (2026-12-22): not every endpoint on this feed
        # wraps its response -- see strip_jsonp's docstring.
        assert strip_jsonp('{"a": 1}') == {"a": 1}


class TestLatestRegularSeason:
    def test_picks_the_highest_id_regular_season_row(self) -> None:
        source = _real_source()
        seasons = source.get_seasons()
        row = latest_regular_season(seasons)
        assert row["season_id"] == "11"
        assert "Regular Season" in row["season_name"]

    def test_ignores_preseason_rows(self) -> None:
        # Fixture deliberately includes a Pre-Season row alongside the
        # Regular Season one (see fixtures/pwhl/README.md) -- this is
        # the real regression case this test pins.
        rows = [
            {"season_id": "99", "season_name": "2027-28 Pre-Season"},
            {"season_id": "11", "season_name": "2026-27 Regular Season"},
        ]
        assert latest_regular_season(rows)["season_id"] == "11"

    def test_raises_if_no_regular_season_row_at_all(self) -> None:
        with pytest.raises(ValueError, match="Regular Season"):
            latest_regular_season([{"season_id": "1", "season_name": "Playoffs"}])


class TestResolveTeamId:
    def test_resolves_det_by_code(self) -> None:
        source = _real_source()
        teams = source.get_teams_by_season("11")
        assert resolve_team_id(teams, "DET") == "10"

    def test_raises_for_an_unknown_code(self) -> None:
        with pytest.raises(ValueError, match="BOGUS"):
            resolve_team_id([{"id": "1", "code": "DET"}], "BOGUS")

    def test_team_code_by_id_round_trips(self) -> None:
        source = _real_source()
        teams = source.get_teams_by_season("11")
        mapping = team_code_by_id(teams)
        assert mapping["10"] == "DET"
        assert mapping["4"] == "NY"


class TestListFinishedGameIds:
    def test_only_numeric_scores_count_as_finished(self) -> None:
        source = _real_source()
        schedule = source.get_schedule(team_id="10", season_id="11")
        # Fixture has one finished game (373) and one not-yet-played
        # game (386, real "-"/"-" scores) -- see fixtures/pwhl/README.md.
        assert list_finished_game_ids(schedule.rows) == [373]

    def test_dash_scores_are_never_finished(self) -> None:
        rows = [{"game_id": "1", "home_goal_count": "-", "visiting_goal_count": "-"}]
        assert list_finished_game_ids(rows) == []

    def test_negative_looking_dash_is_still_not_numeric(self) -> None:
        # "-" must never be mistaken for a negative number by a naive
        # strip('-').isdigit() check -- this is the exact string the
        # literal dash is, not "-1".
        rows = [{"game_id": "1", "home_goal_count": "-", "visiting_goal_count": "3"}]
        assert list_finished_game_ids(rows) == []


class TestParseGameSummary:
    def test_parses_home_team_perspective_and_validates(self) -> None:
        source = _real_source()
        teams = source.get_teams_by_season("11")
        code_by_id = team_code_by_id(teams)
        fetched = source.get_game_summary(373)

        doc = parse_game_summary(
            fetched,
            season="11",
            team_id="10",
            team_code="DET",
            team_code_by_id_map=code_by_id,
            fetched_at="2026-12-22T00:00:00Z",
        )
        doc_dict = doc.to_dict()
        validate_document(doc_dict, "game_player_stats.schema.json")

        assert doc_dict["game_id"] == 373
        assert doc_dict["game_date"] == "2026-12-12"
        assert doc_dict["team"] == "DET"
        assert doc_dict["opponent"] == "NY"
        assert doc_dict["home_away"] == "home"

    def test_skater_points_is_goals_plus_assists(self) -> None:
        # Real quirk (docs/DATA-SOURCES.md 2.4): this feed has no
        # top-level "points" field per skater per game at all, unlike
        # the league season-stats endpoint.
        source = _real_source()
        teams = source.get_teams_by_season("11")
        fetched = source.get_game_summary(373)
        doc = parse_game_summary(
            fetched,
            season="11",
            team_id="10",
            team_code="DET",
            team_code_by_id_map=team_code_by_id(teams),
            fetched_at="2026-12-22T00:00:00Z",
        )
        barnes = next(s for s in doc.skaters if s.name == "Cayla Barnes")
        assert barnes.goals == 0
        assert barnes.assists == 1
        assert barnes.points == 1
        # gamesummary alone never carries skater TOI (Phase C found it on
        # a separate view, gameshifts) -- parse_game_summary leaves this
        # None; merge_shifts_into_game_document fills it in afterward in
        # a separate enrichment pass (see test_pwhl_shifts.py).
        assert barnes.toi_seconds is None

    def test_zero_toi_backup_goalie_is_excluded(self) -> None:
        # Real, confirmed case: Alice Philbert dressed as backup,
        # seconds=0, never played -- same exclusion rule the NHL side
        # already applies to a zero-TOI goalie.
        source = _real_source()
        teams = source.get_teams_by_season("11")
        fetched = source.get_game_summary(373)
        doc = parse_game_summary(
            fetched,
            season="11",
            team_id="10",
            team_code="DET",
            team_code_by_id_map=team_code_by_id(teams),
            fetched_at="2026-12-22T00:00:00Z",
        )
        names = [g.name for g in doc.goalies]
        assert "Andrea Brändli" in names
        assert "Alice Philbert" not in names

    def test_raises_if_team_id_did_not_play_in_this_game(self) -> None:
        source = _real_source()
        teams = source.get_teams_by_season("11")
        fetched = source.get_game_summary(373)
        with pytest.raises(ValueError, match="did not play"):
            parse_game_summary(
                fetched,
                season="11",
                team_id="999",
                team_code="XXX",
                team_code_by_id_map=team_code_by_id(teams),
                fetched_at="2026-12-22T00:00:00Z",
            )


class TestMergePwhlSkaterPeers:
    def test_coerces_string_fields_to_the_right_types(self) -> None:
        source = _real_source()
        rows = source.get_skater_season_rows("11").rows
        peers = merge_pwhl_skater_peers(rows)
        watts = next(p for p in peers if p.name == "Daryl Watts")
        assert watts.games_played == 2
        assert watts.goals == 2
        assert watts.assists == 2
        assert watts.points == 4
        assert watts.position_group == "forward"
        assert watts.toi_seconds == 48 * 60 + 35

    def test_season_per_60_fields_are_computed_but_takeaway_diff_stays_none(self) -> None:
        # Phase C correction: season-level per-60 (points/shots/hits/
        # blocked_shots) was unnecessarily left None before -- the
        # season-aggregate TOI used here (ice_time_minutes_seconds) is
        # independent of gameshifts and was always available, so this
        # math was always safe; the old blanket None conflated the
        # genuinely-impossible GAME-level per-60 with this always-
        # possible SEASON-level per-60. takeaway_giveaway_diff stays
        # None -- no PWHL endpoint has been found exposing that stat at
        # all, any phase.
        source = _real_source()
        rows = source.get_skater_season_rows("11").rows
        peers = merge_pwhl_skater_peers(rows)
        watts = next(p for p in peers if p.name == "Daryl Watts")
        assert watts.points_per_60 == pytest.approx(4 / (48 * 60 + 35) * 3600, abs=0.01)
        assert all(p.takeaway_giveaway_diff is None for p in peers)

    def test_unclassifiable_position_is_skipped_not_fatal(self) -> None:
        # Synthetic row: a bare "F" position code was observed live
        # exactly once leaguewide (docs/DATA-SOURCES.md 2.9.3) but isn't
        # reproduced in the committed fixture snapshot -- this row is
        # NOT real data, just exercising the skip-with-warning path.
        rows = [
            {
                "player_id": "1",
                "name": "Synthetic Ambiguous Player",
                "team_code": "ZZZ",
                "position": "F",
                "games_played": "1",
                "goals": "0",
                "assists": "0",
                "points": "0",
                "shots": "0",
                "ice_time_minutes_seconds": "10:00",
            },
            {
                "player_id": "2",
                "name": "Real Winger",
                "team_code": "DET",
                "position": "LW",
                "games_played": "1",
                "goals": "1",
                "assists": "0",
                "points": "1",
                "shots": "2",
                "ice_time_minutes_seconds": "10:00",
            },
        ]
        peers = merge_pwhl_skater_peers(rows)
        assert len(peers) == 1
        assert peers[0].name == "Real Winger"


class TestParsePwhlGoaliePeers:
    def test_coerces_string_fields_and_uses_shots_not_shots_against_key(self) -> None:
        # Real field name quirk: the season goalie report's shots-against
        # total is keyed "shots", not "shots_against" (that name is only
        # used in the per-game gamesummary report) -- see
        # docs/DATA-SOURCES.md 2.7.
        source = _real_source()
        rows = source.get_goalie_season_rows("11").rows
        peers = parse_pwhl_goalie_peers(rows)
        brandli = next(p for p in peers if p.name == "Andrea Brändli")
        assert brandli.shots_against == 52
        assert brandli.saves == 45
        assert brandli.save_pct == 0.865
        assert brandli.toi_seconds == 123 * 60 + 41


class TestParseGameShiftIntervals:
    def _fetched_shifts(self) -> FetchedGameShifts:
        source = _real_source()
        return source.get_game_shifts(373)

    def test_real_fixture_reconciles_to_known_toi(self) -> None:
        fetched = self._fetched_shifts()
        intervals = parse_game_shift_intervals(
            fetched,
            game_id=373,
            home_team_code="DET",
            visitor_team_code="NY",
            tracked_team_code="DET",
            exclude_player_ids=set(),
        )
        totals: dict[int, int] = {}
        for i in intervals:
            totals[i.player_id] = totals.get(i.player_id, 0) + i.duration_seconds
        # Real values from tests/fixtures/pwhl/gameshifts_373.json,
        # same fixture test_pwhl_ingest.py already reconciles against.
        assert totals[196] == BARNES_TOI_SECONDS
        assert totals[254] == BIOTTI_TOI_SECONDS
        assert totals[219] == MARKOWSKI_TOI_SECONDS

    def test_regulation_periods_resolve_to_1200_second_length(self) -> None:
        fetched = self._fetched_shifts()
        intervals = parse_game_shift_intervals(
            fetched,
            game_id=373,
            home_team_code="DET",
            visitor_team_code="NY",
            tracked_team_code="DET",
            exclude_player_ids=set(),
        )
        for interval in intervals:
            assert interval.period in (1, 2, 3)
            assert 0 <= interval.start_seconds < interval.end_seconds <= 1200

    def test_tracked_vs_opponent_team_flag(self) -> None:
        fetched = self._fetched_shifts()
        intervals = parse_game_shift_intervals(
            fetched,
            game_id=373,
            home_team_code="DET",
            visitor_team_code="NY",
            tracked_team_code="DET",
            exclude_player_ids=set(),
        )
        det_intervals = [i for i in intervals if i.team == "DET"]
        ny_intervals = [i for i in intervals if i.team == "NY"]
        assert det_intervals and ny_intervals
        assert all(i.is_tracked_team for i in det_intervals)
        assert all(not i.is_tracked_team for i in ny_intervals)

    def test_excluded_player_ids_dropped(self) -> None:
        fetched = self._fetched_shifts()
        intervals = parse_game_shift_intervals(
            fetched,
            game_id=373,
            home_team_code="DET",
            visitor_team_code="NY",
            tracked_team_code="DET",
            exclude_player_ids={408},
        )
        assert all(i.player_id != 408 for i in intervals)

    def test_malformed_envelope_raises(self) -> None:
        bad = FetchedGameShifts(data={"nope": True}, raw_bytes=b"{}", source_endpoint="x")
        with pytest.raises(ValueError, match="Unexpected gameshifts envelope"):
            parse_game_shift_intervals(
                bad,
                game_id=1,
                home_team_code="DET",
                visitor_team_code="NY",
                tracked_team_code="DET",
                exclude_player_ids=set(),
            )
