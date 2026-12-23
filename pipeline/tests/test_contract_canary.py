from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.contract_canary import (
    CanaryCheckResult,
    ContractViolation,
    check_boxscore,
    check_goalie_summary_career_row,
    check_goalie_summary_rows,
    check_player_id_match,
    check_skater_realtime_career_row,
    check_skater_realtime_rows,
    check_skater_summary_career_row,
    check_skater_summary_rows,
    run_live_canary,
)
from wingdex_pipeline.sources.nhl import NHLFixtureSource

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "nhl"


def _rows(path: Path) -> list[dict]:
    return json.loads(path.read_text())["data"]


# Both the league-wide peer pull (skater_summary.json etc.) and every
# per-player career pull (career_skater_summary_<id>.json etc.) are the
# SAME report type/shape -- see contract_canary.py's module docstring --
# so one check function covers every fixture file for that report,
# found by glob rather than hardcoded so a newly-added fixture is
# automatically covered too.
SKATER_SUMMARY_FIXTURES = sorted(FIXTURE_DIR.glob("skater_summary.json")) + sorted(
    FIXTURE_DIR.glob("career_skater_summary_*.json")
)
SKATER_REALTIME_FIXTURES = sorted(FIXTURE_DIR.glob("skater_realtime.json")) + sorted(
    FIXTURE_DIR.glob("career_skater_realtime_*.json")
)
GOALIE_SUMMARY_FIXTURES = sorted(FIXTURE_DIR.glob("goalie_summary.json")) + sorted(
    FIXTURE_DIR.glob("career_goalie_summary_*.json")
)
BOXSCORE_FIXTURES = sorted(FIXTURE_DIR.glob("boxscore_*.json"))

# Defensive: if fixture filenames/layout ever change, fail loudly here
# rather than silently running zero parametrized cases (pytest would
# otherwise just skip an empty parametrize list without complaint).
assert SKATER_SUMMARY_FIXTURES, "no skater/summary fixtures found -- check FIXTURE_DIR/glob"
assert SKATER_REALTIME_FIXTURES, "no skater/realtime fixtures found -- check FIXTURE_DIR/glob"
assert GOALIE_SUMMARY_FIXTURES, "no goalie/summary fixtures found -- check FIXTURE_DIR/glob"
assert BOXSCORE_FIXTURES, "no boxscore fixtures found -- check FIXTURE_DIR/glob"


class TestEveryCommittedFixtureMatchesItsContract:
    @pytest.mark.parametrize("path", SKATER_SUMMARY_FIXTURES, ids=lambda p: p.name)
    def test_skater_summary(self, path: Path) -> None:
        check_skater_summary_rows(_rows(path))

    @pytest.mark.parametrize("path", SKATER_REALTIME_FIXTURES, ids=lambda p: p.name)
    def test_skater_realtime(self, path: Path) -> None:
        check_skater_realtime_rows(_rows(path))

    @pytest.mark.parametrize("path", GOALIE_SUMMARY_FIXTURES, ids=lambda p: p.name)
    def test_goalie_summary(self, path: Path) -> None:
        check_goalie_summary_rows(_rows(path))

    @pytest.mark.parametrize("path", BOXSCORE_FIXTURES, ids=lambda p: p.name)
    def test_boxscore(self, path: Path) -> None:
        check_boxscore(json.loads(path.read_text()))


class TestChecksActuallyHaveTeeth:
    """Negative tests: each check must raise ContractViolation, with a
    message naming the missing field, when a real fixture row has a
    required field removed -- proving these checks aren't vacuously
    true. Mutates an in-memory copy only; never writes to the fixture.
    """

    def test_skater_summary_missing_field_raises(self) -> None:
        rows = _rows(FIXTURE_DIR / "skater_summary.json")
        broken = [dict(rows[0])]
        del broken[0]["teamAbbrevs"]
        with pytest.raises(ContractViolation, match="teamAbbrevs"):
            check_skater_summary_rows(broken)

    def test_skater_summary_empty_rows_raises(self) -> None:
        with pytest.raises(ContractViolation, match="zero"):
            check_skater_summary_rows([])

    def test_skater_realtime_missing_player_id_raises(self) -> None:
        rows = _rows(FIXTURE_DIR / "skater_realtime.json")
        broken = [dict(rows[0])]
        del broken[0]["playerId"]
        with pytest.raises(ContractViolation, match="playerId"):
            check_skater_realtime_rows(broken)

    def test_goalie_summary_missing_field_raises(self) -> None:
        rows = _rows(FIXTURE_DIR / "goalie_summary.json")
        broken = [dict(rows[0])]
        del broken[0]["shotsAgainst"]
        with pytest.raises(ContractViolation, match="shotsAgainst"):
            check_goalie_summary_rows(broken)

    def test_boxscore_missing_player_group_raises(self) -> None:
        data = json.loads((FIXTURE_DIR / "boxscore_2026020521.json").read_text())
        del data["playerByGameStats"]["homeTeam"]["goalies"]
        with pytest.raises(ContractViolation, match="goalies"):
            check_boxscore(data)

    def test_boxscore_missing_top_level_field_raises(self) -> None:
        data = json.loads((FIXTURE_DIR / "boxscore_2026020521.json").read_text())
        del data["awayTeam"]
        with pytest.raises(ContractViolation, match="awayTeam"):
            check_boxscore(data)


