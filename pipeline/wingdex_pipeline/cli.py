"""One-command pipeline entry point.

    uv run wingdex-pipeline run --source fixtures   # offline, no network
    uv run wingdex-pipeline run --source live        # hits the real NHL API
    uv run wingdex-pipeline inspect list              # read-only local data exploration
    uv run wingdex-pipeline inspect player "Dach"
    uv run wingdex-pipeline inspect compare "Dach" "Larkin"
    uv run wingdex-pipeline canary --source live      # on-demand: do our endpoints still match?

See README.md "Run it locally" and docs/CLI.md "Exploring the data
locally" for the full setup.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from wingdex_pipeline import inspect as inspect_module
from wingdex_pipeline.completeness import check_team_record_completeness
from wingdex_pipeline.contract_canary import run_live_canary, run_live_pwhl_canary
from wingdex_pipeline.http import RateLimitedSession
from wingdex_pipeline.ingest import (
    ingest_pwhl_team_games,
    ingest_pwhl_team_shots,
    ingest_team_games,
    ingest_team_shifts,
    ingest_team_shots,
)
from wingdex_pipeline.labels_config import publish_labels
from wingdex_pipeline.league_config import publish_league_capabilities
from wingdex_pipeline.metrics.player_metrics import compute_and_write_player_metrics
from wingdex_pipeline.metrics.team_record import compute_and_write_team_record
from wingdex_pipeline.metrics.team_summary import compute_and_write_team_summary
from wingdex_pipeline.migrations import migrate_career_baselines_on_disk
from wingdex_pipeline.peers import now_iso, refresh_league_peers, refresh_pwhl_league_peers
from wingdex_pipeline.sources.nhl import NHLFixtureSource, NHLLiveSource, NHLSource
from wingdex_pipeline.sources.pwhl import PWHLFixtureSource, PWHLLiveSource, PWHLSource

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "nhl"
PWHL_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "pwhl"


def build_source(source_name: str, *, max_calls: int | None = None) -> NHLSource:
    if source_name == "live":
        kwargs = {} if max_calls is None else {"max_calls_per_run": max_calls}
        return NHLLiveSource(RateLimitedSession(**kwargs))
    if source_name == "fixtures":
        return NHLFixtureSource(FIXTURE_DIR)
    raise ValueError(f"Unknown source {source_name!r}")


def build_pwhl_source(source_name: str, *, max_calls: int | None = None) -> PWHLSource:
    if source_name == "live":
        kwargs = {} if max_calls is None else {"max_calls_per_run": max_calls}
        return PWHLLiveSource(RateLimitedSession(**kwargs))
    if source_name == "fixtures":
        return PWHLFixtureSource(PWHL_FIXTURE_DIR)
    raise ValueError(f"Unknown source {source_name!r}")


def _write_json_summary(path: Path, summary: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")


def run(
    *,
    team: str,
    source_name: str,
    max_calls: int | None = None,
    json_summary_path: Path | None = None,
) -> int:
    """`max_calls` caps this run's live HTTP call budget below
    http.py's own default (300) -- e.g. for a deliberately
    budget-constrained, owner-authorized live run (see
    docs/DATA-SOURCES.md and docs/METRICS.md "Data and limitations").
    Ignored for --source fixtures (no network calls to cap). `None`
    (the default) keeps RateLimitedSession's own default.

    `json_summary_path`, if given, gets one machine-readable JSON
    document written at the end of a SUCCESSFUL run (never on a crash --
    an uncaught exception from any step below propagates exactly as it
    always has, and no summary file is written) -- consumed by
    `scripts/refresh.sh` to build its own per-run status file. See
    docs/OPERATIONS.md. Never read by anything else in this pipeline; a
    missing or stale file here is a refresh.sh-level concern, not a
    pipeline one.
    """
    source = build_source(source_name, max_calls=max_calls)

    print("[wingdex-pipeline] validating + publishing league capabilities config...")
    publish_league_capabilities()
    publish_labels()

    print(f"[wingdex-pipeline] ingesting finished {team} games (source={source_name})...")
    ingest_result = ingest_team_games(source, team=team)
    print(
        f"  season {ingest_result.season}: wrote {len(ingest_result.written_game_ids)} "
        f"new game(s), skipped {len(ingest_result.skipped_game_ids)} already-ingested game(s)"
    )
    if ingest_result.written_game_ids:
        print(f"  new game ids: {ingest_result.written_game_ids}")

    print(f"[wingdex-pipeline] ingesting shot events for finished {team} games (1 extra call/game)...")
    shots_result = ingest_team_shots(source, team=team)
    print(
        f"  wrote shots for {len(shots_result.written_game_ids)} new game(s), skipped "
        f"{len(shots_result.skipped_game_ids)} already-ingested game(s)"
    )

    print("[wingdex-pipeline] refreshing league-wide peer tables...")
    peers_result = refresh_league_peers(source, season=ingest_result.season)
    print(
        f"  season {peers_result.season}: {peers_result.skater_count} skaters, "
        f"{peers_result.goalie_count} goalies"
    )

    # Linemates/deployment task (Phase 3): shift-level data for every
    # finished game, API-first with an HTML-report fallback (see
    # ingest_team_shifts's own docstring). Deliberately runs AFTER the
    # peer refresh above -- the opponent's goalie exclusion reads the
    # just-refreshed league-wide goalie peer table
    # (known_goalie_ids_for_team), so this run's own fresh data is
    # available rather than whatever a prior run last wrote (or
    # nothing, on a first-ever run).
    print(f"[wingdex-pipeline] ingesting shift data for finished {team} games...")
    shifts_result = ingest_team_shifts(source, team=team)
    print(
        f"  wrote shifts for {len(shifts_result.written_game_ids)} game(s) "
        f"({len(shifts_result.shiftchart_source_game_ids)} via shiftchart_api, "
        f"{len(shifts_result.html_report_source_game_ids)} via html_report), "
        f"skipped {len(shifts_result.skipped_game_ids)} already-ingested, "
        f"{len(shifts_result.unavailable_game_ids)} unavailable this run"
    )
    if shifts_result.unavailable_game_ids:
        print(
            "[wingdex-pipeline] WARNING: shifts unavailable this run for game id(s) "
            f"{shifts_result.unavailable_game_ids} (see warnings above) -- those games' "
            "deployment/linemate data is incomplete this run and will be retried "
            "automatically on a later run. This does NOT fail the run.",
            file=sys.stderr,
        )

    print("[wingdex-pipeline] computing per-player metrics (+ fetching any new career baselines)...")
    # check_completeness: only meaningful (and only ever satisfiable) for
    # a real --source live run -- the committed --source fixtures dataset
    # deliberately pairs a trimmed games/ directory with real, full-season
    # peer totals for the same players, by design (see
    # compute_and_write_player_metrics' docstring and completeness.py).
    metrics_result = compute_and_write_player_metrics(
        source=source,
        team=team,
        season=ingest_result.season,
        data_source=source_name,
        check_completeness=(source_name == "live"),
    )
    print(
        f"  season {metrics_result.season}: wrote {metrics_result.skater_count} skater "
        f"page(s), {metrics_result.goalie_count} goalie page(s)"
    )
    if metrics_result.career_fetch_failed_player_ids:
        print(
            "[wingdex-pipeline] WARNING: career baseline fetch failed this run for "
            f"{len(metrics_result.career_fetch_failed_player_ids)} player(s) with no "
            f"existing baseline (player_ids={metrics_result.career_fetch_failed_player_ids}). "
            "Their player pages show 'career data temporarily unavailable' for career "
            "comparisons this run; everything else published normally. This does NOT "
            "fail the run -- see docs/DATA-SOURCES.md 1.9 and metrics/career.py.",
            file=sys.stderr,
        )
    if metrics_result.toi_reconciliation_warnings:
        print(
            "[wingdex-pipeline] WARNING: TOI reconciliation found "
            f"{len(metrics_result.toi_reconciliation_warnings)} soft mismatch(es) worth a "
            "look (see completeness.py item 4); already printed above. This does NOT fail "
            "the run.",
            file=sys.stderr,
        )

    print("[wingdex-pipeline] computing team summary (home page leaders + form highlights)...")
    team_summary = compute_and_write_team_summary(
        team=team, season=ingest_result.season, generated_at=now_iso(), data_source=source_name
    )
    form_counts = {k: len(v) for k, v in team_summary["form"].items()}
    print(f"  season {team_summary['season']}: form highlights {form_counts}")

    print(
        "[wingdex-pipeline] computing team record (standings, team vitals, recent/upcoming "
        "games -- 2 extra calls: standings/now + team/summary)..."
    )
    standings_fetch = source.get_standings_now()
    team_stats_fetch = source.get_team_stats_league_wide(ingest_result.season)
    team_record = compute_and_write_team_record(
        league="nhl",
        team=team,
        season=ingest_result.season,
        generated_at=now_iso(),
        data_source=source_name,
        standings_fetch=standings_fetch,
        team_stats_fetch=team_stats_fetch,
        schedule=ingest_result.schedule,
    )
    if source_name == "live":
        check_team_record_completeness(team_record, league="nhl", team=team)
    print(
        f"  rank {team_record['team_record']['rank']['league']['value']} of "
        f"{team_record['team_record']['rank']['league']['of']}, "
        f"{team_record['team_record']['points']} points"
    )

    if json_summary_path is not None:
        _write_json_summary(
            json_summary_path,
            {
                "league": "nhl",
                "team": team,
                "season": ingest_result.season,
                "source": source_name,
                "calls_used": source._http.call_count if hasattr(source, "_http") else None,
                "max_calls": max_calls,
                "games_ingested": len(ingest_result.written_game_ids),
                "games_skipped": len(ingest_result.skipped_game_ids),
                "games_shifts_unavailable": shifts_result.unavailable_game_ids,
                "career_fetch_failed_player_ids": metrics_result.career_fetch_failed_player_ids,
            },
        )

    print("[wingdex-pipeline] done.")
    return 0


def run_pwhl(
    *,
    team: str,
    source_name: str,
    max_calls: int | None = None,
    json_summary_path: Path | None = None,
) -> int:
    """PWHL counterpart of `run` -- see ingest.ingest_pwhl_team_games and
    peers.refresh_pwhl_league_peers for the league-specific fetch/parse
    steps. `compute_and_write_player_metrics`/`compute_and_write_team_summary`
    are shared with NHL: both are already config/capability-driven per
    league (config/leagues.json's `capabilities.rate_form`/`.style`/
    `.career`/`window_games`/`stat_definitions`), not NHL-specific code
    paths. `json_summary_path`: see `run`'s docstring -- same contract.
    """
    source = build_pwhl_source(source_name, max_calls=max_calls)

    print("[wingdex-pipeline] validating + publishing league capabilities config...")
    publish_league_capabilities()
    publish_labels()

    print(f"[wingdex-pipeline] ingesting finished PWHL {team} games (source={source_name})...")
    ingest_result = ingest_pwhl_team_games(
        source, team_code=team, check_toi_plausibility=(source_name == "live")
    )
    print(
        f"  season {ingest_result.season_id}: wrote {len(ingest_result.written_game_ids)} "
        f"new game(s), skipped {len(ingest_result.skipped_game_ids)} already-ingested game(s)"
    )
    if ingest_result.written_game_ids:
        print(f"  new game ids: {ingest_result.written_game_ids}")
    print(
        f"  skater TOI (gameshifts): {len(ingest_result.shifts.fetched_game_ids)} fetched this "
        f"run, {len(ingest_result.shifts.already_done_game_ids)} already done, "
        f"{len(ingest_result.shifts.unavailable_game_ids)} unavailable"
    )
    if ingest_result.shifts.unavailable_game_ids:
        print(
            "[wingdex-pipeline] WARNING: gameshifts unavailable (see warnings above) for game "
            f"id(s) {ingest_result.shifts.unavailable_game_ids} -- those games' skaters show no "
            "TOI this run and will not be retried automatically (delete the file to force a "
            "refetch). This does NOT fail the run.",
            file=sys.stderr,
        )

    print(
        f"[wingdex-pipeline] ingesting shot events for finished PWHL {team} games (1 extra call/new game)..."
    )
    shots_result = ingest_pwhl_team_shots(
        source,
        league="pwhl",
        team_code=team,
        team_id=ingest_result.team_id,
        finished_game_ids=ingest_result.written_game_ids + ingest_result.skipped_game_ids,
    )
    print(
        f"  wrote shots for {len(shots_result.written_game_ids)} new game(s), skipped "
        f"{len(shots_result.skipped_game_ids)} already-ingested game(s)"
    )
    if shots_result.unreliable_line_attribution_game_ids:
        print(
            "[wingdex-pipeline] WARNING: scorer-on-ice alignment was below threshold for game "
            f"id(s) {shots_result.unreliable_line_attribution_game_ids} -- those games' shots "
            "are written (goal/shot/block totals validated against the box score) but excluded "
            "from line-effectiveness trio attribution. This does NOT fail the run.",
            file=sys.stderr,
        )

    print("[wingdex-pipeline] refreshing PWHL league-wide peer tables...")
    peers_result = refresh_pwhl_league_peers(source, season_id=ingest_result.season_id)
    print(
        f"  season {peers_result.season}: {peers_result.skater_count} skaters, "
        f"{peers_result.goalie_count} goalies"
    )

    print("[wingdex-pipeline] computing per-player metrics (no career baseline for PWHL this version)...")
    metrics_result = compute_and_write_player_metrics(
        source=source,
        league="pwhl",
        team=team,
        season=ingest_result.season_id,
        data_source=source_name,
        check_completeness=(source_name == "live"),
    )
    print(
        f"  season {metrics_result.season}: wrote {metrics_result.skater_count} skater "
        f"page(s), {metrics_result.goalie_count} goalie page(s)"
    )
    if metrics_result.toi_reconciliation_warnings:
        print(
            "[wingdex-pipeline] WARNING: TOI reconciliation found "
            f"{len(metrics_result.toi_reconciliation_warnings)} soft mismatch(es) worth a "
            "look (see completeness.py item 4); already printed above. This does NOT fail "
            "the run.",
            file=sys.stderr,
        )

    print("[wingdex-pipeline] computing PWHL team summary (home page leaders + streak highlights)...")
    team_summary = compute_and_write_team_summary(
        league="pwhl",
        team=team,
        season=ingest_result.season_id,
        generated_at=now_iso(),
        data_source=source_name,
    )
    form_counts = {k: len(v) for k, v in team_summary["form"].items()}
    print(f"  season {team_summary['season']}: form highlights {form_counts}")

    print(
        "[wingdex-pipeline] computing PWHL team record (standings derived from the scorebar "
        "feed, no separate standings endpoint exists -- 1 extra call)..."
    )
    # Wide enough window to cover a full PWHL regular season (currently
    # ~24 games per team, roughly Nov-May) -- see build_scorebar_url's
    # docstring for why this feed stands in for a dedicated standings
    # endpoint. 200 days back/ahead is a deliberately generous margin,
    # not tuned to the exact season length.
    scorebar_fetch = source.get_scorebar(days_back=200, days_ahead=200)
    team_record = compute_and_write_team_record(
        league="pwhl",
        team=team,
        season=ingest_result.season_id,
        generated_at=now_iso(),
        data_source=source_name,
        scorebar_rows=scorebar_fetch.rows,
    )
    if source_name == "live":
        check_team_record_completeness(team_record, league="pwhl", team=team)
    print(
        f"  rank {team_record['team_record']['rank']['league']['value']} of "
        f"{team_record['team_record']['rank']['league']['of']}, "
        f"{team_record['team_record']['points']} points"
    )

    if json_summary_path is not None:
        _write_json_summary(
            json_summary_path,
            {
                "league": "pwhl",
                "team": team,
                "season": ingest_result.season_id,
                "source": source_name,
                "calls_used": source._http.call_count if hasattr(source, "_http") else None,
                "max_calls": max_calls,
                "games_ingested": len(ingest_result.written_game_ids),
                "games_skipped": len(ingest_result.skipped_game_ids),
                "games_shifts_unavailable": ingest_result.shifts.unavailable_game_ids,
            },
        )

    print("[wingdex-pipeline] done.")
    return 0


def canary(
    *,
    league: str = "nhl",
    source_name: str,
    player_id: int,
    player_name: str,
    goalie_id: int,
    goalie_name: str,
    game_id: int,
    season: str,
    pwhl_team: str = "DET",
) -> int:
    """On-demand check: does each endpoint we depend on still return the
    shape our parsing code reads? See contract_canary.py's module
    docstring for what this does and doesn't cover (including why the
    league-wide and career query shapes are checked separately), and
    docs/DATA-SOURCES.md section 1.9 for the real incident that
    motivated it. Deliberately NOT part of `run` -- never spend extra
    live calls validating shape on every nightly run; this is a
    separate, explicit tool to run by hand (or from a separate,
    low-frequency CI job later) when you want an early, specific signal
    instead of a bare stack trace.

    `player_name`/`goalie_name` must be the player's real full name (as
    the league peer table/API itself spells it), since the NHL career
    checks are name-filtered -- see docs/DATA-SOURCES.md 1.9.3. Ignored
    for `league="pwhl"` (no career endpoint exists for PWHL -- see
    `run_live_pwhl_canary`).
    """
    if league == "pwhl":
        source = build_pwhl_source(source_name)
        results = run_live_pwhl_canary(source, team_code=pwhl_team)
    else:
        source = build_source(source_name)
        results = run_live_canary(
            source,
            sample_player_id=player_id,
            sample_player_name=player_name,
            sample_goalie_id=goalie_id,
            sample_goalie_name=goalie_name,
            sample_game_id=game_id,
            sample_season=season,
        )
    all_ok = True
    for result in results:
        status = "OK" if result.ok else "FAIL"
        print(f"[{status}] {result.endpoint}: {result.detail}")
        all_ok = all_ok and result.ok

    if all_ok:
        print("[wingdex-pipeline] canary: every checked endpoint matches the expected shape.")
        return 0

    print(
        "[wingdex-pipeline] canary: one or more endpoints failed -- see "
        "docs/DATA-SOURCES.md for how to investigate further. This is a "
        "separate, on-demand check; it does not mean tonight's `run` itself failed.",
        file=sys.stderr,
    )
    return 1


def _slim_list_row(player: dict) -> dict:
    """The subset of a player doc `inspect list` shows -- not the whole
    document (that's what `inspect player` is for)."""
    return {
        "player_id": player["player_id"],
        "name": player["name"],
        "position": player["position"],
        "team": player["team"],
        "games_played_with_team": player["games_played_with_team"],
        "meets_min_sample": player["meets_min_sample"],
    }


def inspect_list(*, league: str, as_json: bool) -> int:
    players = inspect_module.load_all_players(league)
    if not players:
        print(f"No player data found for league {league!r}. Run `wingdex-pipeline run` first.")
        return 0
    if as_json:
        print(json.dumps([_slim_list_row(p) for p in players], indent=2))
    else:
        print(inspect_module.format_list_table(players))
    return 0


def inspect_player(query: str, *, league: str, as_json: bool) -> int:
    players = inspect_module.load_all_players(league)
    try:
        player = inspect_module.find_player(query, players)
    except (inspect_module.PlayerNotFoundError, inspect_module.AmbiguousPlayerQueryError) as exc:
        print(f"[wingdex-pipeline] {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(player, indent=2))
    else:
        print(inspect_module.format_player_detail(player))
    return 0


def inspect_compare(query_a: str, query_b: str, *, league: str, as_json: bool) -> int:
    players = inspect_module.load_all_players(league)
    try:
        player_a = inspect_module.find_player(query_a, players)
        player_b = inspect_module.find_player(query_b, players)
    except (inspect_module.PlayerNotFoundError, inspect_module.AmbiguousPlayerQueryError) as exc:
        print(f"[wingdex-pipeline] {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"a": player_a, "b": player_b}, indent=2))
        return 0
    try:
        print(inspect_module.format_compare_table(player_a, player_b))
    except ValueError as exc:
        print(f"[wingdex-pipeline] {exc}", file=sys.stderr)
        return 1
    return 0


def migrate_career_baselines(*, league: str, season: str, dry_run: bool) -> int:
    """One-time, offline, in-place migration -- see migrations.py's
    module docstring for exactly what this does and doesn't cover.
    Never part of `run`: this is a deliberate, explicit, by-hand step,
    same spirit as `canary`.
    """
    outcomes = migrate_career_baselines_on_disk(league, season, dry_run=dry_run)
    if not outcomes:
        print(f"[wingdex-pipeline] no career baseline files found for {league}/{season}.")
        return 0

    by_action: dict[str, int] = {}
    for outcome in outcomes:
        by_action[outcome.action] = by_action.get(outcome.action, 0) + 1
        print(f"  player {outcome.player_id}: {outcome.action} -- {outcome.detail}")

    print(f"[wingdex-pipeline] {len(outcomes)} file(s): {by_action}")
    if dry_run:
        print("[wingdex-pipeline] dry run -- nothing was written.")
    if by_action.get("needs_refetch"):
        print(
            "[wingdex-pipeline] NOTE: file(s) marked needs_refetch were left untouched; "
            "ensure_career_baselines will refetch them live the next time `run` is called "
            "for a player with no other usable baseline (subject to its own non-blocking "
            "circuit breaker -- see docs/DATA-SOURCES.md 1.9.3 if that fetch currently fails).",
            file=sys.stderr,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="wingdex-pipeline",
        description=(
            "Fetch finished games for one team plus league-wide peer stats, "
            "write validated derived data for the site to read, and inspect "
            "that data locally."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="fetch games + peers and compute per-player metrics")
    run_parser.add_argument(
        "--source",
        choices=["fixtures", "live"],
        default="fixtures",
        help="fixtures = offline, committed test data (default); live = real API",
    )
    run_parser.add_argument(
        "--league",
        choices=["nhl", "pwhl"],
        default="nhl",
        help="which league's pipeline to run (default: nhl)",
    )
    run_parser.add_argument(
        "--team",
        default=None,
        help="team code (default: DET for either league -- Red Wings for nhl, Clutch for pwhl)",
    )
    run_parser.add_argument(
        "--max-calls",
        type=int,
        default=None,
        help="cap this run's live HTTP call budget (ignored for --source fixtures); "
        "default is RateLimitedSession's own cap (currently 300)",
    )
    run_parser.add_argument(
        "--json-summary",
        default=None,
        help="write a machine-readable JSON summary of this run to this path on success "
        "(calls used, games ingested, etc.) -- used by scripts/refresh.sh; see docs/OPERATIONS.md",
    )

    canary_parser = subparsers.add_parser(
        "canary",
        help=(
            "on-demand check: does each endpoint we depend on still return the shape "
            "our code expects? (not part of `run`; see docs/DATA-SOURCES.md 1.9)"
        ),
    )
    canary_parser.add_argument(
        "--league",
        choices=["nhl", "pwhl"],
        default="nhl",
        help="which league's endpoints to check (default: nhl)",
    )
    canary_parser.add_argument(
        "--source",
        choices=["fixtures", "live"],
        default="live",
        help="live = real API (default -- fixtures always trivially pass); "
        "fixtures = offline sanity-check of the canary's own wiring",
    )
    canary_parser.add_argument(
        "--pwhl-team", default="DET", help="PWHL team code to probe (default: DET, the Clutch)"
    )
    canary_parser.add_argument(
        "--player-id", type=int, default=8481523, help="skater to probe (default: Kirby Dach)"
    )
    canary_parser.add_argument(
        "--player-name",
        default="Kirby Dach",
        help="skater's real full name, for the name-filtered career checks (default: Kirby Dach)",
    )
    canary_parser.add_argument(
        "--goalie-id", type=int, default=8480193, help="goalie to probe (default: Daniil Tarasov)"
    )
    canary_parser.add_argument(
        "--goalie-name",
        default="Daniil Tarasov",
        help="goalie's real full name, for the name-filtered career checks (default: Daniil Tarasov)",
    )
    canary_parser.add_argument("--game-id", type=int, default=2026020521, help="a completed game id to probe")
    canary_parser.add_argument(
        "--season", default="20262027", help="season id for the league-wide shape checks"
    )

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="read-only local exploration of already-generated data/ (no network, no writes)",
    )
    inspect_subparsers = inspect_parser.add_subparsers(dest="inspect_command", required=True)

    list_parser = inspect_subparsers.add_parser(
        "list", help="list every player with position, GP, and sample-size flag"
    )
    list_parser.add_argument("--league", default="nhl")
    list_parser.add_argument("--json", action="store_true", dest="as_json")

    player_parser = inspect_subparsers.add_parser(
        "player", help="one player's season stats, percentiles, and trend"
    )
    player_parser.add_argument("query", help="player name (partial match ok) or numeric player_id")
    player_parser.add_argument("--league", default="nhl")
    player_parser.add_argument("--json", action="store_true", dest="as_json")

    compare_parser = inspect_subparsers.add_parser(
        "compare", help="side-by-side comparison of two same-position players"
    )
    compare_parser.add_argument("query_a", help="first player: name (partial match ok) or player_id")
    compare_parser.add_argument("query_b", help="second player: name (partial match ok) or player_id")
    compare_parser.add_argument("--league", default="nhl")
    compare_parser.add_argument("--json", action="store_true", dest="as_json")

    migrate_parser = subparsers.add_parser(
        "migrate-career-baselines",
        help=(
            "one-time, offline, in-place migration of career baseline files to the "
            "current schema (no live calls -- see migrations.py; never part of `run`)"
        ),
    )
    migrate_parser.add_argument("--league", default="nhl")
    migrate_parser.add_argument(
        "--season", default="20262027", help="season id of the career/<season>/ directory to migrate"
    )
    migrate_parser.add_argument(
        "--dry-run", action="store_true", help="report what would change without writing anything"
    )

    args = parser.parse_args(argv)

    if args.command == "run":
        team = args.team or "DET"
        json_summary_path = Path(args.json_summary) if args.json_summary else None
        if args.league == "pwhl":
            return run_pwhl(
                team=team,
                source_name=args.source,
                max_calls=args.max_calls,
                json_summary_path=json_summary_path,
            )
        return run(
            team=team,
            source_name=args.source,
            max_calls=args.max_calls,
            json_summary_path=json_summary_path,
        )

    if args.command == "canary":
        return canary(
            league=args.league,
            source_name=args.source,
            player_id=args.player_id,
            player_name=args.player_name,
            goalie_id=args.goalie_id,
            goalie_name=args.goalie_name,
            game_id=args.game_id,
            season=args.season,
            pwhl_team=args.pwhl_team,
        )

    if args.command == "migrate-career-baselines":
        return migrate_career_baselines(league=args.league, season=args.season, dry_run=args.dry_run)

    if args.command == "inspect":
        if args.inspect_command == "list":
            return inspect_list(league=args.league, as_json=args.as_json)
        if args.inspect_command == "player":
            return inspect_player(args.query, league=args.league, as_json=args.as_json)
        if args.inspect_command == "compare":
            return inspect_compare(args.query_a, args.query_b, league=args.league, as_json=args.as_json)
        parser.error(f"Unknown inspect subcommand {args.inspect_command!r}")  # pragma: no cover

    parser.error(f"Unknown command {args.command!r}")  # pragma: no cover
    return 1  # pragma: no cover - argparse.error exits before this


if __name__ == "__main__":
    sys.exit(main())
