from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from wingdex_pipeline.cli import _reconcile_team_record, build_pwhl_source, build_source, main
from wingdex_pipeline.completeness import CompletenessError
from wingdex_pipeline.io_paths import (
    game_file_path,
    games_dir,
    goalie_peers_path,
    league_capabilities_output_path,
    player_doc_path,
    shifts_file_path,
    skater_peers_path,
    team_record_path,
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


class TestCallCountFileFlag:
    """Crash-accounting task (2026-12-30): `--call-count-file` must hold
    an accurate, DURABLE live-call count even when the pipeline raises
    partway through a run -- this is exactly the real PWHL incident
    that motivated this task (`check_player_games_reconciliation`
    raising on Jessica Adolfsson/game 398 before this task's fix,
    leaving `--json-summary` never written and "calls used" reported as
    nothing at all for that league's status-file entry).
    """

    def test_flag_parses_and_is_threaded_through_to_the_live_session(self) -> None:
        source = build_source("live", call_count_path=Path("/tmp/does-not-need-to-exist/count.txt"))
        assert source._http._call_count_path == Path("/tmp/does-not-need-to-exist/count.txt")

    def test_pwhl_flag_parses_and_is_threaded_through_to_the_live_session(self) -> None:
        source = build_pwhl_source("live", call_count_path=Path("/tmp/does-not-need-to-exist/count.txt"))
        assert source._http._call_count_path == Path("/tmp/does-not-need-to-exist/count.txt")

    def test_file_not_written_for_fixtures_even_with_the_flag_set(self, tmp_data_dir: Path) -> None:
        # --source fixtures never constructs a RateLimitedSession at
        # all, so there's nothing to write -- confirms the flag doesn't
        # crash a fixtures run even though it's meaningless there.
        count_path = tmp_data_dir / "count.txt"
        exit_code = main(
            ["run", "--source", "fixtures", "--team", "DET", "--call-count-file", str(count_path)]
        )
        assert exit_code == 0
        assert not count_path.exists()

    def test_durable_count_file_survives_a_real_mid_run_crash(
        self, tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Simulates the real incident this task fixes: PWHL ingest (a
        # few real live calls, durably counted as they happen) succeeds,
        # then compute_and_write_player_metrics raises
        # CompletenessError (the exact exception type that crashed a
        # real run before this task's narrow completeness.py fix) --
        # the durable call-count file must still show the calls already
        # spent, even though run_pwhl() never reaches its own
        # --json-summary write (which only ever happens on success).
        import wingdex_pipeline.cli as cli_module
        from wingdex_pipeline.http import RateLimitedSession

        count_path = tmp_data_dir / "count.txt"
        http = RateLimitedSession(min_interval_seconds=0.0, call_count_path=count_path)
        monkeypatch.setattr(
            http._session, "get", lambda *a, **k: pytest.fail("no real network call expected in this test")
        )
        # Simulate 3 real live calls already having happened during
        # ingest (the actual mechanism -- RateLimitedSession._get
        # incrementing then durably writing -- is exercised for real in
        # test_http.py's TestDurableCallCount; here we only need the
        # end state ingest would have left behind).
        for _ in range(3):
            http._call_count += 1
            http._write_call_count()
        assert count_path.read_text(encoding="utf-8") == "3"

        from wingdex_pipeline.sources.pwhl import PWHLLiveSource

        stub_source = PWHLLiveSource(http)

        fake_ingest_result = SimpleNamespace(
            season_id="11",
            written_game_ids=[999],
            skipped_game_ids=[],
            team_id="7",
            shifts=SimpleNamespace(fetched_game_ids=[999], already_done_game_ids=[], unavailable_game_ids=[]),
        )
        monkeypatch.setattr(cli_module, "build_pwhl_source", lambda *a, **k: stub_source)
        monkeypatch.setattr(cli_module, "ingest_pwhl_team_games", lambda *a, **k: fake_ingest_result)
        monkeypatch.setattr(
            cli_module,
            "ingest_pwhl_team_shots",
            lambda *a, **k: SimpleNamespace(
                written_game_ids=[], skipped_game_ids=[], unreliable_line_attribution_game_ids=[]
            ),
        )
        monkeypatch.setattr(
            cli_module,
            "refresh_pwhl_league_peers",
            lambda *a, **k: SimpleNamespace(season="11", skater_count=0, goalie_count=0),
        )

        def _raise_completeness_error(*a: object, **k: object) -> None:
            raise CompletenessError("simulated Adolfsson-style reconciliation crash")

        monkeypatch.setattr(cli_module, "compute_and_write_player_metrics", _raise_completeness_error)

        json_summary_path = tmp_data_dir / "summary.json"
        with pytest.raises(CompletenessError):
            cli_module.run_pwhl(
                team="DET",
                source_name="live",
                json_summary_path=json_summary_path,
                call_count_path=count_path,
            )

        # The crash happened before any further live calls, so the
        # durable file still shows exactly the 3 already spent --
        # never blank, never stale from a previous run.
        assert count_path.read_text(encoding="utf-8") == "3"
        # --json-summary is only ever written on success (see run_pwhl's
        # docstring) -- confirms the crash really did propagate past
        # that point without writing one, same as a real crashed run.
        assert not json_summary_path.exists()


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


class TestGameGatedRefresh:
    """game-gated-refresh task (2026-12-30): `run`/`run_pwhl` skip the
    league-wide peer refresh, bio fetches, and career-baseline checks
    when nothing is new since the last ingest -- see cli.py's own
    docstring on `run` for the exact gate rule. The fixture game's own
    shift data is deliberately "unavailable" (docs/DATA-SOURCES.md
    1.10.5 -- the HTML fallback is confirmed dead), so a plain
    `--source fixtures` run always shows an "awaiting shift data" game
    and never reaches light-pass on its own within these tests; the
    light-pass test below hand-writes an empty shifts file (the gate
    only checks the file's EXISTENCE, never its contents) to simulate
    "already attempted" without depending on real wall-clock time via
    `max_age_days`.
    """

    def test_first_run_with_a_new_game_is_a_full_pass(self, tmp_data_dir: Path) -> None:
        summary_path = tmp_data_dir / "summary.json"
        exit_code = main(
            ["run", "--source", "fixtures", "--team", "DET", "--json-summary", str(summary_path)]
        )
        assert exit_code == 0
        summary = json.loads(summary_path.read_text())
        assert summary["gate"] == "full"
        assert skater_peers_path("nhl", "20262027").exists()

    def test_light_pass_skips_peer_refresh_but_still_refreshes_team_record(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        shifts_path = shifts_file_path("nhl", "DET", 2026020521)
        shifts_path.parent.mkdir(parents=True, exist_ok=True)
        shifts_path.write_text("{}")
        skater_path = skater_peers_path("nhl", "20262027")
        skater_path.unlink()
        capsys.readouterr()

        summary_path = tmp_data_dir / "summary2.json"
        exit_code = main(
            ["run", "--source", "fixtures", "--team", "DET", "--json-summary", str(summary_path)]
        )
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "running the light pass only" in out
        summary = json.loads(summary_path.read_text())
        assert summary["gate"] == "light"
        assert summary["games_ingested"] == 0
        assert not skater_path.exists()
        assert team_record_path("nhl", "DET").exists()

    def test_pwhl_first_run_with_a_new_game_is_a_full_pass(self, tmp_data_dir: Path) -> None:
        summary_path = tmp_data_dir / "summary.json"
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
        assert summary["gate"] == "full"

    def test_pwhl_second_run_with_no_new_game_is_a_light_pass(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        # PWHL has no NHL-style multi-run "awaiting shift data" limbo --
        # enrich_pwhl_games_with_shifts resolves (fetched or
        # permanently unavailable) a game's shifts in the SAME run it
        # writes that game's base document, so the second run against
        # an unchanged fixture schedule is a light pass with no
        # hand-seeding needed (unlike the NHL case above).
        main(["run", "--league", "pwhl", "--source", "fixtures", "--team", "DET"])
        capsys.readouterr()
        summary_path = tmp_data_dir / "summary2.json"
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
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "running the light pass only" in out
        summary = json.loads(summary_path.read_text())
        assert summary["gate"] == "light"


class TestGateStalenessFloor:
    """Gate-semantics task (2026-12-30): both leagues' gate is entirely
    scoped to the tracked team's OWN schedule (confirmed by reading
    cli.py: `ingest_team_games`/`ingest_pwhl_team_games` fetch exactly
    one team's `club-schedule-season`/scorebar-derived schedule, never
    a league-wide one) -- `--max-days-since-full-refresh` is the fix:
    force a full pass anyway once the league-wide peer table itself is
    old enough, even with no new tracked-team game.
    """

    def _age_peer_file(self, league: str, season: str, *, generated_at: str) -> None:
        path = skater_peers_path(league, season)
        doc = json.loads(path.read_text())
        doc["generated_at"] = generated_at
        path.write_text(json.dumps(doc))

    def test_nhl_stays_light_without_the_flag_even_if_the_peer_table_is_old(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        shifts_path = shifts_file_path("nhl", "DET", 2026020521)
        shifts_path.parent.mkdir(parents=True, exist_ok=True)
        shifts_path.write_text(json.dumps({"shifts": []}))
        self._age_peer_file("nhl", "20262027", generated_at="2020-01-01T00:00:00+00:00")
        capsys.readouterr()

        exit_code = main(["run", "--source", "fixtures", "--team", "DET"])
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "running the light pass only" in out

    def test_nhl_forces_full_pass_when_the_flag_is_set_and_peer_table_is_old(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        main(["run", "--source", "fixtures", "--team", "DET"])
        shifts_path = shifts_file_path("nhl", "DET", 2026020521)
        shifts_path.parent.mkdir(parents=True, exist_ok=True)
        shifts_path.write_text(json.dumps({"shifts": []}))
        self._age_peer_file("nhl", "20262027", generated_at="2020-01-01T00:00:00+00:00")
        capsys.readouterr()

        summary_path = tmp_data_dir / "summary.json"
        exit_code = main(
            [
                "run",
                "--source",
                "fixtures",
                "--team",
                "DET",
                "--max-days-since-full-refresh",
                "2",
                "--json-summary",
                str(summary_path),
            ]
        )
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "forcing a full pass anyway" in out
        summary = json.loads(summary_path.read_text())
        assert summary["gate"] == "full"

    def test_pwhl_forces_full_pass_when_the_flag_is_set_and_peer_table_is_old(
        self, tmp_data_dir: Path, capsys
    ) -> None:
        main(["run", "--league", "pwhl", "--source", "fixtures", "--team", "DET"])
        self._age_peer_file("pwhl", "11", generated_at="2020-01-01T00:00:00+00:00")
        capsys.readouterr()

        summary_path = tmp_data_dir / "summary.json"
        exit_code = main(
            [
                "run",
                "--league",
                "pwhl",
                "--source",
                "fixtures",
                "--team",
                "DET",
                "--max-days-since-full-refresh",
                "2",
                "--json-summary",
                str(summary_path),
            ]
        )
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "forcing a full pass anyway" in out
        summary = json.loads(summary_path.read_text())
        assert summary["gate"] == "full"

    def test_a_fresh_peer_table_does_not_force_a_full_pass(self, tmp_data_dir: Path, capsys) -> None:
        # Confirms the flag doesn't ALWAYS force a full pass -- only
        # once the table is actually old enough.
        main(["run", "--source", "fixtures", "--team", "DET"])
        shifts_path = shifts_file_path("nhl", "DET", 2026020521)
        shifts_path.parent.mkdir(parents=True, exist_ok=True)
        shifts_path.write_text(json.dumps({"shifts": []}))
        capsys.readouterr()

        exit_code = main(
            ["run", "--source", "fixtures", "--team", "DET", "--max-days-since-full-refresh", "2"]
        )
        out = capsys.readouterr().out
        assert exit_code == 0
        assert "running the light pass only" in out


class TestShiftRetryFlags:
    def test_shift_retry_flags_parse_and_pass_through(self, tmp_data_dir: Path) -> None:
        # Doesn't assert on the bound's effect (that's test_ingest_shifts.py's
        # job) -- just confirms the CLI flags parse and a run still
        # succeeds with them set, i.e. they reach `run()` correctly.
        exit_code = main(
            [
                "run",
                "--source",
                "fixtures",
                "--team",
                "DET",
                "--shift-retry-max-games",
                "3",
                "--shift-retry-max-age-days",
                "60",
            ]
        )
        assert exit_code == 0


class TestTeamRecordReconciliation:
    """Team-record-reconciliation task (2026-12-30): `_reconcile_team_record`
    wraps `check_team_record_completeness` with a retry-once-then-give-up
    policy, for the real, transient case where a game finishes between
    the games-ingest fetch and the standings fetch. Never weakens the
    check itself -- these tests use the REAL check, with hand-built
    minimal documents/on-disk game files, not a mock.
    """

    LEAGUE = "nhl"
    TEAM = "DET"

    def _write_game_files(self, count: int) -> None:
        directory = games_dir(self.LEAGUE, self.TEAM)
        directory.mkdir(parents=True, exist_ok=True)
        for game_id in range(count):
            (directory / f"{game_id}.json").write_text("{}")

    def _team_record(self, *, games_played: int) -> dict:
        return {
            "team_record": {
                "games_played": games_played,
                "rank": {"league": {"value": 1, "of": 32}},
                "points": 10,
            },
            "excluded_games": [],
        }

    def test_ok_when_the_check_passes_on_the_first_try(self, tmp_data_dir: Path) -> None:
        self._write_game_files(5)
        team_record = self._team_record(games_played=5)
        calls = []
        result, outcome = _reconcile_team_record(
            team_record,
            league=self.LEAGUE,
            team=self.TEAM,
            source_name="live",
            recompute=lambda: calls.append(1) or team_record,
        )
        assert outcome == "ok"
        assert calls == []  # recompute never called -- no mismatch to retry

    def test_not_live_source_skips_the_check_entirely(self, tmp_data_dir: Path) -> None:
        # 0 files on disk vs. games_played=5 would fail the real check
        # if it ran -- confirming it's skipped (not weakened) for a
        # non-live source, same as the pipeline's existing fixtures
        # convention everywhere else.
        team_record = self._team_record(games_played=5)
        calls = []
        result, outcome = _reconcile_team_record(
            team_record,
            league=self.LEAGUE,
            team=self.TEAM,
            source_name="fixtures",
            recompute=lambda: calls.append(1) or team_record,
        )
        assert outcome == "ok"
        assert calls == []

    def test_transient_mismatch_resolves_after_one_retry(self, tmp_data_dir: Path) -> None:
        # 5 game files already on disk (a game finished between the
        # games-ingest fetch and the standings fetch), but the initial
        # standings snapshot still reports only 4 games played --
        # exactly the real, transient timing gap this task targets.
        self._write_game_files(5)
        stale_team_record = self._team_record(games_played=4)
        fresh_team_record = self._team_record(games_played=5)
        calls = []

        def _recompute() -> dict:
            calls.append(1)
            return fresh_team_record

        result, outcome = _reconcile_team_record(
            stale_team_record, league=self.LEAGUE, team=self.TEAM, source_name="live", recompute=_recompute
        )
        assert outcome == "retried_ok"
        assert result is fresh_team_record
        assert calls == [1]  # retried exactly once, not looped

    def test_persistent_mismatch_is_reported_not_raised(self, tmp_data_dir: Path) -> None:
        # The retry's own recompute is STILL wrong (a real, non-timing
        # problem) -- must not raise or crash the run; every document
        # this run wrote is still individually valid, so this reports
        # "persisted_mismatch" for the caller to mark the run partial.
        self._write_game_files(5)
        stale_team_record = self._team_record(games_played=4)
        still_stale_team_record = self._team_record(games_played=4)
        calls = []

        def _recompute() -> dict:
            calls.append(1)
            return still_stale_team_record

        result, outcome = _reconcile_team_record(
            stale_team_record, league=self.LEAGUE, team=self.TEAM, source_name="live", recompute=_recompute
        )
        assert outcome == "persisted_mismatch"
        assert result is still_stale_team_record
        assert calls == [1]  # retried exactly once, never looped forever

    def test_never_raises_completeness_error_to_the_caller(self, tmp_data_dir: Path) -> None:
        # Sanity check that the wrapping itself, not just the outcome
        # string, actually swallows CompletenessError -- a caller that
        # forgot to use this wrapper would see the real check still
        # raise, since check_team_record_completeness itself is
        # unweakened.
        self._write_game_files(0)
        team_record = self._team_record(games_played=5)
        try:
            _reconcile_team_record(
                team_record,
                league=self.LEAGUE,
                team=self.TEAM,
                source_name="live",
                recompute=lambda: team_record,
            )
        except CompletenessError:
            pytest.fail("_reconcile_team_record must not let CompletenessError escape")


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
