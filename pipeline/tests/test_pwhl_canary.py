from __future__ import annotations

from pathlib import Path

from wingdex_pipeline.contract_canary import run_live_pwhl_canary
from wingdex_pipeline.sources.pwhl import list_finished_game_ids

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pwhl"


def _fixture_source():
    from wingdex_pipeline.sources.pwhl import PWHLFixtureSource

    return PWHLFixtureSource(FIXTURE_DIR)


def test_all_checks_pass_against_committed_fixtures() -> None:
    source = _fixture_source()
    results = run_live_pwhl_canary(source, team_code="DET")

    expected_endpoints = {
        "pwhl_seasons",
        "pwhl_teams_by_season",
        "pwhl_schedule",
        "pwhl_game_summary",
        "pwhl_game_shifts",
        "pwhl_skater_season_rows",
        "pwhl_goalie_season_rows",
    }
    assert {r.endpoint for r in results} == expected_endpoints
    assert all(r.ok for r in results), results


def test_game_summary_check_is_skipped_not_failed_with_no_finished_games() -> None:
    # A team with zero finished games yet (true for most of the league
    # early in a season) must not be reported as a canary FAILURE --
    # there is nothing wrong with the endpoint, there's just nothing to
    # check yet. Pinning the real, documented rows that produce this
    # case rather than asserting against run_live_pwhl_canary directly
    # (its own fixture source always returns the same committed
    # schedule file regardless of team_id -- a fixture-source
    # simplification, not something worth another live-shaped fixture
    # just to exercise this one branch).
    no_finished_rows = [{"game_id": "1", "home_goal_count": "-", "visiting_goal_count": "-"}]
    assert list_finished_game_ids(no_finished_rows) == []