class TestCareerRowChecksMatchTheConfirmedLiveAggregateShape:
    """The career (isAggregate=true, name-filtered) shape is NOT the
    same row shape as the league-wide per-season pull -- confirmed live
    2026-12-18 (docs/DATA-SOURCES.md 1.9.3): it has no `seasonId`/
    `teamAbbrevs` at all. These rows are built from the REAL field lists
    observed in that round's live responses (see the module's own
    docstrings), not from the older `career_*` fixture files, which
    predate the fix and still have the stale per-season shape -- using
    those here would defeat the point of this test class.
    """

    def _real_skater_summary_career_row(self, player_id: int = 8482078) -> dict:
        return {
            "assists": 196,
            "evGoals": 61,
            "evPoints": 196,
            "faceoffWinPct": 0.41,
            "gameWinningGoals": 12,
            "gamesPlayed": 400,
            "goals": 134,
            "lastName": "Raymond",
            "otGoals": 2,
            "penaltyMinutes": 60,
            "playerId": player_id,
            "plusMinus": 10,
            "points": 330,
            "pointsPerGame": 0.825,
            "positionCode": "C",
            "ppGoals": 40,
            "ppPoints": 100,
            "shGoals": 0,
            "shPoints": 0,
            "shootingPct": 0.12,
            "shootsCatches": "L",
            "shots": 846,
            "skaterFullName": "Lucas Raymond",
            "timeOnIcePerGame": 1091.19,
        }

    def _real_skater_realtime_career_row(self, player_id: int = 8482078) -> dict:
        return {
            "blockedShots": 134,
            "blockedShotsPer60": 0.8,
            "emptyNetAssists": 1,
            "emptyNetGoals": 2,
            "emptyNetPoints": 3,
            "firstGoals": 10,
            "gamesPlayed": 400,
            "giveaways": 300,
            "giveawaysPer60": 1.6,
            "hits": 259,
            "hitsPer60": 1.4,
            "missedShots": 150,
            "otGoals": 2,
            "playerId": player_id,
            "positionCode": "C",
            "shootsCatches": "L",
            "shotAttemptsBlocked": 50,
            "skaterFullName": "Lucas Raymond",
            "takeaways": 120,
            "takeawaysPer60": 0.65,
            "timeOnIcePerGame": 1091.19,
            "totalShotAttempts": 1200,
        }

    def _real_goalie_summary_career_row(self, player_id: int = 8476434) -> dict:
        return {
            "assists": 2,
            "gamesPlayed": 563,
            "gamesStarted": 540,
            "goalieFullName": "John Gibson",
            "goals": 0,
            "goalsAgainst": 1550,
            "goalsAgainstAverage": 2.72,
            "lastName": "Gibson",
            "losses": 220,
            "otLosses": 40,
            "penaltyMinutes": 10,
            "playerId": player_id,
            "points": 2,
            "savePct": 0.905,
            "saves": 14700,
            "shootsCatches": "L",
            "shotsAgainst": 16250,
            "shutouts": 20,
            "ties": 0,
            "timeOnIce": 1919083,
            "wins": 270,
        }

    def test_skater_summary_career_row_passes_without_season_or_team_fields(self) -> None:
        check_skater_summary_career_row([self._real_skater_summary_career_row()])

    def test_skater_summary_career_row_missing_field_raises(self) -> None:
        row = self._real_skater_summary_career_row()
        del row["timeOnIcePerGame"]
        with pytest.raises(ContractViolation, match="timeOnIcePerGame"):
            check_skater_summary_career_row([row])

    def test_skater_summary_career_row_empty_raises(self) -> None:
        with pytest.raises(ContractViolation, match="zero"):
            check_skater_summary_career_row([])

    def test_skater_realtime_career_row_passes_without_season_field(self) -> None:
        check_skater_realtime_career_row([self._real_skater_realtime_career_row()])

    def test_skater_realtime_career_row_missing_field_raises(self) -> None:
        row = self._real_skater_realtime_career_row()
        del row["blockedShots"]
        with pytest.raises(ContractViolation, match="blockedShots"):
            check_skater_realtime_career_row([row])

    def test_goalie_summary_career_row_passes_without_season_or_team_fields(self) -> None:
        check_goalie_summary_career_row([self._real_goalie_summary_career_row()])

    def test_goalie_summary_career_row_missing_field_raises(self) -> None:
        row = self._real_goalie_summary_career_row()
        del row["timeOnIce"]
        with pytest.raises(ContractViolation, match="timeOnIce"):
            check_goalie_summary_career_row([row])

    def test_player_id_match_passes_when_requested_player_is_in_the_rows(self) -> None:
        check_player_id_match([self._real_skater_summary_career_row(8482078)], 8482078, context="t")

    def test_player_id_match_raises_on_empty_rows(self) -> None:
        with pytest.raises(ContractViolation, match="zero"):
            check_player_id_match([], 8482078, context="t")

    def test_player_id_match_raises_when_no_row_matches(self) -> None:
        # The real risk this name-filtered shape introduces (see
        # docs/DATA-SOURCES.md 1.9.3's "name-filter risk" note): a
        # `likeIgnoreCase "%name%"` substring match could in principle
        # return rows for someone else entirely.
        with pytest.raises(ContractViolation, match="no row matched"):
            check_player_id_match([self._real_skater_summary_career_row(999999)], 8482078, context="t")


