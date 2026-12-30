from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.cli import build_pwhl_source, build_source, main
from wingdex_pipeline.io_paths import (
    game_file_path,
    goalie_peers_path,
    league_capabilities_output_path,
    player_doc_path,
    skater_peers_path,
    team_summary_path,
)


def test_run_against_fixtures_end_to_end(tmp_data_dir: Path) -> None:
    exit_code = main(["run", "--source", "fixtures", "--team", "DET"])
    assert exit_code == 0

    assert league_capabilities_output_path().exists()
    assert game_file_path("nhl", "DET", 2026020521).exists()

    skater_path = skater_peers_path("nhl", "20262027")
    goalie_path = goalie_peers_path("nhl", "20262027")
    assert skater_path.exists()
    assert goalie_path.exists()

    with skater_path.open() as f:
        skater_doc = json.load(f)
    assert skater_doc["min_sample"]["skater_toi_seconds"] == 9000
    assert len(skater_doc["players"]) == 5

    with goalie_path.open() as f:
        goalie_doc = json.load(f)
    assert len(goalie_doc["players"]) == 3

    # Per-player metrics stage: one file per player who actually appeared
    # in a DET game file (Kirby Dach, the real mid-season MTL->DET trade).
    dach_path = player_doc_path("nhl", 8481523)
    assert dach_path.exists()
    with dach_path.open() as f:
        dach_doc = json.load(f)
    assert dach_doc["multi_team_season"] is True
    assert dach_doc["games_played_with_team"] == 1


def test_running_twice_is_idempotent_for_games(tmp_data_dir: Path, capsys) -> None:
    main(["run", "--source", "fixtures", "--team", "DET"])
    capsys.readouterr()
    main(["run", "--source", "fixtures", "--team", "DET"])
    out = capsys.readouterr().out
    assert "wrote 0 new game(s), skipped 1 already-ingested game(s)" in out


class TestBuildSource:
    def test_live_without_max_calls_uses_the_session_default(self) -> None:
        source = build_source("live")
        assert source._http._max_calls_per_run == 300

    def test_live_with_max_calls_caps_the_session(self) -> None:
        source = build_source("live", max_calls=70)
        assert source._http._max_calls_per_run == 70

    def test_fixtures_ignores_max_calls(self) -> None:
        # No RateLimitedSession at all for fixtures -- nothing to cap.
        source = build_source("fixtures", max_calls=70)
        assert not hasattr(source, "_http")


def test_defaults_to_fixtures_source_and_det_team(tmp_data_dir: Path) -> None:
    exit_code = main(["run"])
    assert exit_code == 0
    assert game_file_path("nhl", "DET", 2026020521).exists()


def test_max_calls_flag_is_accepted_and_ignored_for_fixtures(tmp_data_dir: Path) -> None:
    # --max-calls only matters for --source live (RateLimitedSession's
    # budget); against fixtures there's no network call to cap, so this
    # just confirms the flag parses and the run still succeeds.
    exit_code = main(["run", "--source", "fixtures", "--team", "DET", "--max-calls", "70"])
    assert exit_code == 0
    assert game_file_path("nhl", "DET", 2026020521).exists()


class TestJsonSummaryFlag:
    """`--json-summary` (scripts/refresh.sh's status-file source, see
    docs/OPERATIONS.md) against --source fixtures: no RateLimitedSession
    exists for a fixture run, so calls_used is expected to be null --
    the live-call-count path itself is covered by test_http.py's
    TestCallCount.
    """

    def test_writes_summary_on_success(self, tmp_data_dir: Path) -> None:
        summary_path = tmp_data_dir / "summary.json"
        exit_code = main(
            ["run", "--source", "fixtures", "--team", "DET", "--json-summary", str(summary_path)]
        )
        assert exit_code == 0
        assert summary_path.exists()
        summary = json.loads(summary_path.read_text())
        assert summary["league"] == "nhl"
        assert summary["team"] == "DET"
        assert summary["calls_used"] is None  # no live session against fixtures
        assert summary["games_ingested"] == 1
        assert summary["games_skipped"] == 0

    def test_no_summary_file_written_when_flag_omitted(self, tmp_data_dir: Path) -> None:
        exit_code = main(["run", "--source", "fixtures", "--team", "DET"])
        assert exit_code == 0
        assert not (tmp_data_dir / "summary.json").exists()

    def test_writes_pwhl_summary_on_success(self, tmp_data_dir: Path) -> None:
        summary_path = tmp_data_dir / "summary-pwhl.json"
        exit_code = main(
            [
                "run",
                "--league",
                "pwhl",
                "--source",
                "fixtures",
                "--team",
                "DET",
                "--json-summary",
                str(summary_path),
            ]
        )
        assert exit_code == 0
        summary = json.loads(summary_path.read_text())
        assert summary["league"] == "pwhl"
        assert summary["games_ingested"] == 1
        assert "games_shifts_unavailable" in summary


