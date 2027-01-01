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
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

from wingdex_pipeline import inspect as inspect_module
from wingdex_pipeline.completeness import CompletenessError, check_team_record_completeness
from wingdex_pipeline.contract_canary import run_live_canary, run_live_pwhl_canary
from wingdex_pipeline.http import (
    USER_AGENT,
    CallBudgetExceededError,
    CircuitBreakerOpenError,
    RateLimitedSession,
)
from wingdex_pipeline.ingest import (
    games_awaiting_shift_data,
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
from wingdex_pipeline.peers import (
    league_peer_table_is_stale,
    now_iso,
    refresh_league_peers,
    refresh_pwhl_league_peers,
)
from wingdex_pipeline.sources.nhl import NHLFixtureSource, NHLLiveSource, NHLSource, list_finished_games
from wingdex_pipeline.sources.pwhl import PWHLFixtureSource, PWHLLiveSource, PWHLSource

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "nhl"
PWHL_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "pwhl"


def build_source(
    source_name: str, *, max_calls: int | None = None, call_count_path: Path | None = None
) -> NHLSource:
    if source_name == "live":
        kwargs: dict[str, Any] = {}
        if max_calls is not None:
            kwargs["max_calls_per_run"] = max_calls
        if call_count_path is not None:
            kwargs["call_count_path"] = call_count_path
        return NHLLiveSource(RateLimitedSession(**kwargs))
    if source_name == "fixtures":
        return NHLFixtureSource(FIXTURE_DIR)
    raise ValueError(f"Unknown source {source_name!r}")


def build_pwhl_source(
    source_name: str, *, max_calls: int | None = None, call_count_path: Path | None = None
) -> PWHLSource:
    if source_name == "live":
        kwargs: dict[str, Any] = {}
        if max_calls is not None:
            kwargs["max_calls_per_run"] = max_calls
        if call_count_path is not None:
            kwargs["call_count_path"] = call_count_path
        return PWHLLiveSource(RateLimitedSession(**kwargs))
    if source_name == "fixtures":
        return PWHLFixtureSource(PWHL_FIXTURE_DIR)
    raise ValueError(f"Unknown source {source_name!r}")


def _write_json_summary(path: Path, summary: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")


def _reconcile_team_record(
    team_record: dict,
    *,
    league: str,
    team: str,
    source_name: str,
    recompute: Callable[[], dict],
) -> tuple[dict, str]:
    """Team-record-reconciliation task (2026-12-30): `check_team_record_
    completeness` compares a standings snapshot captured by one fetch
    against games ingested by a separate, earlier fetch -- a real game
    finishing in the gap between the two produces a transient mismatch
    that is nobody's bug, just timing. Never weakens the check itself
    (it still raises `CompletenessError` on a real mismatch, same as
    always) -- this only wraps the CALLER's handling of that: retry the
    ingest once (`recompute`, which re-fetches the schedule/games and
    rebuilds team_record -- cheap and idempotent if nothing changed), and
    re-check. If it still mismatches after that one retry, don't crash
    the run -- every document this run wrote is still individually
    valid -- log it, return the (still-published) team_record anyway,
    and report "persisted_mismatch" so the caller can mark this league's
    run "partial" rather than "ok"; the next run's own fetches will
    re-check from scratch.

    Returns `(team_record, outcome)` where `outcome` is one of "ok" (no
    mismatch, or `source_name != "live"` so the check doesn't apply --
    fixtures/non-live sources have no real standings-vs-games timing to
    reconcile), "retried_ok" (mismatched once, resolved by the retry),
    or "persisted_mismatch" (mismatched both times).
    """
    if source_name != "live":
        return team_record, "ok"
    try:
        check_team_record_completeness(team_record, league=league, team=team)
        return team_record, "ok"
    except CompletenessError as exc:
        print(
            f"[wingdex-pipeline] WARNING: team-record completeness mismatch for {league}/{team} "
            f"(likely a game finishing between the games-ingest fetch and the standings fetch) -- "
            f"retrying the ingest once: {exc}"
        )
        team_record = recompute()
        try:
            check_team_record_completeness(team_record, league=league, team=team)
            print(f"[wingdex-pipeline] team-record completeness OK for {league}/{team} after retry.")
            return team_record, "retried_ok"
        except CompletenessError as exc2:
            print(
                f"[wingdex-pipeline] WARNING: team-record completeness mismatch PERSISTED after "
                f"retry for {league}/{team} -- publishing anyway (every document this run wrote "
                "is individually valid) and marking this league's run 'partial'; the next run "
                f"will re-check from scratch. {exc2}",
                file=sys.stderr,
            )
            return team_record, "persisted_mismatch"


def _fetch_and_write_nhl_team_record(
    source: NHLSource, *, team: str, season: str, schedule: dict, data_source: str
) -> dict:
    standings_fetch = source.get_standings_now()
    team_stats_fetch = source.get_team_stats_league_wide(season)
    return compute_and_write_team_record(
        league="nhl",
        team=team,
        season=season,
        generated_at=now_iso(),
        data_source=data_source,
        standings_fetch=standings_fetch,
        team_stats_fetch=team_stats_fetch,
        schedule=schedule,
    )


def _fetch_and_write_pwhl_team_record(
    source: PWHLSource, *, team: str, season_id: str, data_source: str
) -> dict:
    # Same generous window as the original call site -- see
    # run_pwhl's own comment on scorebar_fetch below.
    scorebar_fetch = source.get_scorebar(days_back=200, days_ahead=200)
    return compute_and_write_team_record(
        league="pwhl",
        team=team,
        season=season_id,
        generated_at=now_iso(),
        data_source=data_source,
        scorebar_rows=scorebar_fetch.rows,
    )


def run(
    *,
    team: str,
    source_name: str,
    max_calls: int | None = None,
    json_summary_path: Path | None = None,
    call_count_path: Path | None = None,
    shift_retry_max_games: int | None = None,
    shift_retry_max_age_days: int | None = None,
    max_days_since_full_refresh: int | None = None,
) -> int:
    """`max_calls` caps this run's live HTTP call budget below
    http.py's own default (300) -- e.g. for a deliberately
    budget-constrained, owner-authorized live run (see
    docs/DATA-SOURCES.md and docs/METRICS.md "Data and limitations").
    Ignored for --source fixtures (no network calls to cap). `None`
    (the default) keeps RateLimitedSession's own default.

    `call_count_path` (crash-accounting task, 2026-12-30): passed
    straight through to `RateLimitedSession`'s own `call_count_path` --
    see http.py's docstring on it. Unlike `json_summary_path` below,
    this file is updated DURABLY after every single live call, so it
    still holds an accurate count even if this function raises before
    reaching its own normal return. Ignored (no file written) for
    `--source fixtures`, same as `max_calls` -- no live calls happen to
    count. `scripts/refresh.sh` reads this file (not json_summary_path)
    for "calls used," specifically so a crashed run still reports a
    real number instead of none at all.

    `shift_retry_max_games`/`shift_retry_max_age_days`: passed straight
    through to `ingest_team_shifts`'s own bounded-retry params (game-
    gated-refresh task, 2026-12-30) -- see that function's docstring.
    `None` (the default) keeps its original unbounded-every-awaiting-
    game behavior.

    **Game-gated refresh** (same task): right after the games-ingest
    fetch above, this checks whether there's anything new to do at all
    -- any newly-finished game, OR any previously-ingested game still
    awaiting shift data within `shift_retry_max_age_days`. If not, this
    runs only a LIGHT pass (team-record/standings refresh, reusing the
    schedule this run already fetched) and returns early, skipping the
    league-wide peer-table refresh, bio fetches, and career-baseline
    checks entirely -- there's no new game for any of those to act on,
    so spending calls on them on an off night (or a scheduled run that
    just happens to land between games) is pure waste. See
    docs/OPERATIONS.md "Game-gated refresh" for the full rule.

    **Gate staleness floor** (gate-semantics task, 2026-12-30): the
    light/full decision above is entirely based on the TRACKED TEAM's
    own schedule (a new Detroit game, or a game of Detroit's still
    awaiting shift data) -- it says nothing about the rest of the
    league. The league-wide peer table every player's percentile is
    ranked against is only ever refreshed during a full pass, so a long
    enough stretch without a new Detroit game (a bye week, an All-Star
    break) would otherwise leave it stale relative to the rest of the
    league, which keeps playing regardless. `max_days_since_full_refresh`
    (if given) forces a full pass anyway once the peer table's own
    `generated_at` is at least this many days old -- see
    `peers.league_peer_table_is_stale`. `None` (the default) disables
    this and preserves the original new-game-only gate.

    `json_summary_path`, if given, gets one machine-readable JSON
    document written at the end of a SUCCESSFUL run (never on a crash --
    an uncaught exception from any step below propagates exactly as it
    always has, and no summary file is written) -- consumed by
    `scripts/refresh.sh` to build its own per-run status file. See
    docs/OPERATIONS.md. Never read by anything else in this pipeline; a
    missing or stale file here is a refresh.sh-level concern, not a
    pipeline one.
    """
    source = build_source(source_name, max_calls=max_calls, call_count_path=call_count_path)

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

    finished_games = list_finished_games(ingest_result.schedule, team)
    awaiting_games, given_up_games = games_awaiting_shift_data(
        "nhl", team, finished_games, max_age_days=shift_retry_max_age_days
    )
    peer_table_stale = league_peer_table_is_stale(
        "nhl", ingest_result.season, max_days=max_days_since_full_refresh
    )
    something_new = bool(ingest_result.written_game_ids) or bool(awaiting_games) or peer_table_stale

    def _calls_used() -> int | None:
        return source._http.call_count if hasattr(source, "_http") else None

    if not something_new:
        print(
            "[wingdex-pipeline] nothing new since last ingest (no newly finished games, no "
            "games awaiting shift data within retry bounds) -- running the light pass only: "
            "team-record/standings refresh. Skipping the league-wide peer-table refresh, "
            "bio fetches, and career-baseline checks (see docs/OPERATIONS.md "
            "'Game-gated refresh')."
        )
        if given_up_games:
            print(
                f"[wingdex-pipeline] WARNING: permanently given up on shift data for game "
                f"id(s) {given_up_games} -- older than {shift_retry_max_age_days} day(s), "
                "never retried again. This does NOT fail the run.",
                file=sys.stderr,
            )

        print(
            "[wingdex-pipeline] computing team record (standings, team vitals, recent/upcoming "
            "games -- 2 extra calls: standings/now + team/summary)..."
        )
        team_record = _fetch_and_write_nhl_team_record(
            source,
            team=team,
            season=ingest_result.season,
            schedule=ingest_result.schedule,
            data_source=source_name,
        )

        def _recompute_light() -> dict:
            retry_ingest = ingest_team_games(source, team=team)
            return _fetch_and_write_nhl_team_record(
                source,
                team=team,
                season=retry_ingest.season,
                schedule=retry_ingest.schedule,
                data_source=source_name,
            )

        team_record, reconciliation_outcome = _reconcile_team_record(
            team_record, league="nhl", team=team, source_name=source_name, recompute=_recompute_light
        )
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
                    "calls_used": _calls_used(),
                    "max_calls": max_calls,
                    "gate": "light",
                    "games_ingested": len(ingest_result.written_game_ids),
                    "games_skipped": len(ingest_result.skipped_game_ids),
                    "games_shifts_unavailable": [],
                    "games_shifts_deferred": [],
                    "games_shifts_given_up": given_up_games,
                    "career_fetch_failed_player_ids": [],
                    "appearance_unknown_toi": [],
                    "reconciliation": reconciliation_outcome,
                },
            )

        print("[wingdex-pipeline] done (light pass).")
        return 0

    if not (ingest_result.written_game_ids or awaiting_games) and peer_table_stale:
        print(
            "[wingdex-pipeline] no new Detroit game or awaiting-shift retry, but the "
            f"league-wide peer table is >= {max_days_since_full_refresh} day(s) stale -- "
            "forcing a full pass anyway so position-pool percentiles don't silently fall "
            "behind the rest of the league (see docs/OPERATIONS.md 'Game-gated refresh')."
        )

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
    shifts_result = ingest_team_shifts(
        source,
        team=team,
        max_games_per_run=shift_retry_max_games,
        max_age_days=shift_retry_max_age_days,
    )
    print(
        f"  wrote shifts for {len(shifts_result.written_game_ids)} game(s) "
        f"(shiftchart_api only -- the legacy html_report fallback was removed "
        "2026-12-30, confirmed dead), "
        f"skipped {len(shifts_result.skipped_game_ids)} already-ingested, "
        f"{len(shifts_result.unavailable_game_ids)} unavailable this run, "
        f"{len(shifts_result.deferred_game_ids)} deferred (per-run cap), "
        f"{len(shifts_result.given_up_game_ids)} given up (too old)"
    )
    if shifts_result.unavailable_game_ids:
        print(
            "[wingdex-pipeline] WARNING: shifts unavailable this run for game id(s) "
            f"{shifts_result.unavailable_game_ids} (see warnings above) -- those games' "
            "deployment/linemate data is incomplete this run and will be retried "
            "automatically on a later run. This does NOT fail the run.",
            file=sys.stderr,
        )
    if shifts_result.given_up_game_ids:
        print(
            f"[wingdex-pipeline] WARNING: permanently given up on shift data for game "
            f"id(s) {shifts_result.given_up_game_ids} -- older than "
            f"{shift_retry_max_age_days} day(s), never retried again. This does NOT fail "
            "the run.",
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
    # Already printed per-player inside compute_and_write_player_metrics
    # (completeness.py's module docstring item 2) -- this is just the
    # one-line roll-up plus what goes into the status file, so a flagged
    # player is never visible only via a scrollback log line.
    if metrics_result.appearance_unknown_toi:
        print(
            "[wingdex-pipeline] WARNING: "
            f"{len(metrics_result.appearance_unknown_toi)} appearance(s) counted with "
            "unknown TOI (see warnings above). This does NOT fail the run.",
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
    team_record = _fetch_and_write_nhl_team_record(
        source,
        team=team,
        season=ingest_result.season,
        schedule=ingest_result.schedule,
        data_source=source_name,
    )

    def _recompute_full() -> dict:
        retry_ingest = ingest_team_games(source, team=team)
        return _fetch_and_write_nhl_team_record(
            source,
            team=team,
            season=retry_ingest.season,
            schedule=retry_ingest.schedule,
            data_source=source_name,
        )

    team_record, reconciliation_outcome = _reconcile_team_record(
        team_record, league="nhl", team=team, source_name=source_name, recompute=_recompute_full
    )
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
                "calls_used": _calls_used(),
                "max_calls": max_calls,
                "gate": "full",
                "games_ingested": len(ingest_result.written_game_ids),
                "games_skipped": len(ingest_result.skipped_game_ids),
                "games_shifts_unavailable": shifts_result.unavailable_game_ids,
                "games_shifts_deferred": shifts_result.deferred_game_ids,
                "games_shifts_given_up": shifts_result.given_up_game_ids,
                "career_fetch_failed_player_ids": metrics_result.career_fetch_failed_player_ids,
                "appearance_unknown_toi": [
                    {
                        "role": a.role,
                        "player_id": a.player_id,
                        "name": a.name,
                        "game_id": a.game_id,
                    }
                    for a in metrics_result.appearance_unknown_toi
                ],
                "reconciliation": reconciliation_outcome,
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
    call_count_path: Path | None = None,
    max_days_since_full_refresh: int | None = None,
) -> int:
    """PWHL counterpart of `run` -- see ingest.ingest_pwhl_team_games and
    peers.refresh_pwhl_league_peers for the league-specific fetch/parse
    steps. `compute_and_write_player_metrics`/`compute_and_write_team_summary`
    are shared with NHL: both are already config/capability-driven per
    league (config/leagues.json's `capabilities.rate_form`/`.style`/
    `.career`/`window_games`/`stat_definitions`), not NHL-specific code
    paths. `json_summary_path`/`call_count_path`: see `run`'s docstring --
    same contract (this is exactly the crash this task exists for: a real
    PWHL run that raised CompletenessError partway through -- see
    completeness.py's module docstring item 2 -- used to report zero
    calls used in the status file even though it had already spent
    several; `call_count_path` is what fixes that). `max_days_since_full_refresh`:
    see `run`'s docstring -- same gate-staleness floor, same default
    (`None` = disabled).
    """
    source = build_pwhl_source(source_name, max_calls=max_calls, call_count_path=call_count_path)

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

    # Game-gated refresh (2026-12-30): PWHL has no NHL-style "awaiting
    # shift data for weeks" limbo -- enrich_pwhl_games_with_shifts
    # attempts and permanently resolves (fetched or unavailable) a
    # game's skater TOI in the SAME run it writes that game's base
    # document (see ingest.py's own docstring). So "anything new" here
    # is just "any newly-finished game" -- no separate awaiting-shift
    # check needed the way NHL's gate has one. Gate-staleness floor
    # (gate-semantics task, 2026-12-30): same rationale as `run`'s own
    # -- this gate is entirely about the Clutch's OWN schedule, so a
    # long enough stretch without a new Clutch game would otherwise
    # leave the league-wide peer table (every player's percentile
    # baseline) stale relative to the rest of the PWHL.
    peer_table_stale = league_peer_table_is_stale(
        "pwhl", ingest_result.season_id, max_days=max_days_since_full_refresh
    )
    if not ingest_result.written_game_ids and peer_table_stale:
        print(
            "[wingdex-pipeline] no new Clutch game, but the league-wide peer table is "
            f">= {max_days_since_full_refresh} day(s) stale -- forcing a full pass anyway "
            "so position-pool percentiles don't silently fall behind the rest of the PWHL "
            "(see docs/OPERATIONS.md 'Game-gated refresh')."
        )
    if not ingest_result.written_game_ids and not peer_table_stale:
        print(
            "[wingdex-pipeline] nothing new since last ingest (no newly finished games) -- "
            "running the light pass only: team-record/standings refresh. Skipping the "
            "league-wide peer-table refresh and per-player metrics (see "
            "docs/OPERATIONS.md 'Game-gated refresh')."
        )
        print(
            "[wingdex-pipeline] computing PWHL team record (standings derived from the "
            "scorebar feed, no separate standings endpoint exists -- 1 extra call)..."
        )
        team_record = _fetch_and_write_pwhl_team_record(
            source, team=team, season_id=ingest_result.season_id, data_source=source_name
        )

        def _recompute_light_pwhl() -> dict:
            retry_ingest = ingest_pwhl_team_games(
                source, team_code=team, check_toi_plausibility=(source_name == "live")
            )
            return _fetch_and_write_pwhl_team_record(
                source, team=team, season_id=retry_ingest.season_id, data_source=source_name
            )

        team_record, reconciliation_outcome = _reconcile_team_record(
            team_record, league="pwhl", team=team, source_name=source_name, recompute=_recompute_light_pwhl
        )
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
                    "gate": "light",
                    "games_ingested": 0,
                    "games_skipped": len(ingest_result.skipped_game_ids),
                    "games_shifts_unavailable": [],
                    "appearance_unknown_toi": [],
                    "reconciliation": reconciliation_outcome,
                },
            )

        print("[wingdex-pipeline] done (light pass).")
        return 0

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
    # Already printed per-player inside compute_and_write_player_metrics
    # (completeness.py's module docstring item 2 -- this is the real,
    # confirmed path for PWHL skaters, e.g. Jessica Adolfsson/game 398,
    # see docs/DATA-SOURCES.md 2.11) -- this is just the one-line roll-up
    # plus what goes into the status file.
    if metrics_result.appearance_unknown_toi:
        print(
            "[wingdex-pipeline] WARNING: "
            f"{len(metrics_result.appearance_unknown_toi)} appearance(s) counted with "
            "unknown TOI (see warnings above). This does NOT fail the run.",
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
    team_record = _fetch_and_write_pwhl_team_record(
        source, team=team, season_id=ingest_result.season_id, data_source=source_name
    )

    def _recompute_full_pwhl() -> dict:
        retry_ingest = ingest_pwhl_team_games(
            source, team_code=team, check_toi_plausibility=(source_name == "live")
        )
        return _fetch_and_write_pwhl_team_record(
            source, team=team, season_id=retry_ingest.season_id, data_source=source_name
        )

    team_record, reconciliation_outcome = _reconcile_team_record(
        team_record, league="pwhl", team=team, source_name=source_name, recompute=_recompute_full_pwhl
    )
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
                "gate": "full",
                "games_ingested": len(ingest_result.written_game_ids),
                "games_skipped": len(ingest_result.skipped_game_ids),
                "games_shifts_unavailable": ingest_result.shifts.unavailable_game_ids,
                "appearance_unknown_toi": [
                    {
                        "role": a.role,
                        "player_id": a.player_id,
                        "name": a.name,
                        "game_id": a.game_id,
                    }
                    for a in metrics_result.appearance_unknown_toi
                ],
                "reconciliation": reconciliation_outcome,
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


NETWORK_CANARY_WINDOW_DAYS = 1
"""PWHL's `get_scorebar` needs *a* window; this is the narrowest one that
still returns a well-formed response (a wider window is no cheaper -- it's
one call either way -- this just keeps the probe's own intent, "can we
reach this endpoint at all," obviously minimal to a reader)."""


def network_canary(*, league: str, team: str = "DET") -> int:
    """Reachability probe, distinct from `canary`/`contract_canary.py`
    above (which checks response *shape* with ~7 calls against a stable
    local source). This makes **at most one** live HTTP request, total,
    and exists for exactly one question: from wherever this process runs
    (a laptop vs. a GitHub Actions runner's cloud IP), does the league's
    feed answer at all, and if not, what did it say?

    Built for `scripts/refresh.sh --canary` (see docs/OPERATIONS.md) --
    the first thing run from a brand-new GitHub Actions workflow, before
    ever trusting it with a real `run --source live` that could burn
    real call budget against a host that silently blocks cloud IPs.

    Guarantees, both load-bearing for that use:
    - `max_retries=0` on a throwaway `RateLimitedSession` -- not the
      default of 3. A 403/blocked response must be reported once, not
      retried (retrying a block looks like hammering a host that just
      told us no). Non-retryable statuses (anything outside
      `RETRYABLE_STATUS_CODES`) already don't retry by default anyway;
      the real effect of `max_retries=0` is on the ones that NORMALLY
      would -- 429/500/502/503/504 -- which must also cost only one
      request here.
    - `max_calls_per_run=1` -- a second, structural backstop (the
      session's own budget check) independent of `max_retries`, so a
      bug in the retry math can't turn this into more than one call
      either.

    Picks the cheapest documented fetch per league (NHL:
    `club-schedule-season/{team}/now`, one call, no season/team lookup
    needed first; PWHL: `scorebar`, same property) -- neither needs a
    preceding resolution call, so "the probe" really is one request, not
    one-plus-setup.

    Prints a single JSON line to stdout (for `refresh.sh` to parse) with
    the real HTTP status if the remote answered at all, and the exact
    User-Agent string sent (the owner needs this to confirm the request
    that got blocked, if one did, really was this project's own honest
    UA and not something else).

    Exit codes (distinct on purpose -- `refresh.sh` tells "reached but
    refused" apart from "couldn't even connect"):
    - 0: HTTP response received, 2xx (the feed answered normally).
    - 1: HTTP response received, but an error status (403/429/5xx/etc --
      "reached, and blocked or erroring").
    - 2: no HTTP response at all -- connection error, timeout, DNS
      failure, or this throwaway session's own circuit
      breaker/call-budget guard (which can only fire after this
      call, never before it, since max_calls_per_run=1 means the
      first call already consumes the whole budget).
    """
    if league not in ("nhl", "pwhl"):
        err = f"unknown league {league!r}"
        print(json.dumps({"league": league, "ok": False, "http_status": None, "error": err}))
        return 2

    http = RateLimitedSession(max_retries=0, max_calls_per_run=1)
    result: dict[str, Any] = {"league": league, "user_agent": USER_AGENT}
    try:
        if league == "pwhl":
            days = NETWORK_CANARY_WINDOW_DAYS
            PWHLLiveSource(http).get_scorebar(days_back=days, days_ahead=days)
        else:
            NHLLiveSource(http).get_team_schedule_season(team)
        result["ok"] = True
        result["http_status"] = 200
        result["error"] = None
        print(json.dumps(result))
        return 0
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        result["ok"] = False
        result["http_status"] = status
        result["error"] = str(exc)
        print(json.dumps(result))
        return 1
    except (requests.RequestException, CallBudgetExceededError, CircuitBreakerOpenError) as exc:
        result["ok"] = False
        result["http_status"] = None
        result["error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(result))
        return 2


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
    run_parser.add_argument(
        "--call-count-file",
        default=None,
        help="write the running live-call count to this path DURABLY, after every single "
        "call, so it's accurate even if this run later crashes (ignored for --source "
        "fixtures) -- used by scripts/refresh.sh to report 'calls used' for a failed run; "
        "see docs/OPERATIONS.md and http.py's RateLimitedSession.call_count_path",
    )
    run_parser.add_argument(
        "--shift-retry-max-games",
        type=int,
        default=None,
        help="NHL only: attempt shift data for at most this many awaiting games this run, "
        "oldest-first (default: unbounded -- every awaiting game, every run). See "
        "docs/OPERATIONS.md 'Game-gated refresh'.",
    )
    run_parser.add_argument(
        "--shift-retry-max-age-days",
        type=int,
        default=None,
        help="NHL only: stop retrying a game's shift data once it's this many days past its "
        "own game date (default: unbounded -- retried forever). See docs/OPERATIONS.md "
        "'Game-gated refresh'.",
    )
    run_parser.add_argument(
        "--max-days-since-full-refresh",
        type=int,
        default=None,
        help="both leagues: force a full pass (league-wide peer-table refresh included) "
        "once that table's own generated_at is at least this many days old, even with no "
        "new tracked-team game -- prevents league-wide percentiles from going stale during "
        "a bye week/break (default: disabled, gate only on a new game). See "
        "docs/OPERATIONS.md 'Game-gated refresh'.",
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

    network_canary_parser = subparsers.add_parser(
        "network-canary",
        help=(
            "reachability probe: at most one live HTTP request total, reports the raw "
            "HTTP status + exact User-Agent, never retried (see network_canary()'s docstring)"
        ),
    )
    network_canary_parser.add_argument("--league", default="nhl", choices=["nhl", "pwhl"])
    network_canary_parser.add_argument("--team", default="DET")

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
        call_count_path = Path(args.call_count_file) if args.call_count_file else None
        if args.league == "pwhl":
            return run_pwhl(
                team=team,
                source_name=args.source,
                max_calls=args.max_calls,
                json_summary_path=json_summary_path,
                call_count_path=call_count_path,
                max_days_since_full_refresh=args.max_days_since_full_refresh,
            )
        return run(
            team=team,
            source_name=args.source,
            max_calls=args.max_calls,
            json_summary_path=json_summary_path,
            call_count_path=call_count_path,
            shift_retry_max_games=args.shift_retry_max_games,
            shift_retry_max_age_days=args.shift_retry_max_age_days,
            max_days_since_full_refresh=args.max_days_since_full_refresh,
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

    if args.command == "network-canary":
        return network_canary(league=args.league, team=args.team)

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