class TestRunLiveCanaryAgainstFixtures:
    """`run_live_canary` against the fixture source -- exercises the
    same wiring the live canary uses (one call per report-type x
    query-shape combination: league-wide AND career, separately, per
    report), without any network. A real live run is not something to
    automate in the offline test suite (see cli.py's `canary` subcommand
    for the on-demand live path) -- this just proves the plumbing
    (never raises past _try, reports one CanaryCheckResult per check)
    works end to end.
    """

    EXPECTED_ENDPOINTS = {
        "boxscore",
        "skater_summary_league_wide",
        "skater_summary_career",
        "skater_realtime_league_wide",
        "skater_realtime_career",
        "goalie_summary_league_wide",
        "goalie_summary_career",
    }

    def test_all_checks_pass_against_committed_fixtures(self) -> None:
        source = NHLFixtureSource(FIXTURE_DIR)
        results = run_live_canary(
            source,
            sample_player_id=8481523,
            sample_player_name="Kirby Dach",
            sample_goalie_id=8480193,
            sample_goalie_name="Daniil Tarasov",
            sample_game_id=2026020521,
            sample_season="20262027",
        )
        assert {r.endpoint for r in results} == self.EXPECTED_ENDPOINTS
        assert all(r.ok for r in results), results

    def test_never_raises_even_when_a_lookup_fails(self) -> None:
        # An unknown player_id against the fixture source raises
        # FileNotFoundError deep inside NHLFixtureSource -- run_live_canary
        # must catch that (like any other failure) and report it as a
        # failed CanaryCheckResult, not let it propagate and take down
        # every other check with it.
        source = NHLFixtureSource(FIXTURE_DIR)
        results = run_live_canary(
            source,
            sample_player_id=999999999,
            sample_player_name="Nobody Real",
            sample_goalie_id=8480193,
            sample_goalie_name="Daniil Tarasov",
            sample_game_id=2026020521,
            sample_season="20262027",
        )
        by_endpoint = {r.endpoint: r for r in results}
        # Only the CAREER (playerId-filtered) skater checks use the bad
        # sample_player_id, so only those two fail -- the league-wide
        # skater checks use sample_season instead and are unaffected.
        assert by_endpoint["skater_summary_career"].ok is False
        assert by_endpoint["skater_realtime_career"].ok is False
        assert isinstance(by_endpoint["skater_summary_career"], CanaryCheckResult)
        assert by_endpoint["skater_summary_league_wide"].ok is True
        assert by_endpoint["skater_realtime_league_wide"].ok is True
        # The unrelated checks (different sample id / different call
        # entirely) still ran and still passed -- one bad endpoint
        # doesn't take down the others.
        assert by_endpoint["boxscore"].ok is True
        assert by_endpoint["goalie_summary_career"].ok is True
        assert by_endpoint["goalie_summary_league_wide"].ok is True