def test_run_pwhl_against_fixtures_end_to_end(tmp_data_dir: Path) -> None:
    exit_code = main(["run", "--league", "pwhl", "--source", "fixtures", "--team", "DET"])
    assert exit_code == 0

    assert game_file_path("pwhl", "DET", 373).exists()
    assert skater_peers_path("pwhl", "11").exists()
    assert goalie_peers_path("pwhl", "11").exists()

    # Cayla Barnes (player_id 196) appeared in the one ingested game.
    barnes_path = player_doc_path("pwhl", 196)
    assert barnes_path.exists()
    with barnes_path.open() as f:
        barnes_doc = json.load(f)
    assert barnes_doc["league"] == "pwhl"
    # Phase C: style is now computed for PWHL (capabilities.style: true).
    # Tier-scaling task (2026-12-23): the established-tier TOI floor is
    # now season-length-scaled (3300s, down from NHL's 9000s) -- with
    # only 1 real game ingested, Barnes's own TOI clears HALF that
    # scaled threshold (the early_read/settling boundary), landing her
    # at "settling" rather than the "early_read" this exact fixture
    # produced before the floor moved -- a genuine, expected behavior
    # change from scaling the threshold down, not a regression. Career
    # stays the deliberate v1 cut (capabilities.career: false) -- see
    # config/leagues.json and metrics/player_metrics.py.
    assert barnes_doc["style"]["season"]["status"] == "ok"
    assert barnes_doc["style"]["season"]["confidence_tier"] == "settling"
    assert barnes_doc["confidence"]["season"]["tier"] == "settling"
    points_stat = next(s for s in barnes_doc["stats"] if s["key"] == "points_per_game")
    assert points_stat["career"]["status"] == "not_available_for_league"

    assert team_summary_path("pwhl", "DET").exists()


def test_run_pwhl_is_idempotent_for_games(tmp_data_dir: Path, capsys) -> None:
    main(["run", "--league", "pwhl", "--source", "fixtures", "--team", "DET"])
    capsys.readouterr()
    main(["run", "--league", "pwhl", "--source", "fixtures", "--team", "DET"])
    out = capsys.readouterr().out
    assert "wrote 0 new game(s), skipped 1 already-ingested game(s)" in out


class TestBuildPwhlSource:
    def test_live_without_max_calls_uses_the_session_default(self) -> None:
        source = build_pwhl_source("live")
        assert source._http._max_calls_per_run == 300

    def test_fixtures_ignores_max_calls(self) -> None:
        source = build_pwhl_source("fixtures", max_calls=70)
        assert not hasattr(source, "_http")


class TestCanaryCommand:
    """`canary` against --source fixtures: offline, exercises the real
    CLI wiring (argparse -> cli.canary -> contract_canary.run_live_canary)
    without any network. A live run is deliberately not exercised in the
    offline test suite -- see contract_canary.py and docs/DATA-SOURCES.md
    1.9.
    """

    def test_fixtures_source_passes_with_default_sample_ids(self, capsys) -> None:
        exit_code = main(["canary", "--source", "fixtures"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "[OK] boxscore" in out
        # League-wide and career are separate, separately-reported
        # checks per report type -- see contract_canary.py.
        assert "[OK] skater_summary_league_wide" in out
        assert "[OK] skater_summary_career" in out
        assert "[OK] skater_realtime_league_wide" in out
        assert "[OK] skater_realtime_career" in out
        assert "[OK] goalie_summary_league_wide" in out
        assert "[OK] goalie_summary_career" in out
        assert "every checked endpoint matches the expected shape" in out

    def test_unknown_player_id_fails_loudly_with_nonzero_exit(self, capsys) -> None:
        exit_code = main(["canary", "--source", "fixtures", "--player-id", "999999999"])
        captured = capsys.readouterr()
        assert exit_code == 1
        # Only the career (playerId-filtered) checks use --player-id --
        # the league-wide ones are unaffected and should still pass.
        assert "[FAIL] skater_summary_career" in captured.out
        assert "[OK] skater_summary_league_wide" in captured.out
        assert "one or more endpoints failed" in captured.err

    def test_pwhl_fixtures_source_passes(self, capsys) -> None:
        exit_code = main(["canary", "--league", "pwhl", "--source", "fixtures"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "[OK] pwhl_seasons" in out
        assert "[OK] pwhl_schedule" in out
        assert "[OK] pwhl_game_summary" in out
        assert "[OK] pwhl_skater_season_rows" in out
        assert "[OK] pwhl_goalie_season_rows" in out


class TestInspectCommands:
    """End-to-end: run the pipeline against fixtures, then exercise every
    `inspect` subcommand against the data it actually wrote -- no
    network, no mocking of inspect.py itself.
    """

    def test_list_shows_every_player_with_sample_flag(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        exit_code = main(["inspect", "list"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "Kirby Dach" in out
        # Michal Postava is the real below-shots-against-threshold case.
        assert "Michal Postava" in out
        assert "limited" in out

    def test_list_json_is_valid_json_with_expected_fields(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        main(["inspect", "list", "--json"])
        out = capsys.readouterr().out
        rows = json.loads(out)
        assert any(r["name"] == "Kirby Dach" for r in rows)
        dach = next(r for r in rows if r["name"] == "Kirby Dach")
        assert dach["team"] == "MTL,DET"

    def test_list_before_any_run_reports_no_data_instead_of_crashing(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        exit_code = main(["inspect", "list"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "No player data found" in out

    def test_player_by_name_shows_stats_and_trend(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        exit_code = main(["inspect", "player", "Dach"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "Kirby Dach" in out
        assert "traded this season" in out.lower()
        # 1 game with Detroit -- nowhere near a 10-game rolling window.
        assert "not enough games yet" in out

    def test_player_by_id(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        exit_code = main(["inspect", "player", "8481523"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "Kirby Dach" in out

    def test_player_json_dumps_the_full_document(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        main(["inspect", "player", "Dach", "--json"])
        out = capsys.readouterr().out
        doc = json.loads(out)
        assert doc["name"] == "Kirby Dach"
        assert "stats" in doc

    def test_player_not_found_prints_error_and_exits_nonzero(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        exit_code = main(["inspect", "player", "Nobody Real"])
        err = capsys.readouterr().err
        assert exit_code == 1
        assert "No player name matches" in err

    def test_compare_two_forwards(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        exit_code = main(["inspect", "compare", "Raymond", "Copp"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "Lucas Raymond" in out
        assert "Andrew Copp" in out

    def test_compare_across_positions_errors_cleanly(self, tmp_data_dir: Path, capsys) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        # Dach (forward) vs Tarasov (goalie): not a fair comparison.
        exit_code = main(["inspect", "compare", "Dach", "Tarasov"])
        err = capsys.readouterr().err
        assert exit_code == 1
        assert "different position pools" in err


class TestMigrateCareerBaselinesCommand:
    def test_reports_no_files_for_an_empty_season_directory(self, tmp_data_dir: Path, capsys) -> None:
        exit_code = main(["migrate-career-baselines", "--season", "99999999"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "no career baseline files found" in out

    def test_reports_already_current_for_freshly_generated_baselines(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        exit_code = main(["migrate-career-baselines", "--season", "20262027", "--dry-run"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "already_current" in out
        assert "dry run" in out
