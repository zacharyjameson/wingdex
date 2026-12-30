"""Orchestrates per-game ingestion: find finished games for a team that we
haven't already written a derived file for, fetch + parse + validate +
write each one.

Idempotency: a game is skipped if data/<league>/<team>/games/<id>.json
already exists. Re-running the pipeline the same night (or any night) is
safe and cheap -- it only fetches games it hasn't seen before. If a
finished game's boxscore needs correcting after the fact (rare, but the
NHL does sometimes amend a boxscore), delete that one file and re-run.

**PWHL skater TOI (Phase C) is a SEPARATE enrichment pass, not part of
the fetch-and-write loop above.** `gamesummary` (the box-score-equivalent
view the loop above fetches) has no per-game skater ice time at all --
that lives on a different view, `gameshifts` (docs/DATA-SOURCES.md
2.11.1). `enrich_pwhl_games_with_shifts` below runs after every finished
game already has a base document on disk (whether written just now or
in an earlier run) and merges in that second fetch. Same one-fetch-per-
finished-game idempotency contract as the base loop, but keyed on its
own signal: a game document already carrying a `skater_toi_available`
key (True OR False) is considered "already attempted" and is never
refetched automatically -- exactly one gameshifts call per finished
game, success or failure, same as `gamesummary` gets exactly one
regardless of outcome. If shifts come back wrong for a game, the
documented fix is the same one the module docstring above already
gives for a bad gamesummary: delete that game's file and re-run.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime

import requests

from wingdex_pipeline.completeness import check_game_toi_plausibility, check_schedule_completeness
from wingdex_pipeline.io_paths import game_file_path, goalie_peers_path, shifts_file_path, shots_file_path
from wingdex_pipeline.league_config import min_strength_segment_seconds, shot_zones_config
from wingdex_pipeline.metrics.deployment import (
    RECONCILIATION_TOLERANCE_SECONDS,
    all_strength_segments,
    smooth_strength_segments,
    state_at,
)
from wingdex_pipeline.metrics.lines import shift_interval_from_dict
from wingdex_pipeline.models import GameShiftsDocument, GameShotsDocument, ShiftInterval, ShotEvent
from wingdex_pipeline.peers import now_iso
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import (
    NHLSource,
    list_finished_games,
    parse_boxscore,
    parse_play_by_play_shots,
    parse_shift_chart_rows,
)
from wingdex_pipeline.sources.pwhl import (
    PWHLSource,
    extract_goal_scorer_checks,
    list_finished_game_ids,
    merge_shifts_into_game_document,
    parse_game_shift_intervals,
    parse_game_shifts,
    parse_game_summary,
    resolve_team_id,
    team_code_by_id,
)
from wingdex_pipeline.sources.pwhl import latest_regular_season as pwhl_latest_regular_season
from wingdex_pipeline.sources.pwhl import parse_play_by_play_shots as parse_pwhl_play_by_play_shots


def known_goalie_ids_for_team(league: str, season: str, team_code: str) -> set[int]:
    """Every goalie id the league-wide goalie peer table currently
    attributes to `team_code`, this season -- used to exclude goalies
    from a shift-interval list for a team whose own roster we don't
    otherwise have on hand (the OPPONENT, in every case; see
    metrics/deployment.py's module docstring on why this never matters
    for the tracked team, which always has its own already-ingested
    roster to check against instead).

    Reads whatever the peer table already has on disk -- this function
    makes no live call of its own. If the peer table hasn't been
    refreshed yet this run (or ever), it returns an empty set rather
    than raising, same "mark unavailable, don't guess" posture as
    everywhere else in this module; the caller's own HTML-report
    shift-pattern heuristic (NHL) or this same emptiness (PWHL, where a
    missed goalie would show up as an extra "skater" in the opponent's
    on-ice count) is the fallback, not a hard failure. A goalie traded
    mid-season is attributed to their CURRENT team in this table, not
    whichever team they were on during a specific earlier game -- a
    known, low-risk simplification (goalie trades are rare) consistent
    with this pipeline's existing "two different seasons" handling
    elsewhere (see docs/METRICS.md).
    """
    path = goalie_peers_path(league, season)
    if not path.exists():
        return set()
    with path.open("r", encoding="utf-8") as f:
        doc = json.load(f)
    return {p["player_id"] for p in doc.get("players", []) if p.get("team") == team_code}


@dataclass(frozen=True)
class IngestResult:
    season: str
    written_game_ids: list[int]
    skipped_game_ids: list[int]
    schedule: dict | None = None
    """The raw club-schedule-season response this call already fetched --
    team-data task (2026-12-30). Carried through so a later step
    (metrics/team_record.py's recent-results/upcoming-games builders)
    can reuse it at zero extra live-call cost instead of re-fetching the
    same schedule. `None` only for a caller that never actually fetched
    a schedule (not a real code path today -- every `ingest_team_games`
    call does)."""


def determine_season(schedule: dict) -> str:
    """The season id as a string, e.g. "20262027".

    Read from the schedule response's own `currentSeason` field rather
    than derived from today's date -- during Phase 0 probing, hand-deriving
    this from the calendar was the first bug we hit (queried last season's
    *completed* stats by mistake). The schedule endpoint already knows
    which season is current; trust it instead of recomputing.
    """
    return str(schedule["currentSeason"])


def ingest_team_games(source: NHLSource, *, team: str, league: str = "nhl") -> IngestResult:
    schedule = source.get_team_schedule_season(team)
    season = determine_season(schedule)
    finished_games = list_finished_games(schedule, team)

    written: list[int] = []
    skipped: list[int] = []

    for game in finished_games:
        game_id = game["id"]
        path = game_file_path(league, team, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        fetched = source.get_boxscore(game_id)
        document = parse_boxscore(fetched, season=season, team=team, fetched_at=now_iso())
        document_dict = document.to_dict()
        validate_document(document_dict, "game_player_stats.schema.json")

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(document_dict, f, indent=2)
            f.write("\n")
        written.append(game_id)

    # Fail-closed completeness check (owner-approved 2026-12-18, added
    # before the first real --source live run): every finished,
    # regular-season game the schedule just reported must now have a file
    # on disk, no more and no fewer -- see completeness.py's module
    # docstring. Deliberately runs AFTER the loop above, once every write
    # this call was going to make has actually happened.
    expected_ids = {g["id"] for g in finished_games}
    check_schedule_completeness(expected_ids, league=league, team=team)

    return IngestResult(season=season, written_game_ids=written, skipped_game_ids=skipped, schedule=schedule)


@dataclass(frozen=True)
class ShotsIngestResult:
    written_game_ids: list[int]
    skipped_game_ids: list[int]


def ingest_team_shots(source: NHLSource, *, team: str, league: str = "nhl") -> ShotsIngestResult:
    """One extra play-by-play call per finished game not already written
    to `data/<league>/<team>/shots/<id>.json` -- mirrors
    `ingest_team_games`'s idempotency contract (skip if the file already
    exists), but as its own standalone fetch-parse-write loop rather than
    an enrichment of the games/ document, since not every schema-version
    bump that touches shots needs to touch the (larger, more central)
    game-stats document and vice versa (see models.GameShotsDocument).

    Deliberately does NOT depend on `ingest_team_games` having already
    written a games/ file for the same game -- this reads the same
    schedule/finished-games list independently, so it can be run on its
    own (e.g. backfilling shots for games whose base document already
    existed from an earlier run, before this feature existed).
    """
    schedule = source.get_team_schedule_season(team)
    finished_games = list_finished_games(schedule, team)
    zones_config = shot_zones_config(league)

    written: list[int] = []
    skipped: list[int] = []

    for game in finished_games:
        game_id = game["id"]
        path = shots_file_path(league, team, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        fetched = source.get_play_by_play(game_id)
        shots = parse_play_by_play_shots(fetched, team=team, zones_config=zones_config)
        document = GameShotsDocument(
            league=league,
            game_id=game_id,
            team=team,
            source_endpoint=fetched.source_endpoint,
            fetched_at=now_iso(),
            raw_response_hash=hashlib.sha256(fetched.raw_bytes).hexdigest(),
            shots=shots,
        )
        document_dict = document.to_dict()
        validate_document(document_dict, "shots.schema.json")

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(document_dict, f, indent=2)
            f.write("\n")
        written.append(game_id)

    return ShotsIngestResult(written_game_ids=written, skipped_game_ids=skipped)


@dataclass(frozen=True)
class NHLShiftsIngestResult:
    written_game_ids: list[int]
    skipped_game_ids: list[int]
    unavailable_game_ids: list[int]
    # Always equal to written_game_ids now (NHL-shift-retry task,
    # 2026-12-30: the legacy HTML-report fallback this once
    # distinguished from is removed -- shiftchart_api is the only
    # source left). Kept, rather than removed, so existing callers
    # (cli.py's own status line) don't need a second rename on top of
    # this task's real change; a future cleanup could fold it into
    # written_game_ids directly.
    shiftchart_source_game_ids: list[int]
    deferred_game_ids: list[int] = None  # type: ignore[assignment]
    """Finished games still missing a shifts file, eligible for retry
    (younger than `max_age_days`), but not attempted THIS run because
    `max_games_per_run` was already spent on older ones -- see
    `games_awaiting_shift_data`/game-gated-refresh task (2026-12-30).
    Defaults to `[]` via `__post_init__` below; kept Optional with a
    `None` default (not a plain `field(default_factory=list)`) only so
    existing positional/keyword call sites built before this field
    existed keep working unchanged."""
    given_up_game_ids: list[int] = None  # type: ignore[assignment]
    """Finished games still missing a shifts file, now older than
    `max_age_days` -- permanently excluded from retry (NHL's
    shift-chart API is confirmed to lag ~3-4 weeks, not indefinitely;
    see docs/DATA-SOURCES.md 1.10.2). Not a disk marker -- recomputed
    fresh from today's date every run, so this is cheap, not a
    one-way decision baked into a file."""

    def __post_init__(self) -> None:
        if self.deferred_game_ids is None:
            object.__setattr__(self, "deferred_game_ids", [])
        if self.given_up_game_ids is None:
            object.__setattr__(self, "given_up_game_ids", [])


def _toi_by_player_id(skaters: list[dict]) -> dict[int, int]:
    return {s["player_id"]: s["toi_seconds"] for s in skaters if s.get("toi_seconds") is not None}


def _max_reconciliation_diff(intervals: list, toi_by_player_id: dict[int, int]) -> int:
    """Largest per-player discrepancy, in seconds, between summed
    tracked-team shift duration and that player's own already-ingested
    boxscore TOI -- 0 if there's nothing to check (no tracked players
    with a known TOI at all, which should never really happen for a
    finished game but is handled the same honest way as everywhere
    else: no claim stronger than the data supports).
    """
    summed: dict[int, int] = {}
    for interval in intervals:
        if interval.is_tracked_team and interval.player_id is not None:
            summed[interval.player_id] = summed.get(interval.player_id, 0) + interval.duration_seconds
    max_diff = 0
    for player_id, real_toi in toi_by_player_id.items():
        diff = abs(summed.get(player_id, 0) - real_toi)
        max_diff = max(max_diff, diff)
    return max_diff


def games_awaiting_shift_data(
    league: str,
    team: str,
    finished_games: list[dict],
    *,
    max_age_days: int | None = None,
    now: date | None = None,
) -> tuple[list[dict], list[int]]:
    """Which finished games still need a shifts fetch attempt, and which
    have aged out of retry entirely -- a pure disk + schedule-dict scan,
    zero live calls. Shared by the gate check in cli.py (to decide
    light vs. full pass, game-gated-refresh task, 2026-12-30) and by
    `ingest_team_shifts`'s own retry-eligibility filter below, so both
    agree on what "awaiting" means.

    Returns `(eligible, given_up_game_ids)`, both in the SAME
    chronological (oldest-first) order `finished_games` already comes
    in. `eligible`: games with a shifts file still missing, younger
    than `max_age_days` (or every such game, if `max_age_days` is
    `None`). `given_up_game_ids`: games with a shifts file still
    missing that are now OLDER than `max_age_days` -- these are never
    attempted again. A game whose base document doesn't exist on disk
    yet (ingest_team_games hasn't run for it) is excluded from both
    lists -- nothing to reconcile shifts against yet, and it's not a
    "gave up" case, just "too early to try."
    """
    now_date = now if now is not None else datetime.now(UTC).date()
    eligible: list[dict] = []
    given_up: list[int] = []
    for game in finished_games:
        game_id = game["id"]
        if shifts_file_path(league, team, game_id).exists():
            continue
        if not game_file_path(league, team, game_id).exists():
            continue
        if max_age_days is not None:
            game_date = date.fromisoformat(game["gameDate"])
            if (now_date - game_date).days > max_age_days:
                given_up.append(game_id)
                continue
        eligible.append(game)
    return eligible, given_up


def ingest_team_shifts(
    source: NHLSource,
    *,
    team: str,
    league: str = "nhl",
    max_games_per_run: int | None = None,
    max_age_days: int | None = None,
    now: date | None = None,
) -> NHLShiftsIngestResult:
    """Linemates/deployment task (Phase 3): one real shift-level document
    per finished game, `data/<league>/<team>/shifts/<id>.json` -- see
    models.GameShiftsDocument. Depends on `ingest_team_games` already
    having written that game's base document (needs its roster --
    sweater_number -> player_id -- and real boxscore TOI for
    reconciliation), unlike `ingest_team_shots`, which is independent.

    **Source: the real-time `shiftcharts` API only, one call per game
    attempted.** This USED to fall back to the legacy HTML Time-On-Ice
    reports (2 more calls, home + visitor) whenever the API had zero
    rows for a game (not yet published -- confirmed live to lag ~3-4
    weeks, docs/DATA-SOURCES.md 1.10.2). **That fallback is REMOVED as
    of 2026-12-30** (NHL-shift-retry task): it was confirmed dead back
    in Phase 3 (docs/DATA-SOURCES.md 1.10.5 -- every attempt 404s, a
    zero-call and a one-call diagnosis both found no fixable URL
    difference) and had sat unused ever since, but the bounded-retry
    feature added the same day (`max_games_per_run`, below) meant every
    retried "awaiting" game was STILL spending 2 wasted live calls on a
    guaranteed-404 HTML fetch before marking itself unavailable again --
    pure waste against the per-run call budget for a path that can
    never succeed. Removing it means a game whose shift-chart rows are
    still empty is now marked unavailable after exactly ONE call, not
    three. The parsing code itself
    (`sources.nhl.get_html_shift_report`/`parse_html_shift_report`/
    `build_shift_intervals_from_html`/`HtmlShiftReportParseError`) is
    left in place, unused by this function -- a narrow "stop calling
    it" fix, not a broader "delete the dead code" one; see CLAUDE.md's
    Open items for that as a possible future cleanup.

    **Fail closed, never guessed:** a game whose parsed shifts don't
    reconcile to the tracked team's own real boxscore TOI within
    `RECONCILIATION_TOLERANCE_SECONDS`, or whose fetch raises an HTTP
    error, is left unwritten -- it will be retried automatically on a
    LATER run (bounded by `max_games_per_run`/`max_age_days` below),
    since the whole reason a game has no shift-chart rows yet is that
    the primary source hasn't caught up YET, and a later run might
    succeed where this one couldn't.

    **Bounded retry (game-gated-refresh task, 2026-12-30):** with the
    shift-chart API's real ~3-4 week publication lag, a game "awaiting
    shift data" is an expected, long-lived state, not a transient
    glitch -- retrying EVERY such game EVERY run (the original,
    unbounded behavior) spends one live call per awaiting game, every
    single night, for weeks, for no benefit (the API genuinely hasn't
    published yet). `max_games_per_run` (if given) caps how many
    awaiting games this one run attempts, OLDEST FIRST (so a backlog
    drains in order rather than always retrying the same most-recent
    game and starving older ones); `max_age_days` (if given) makes a
    game that's been awaiting this long since its own `gameDate`
    permanently excluded from retry (`given_up_game_ids` below) --
    there genuinely is a "tried and gave up" outcome now, scoped to
    just this bound, recomputed fresh from today's date every run
    rather than written to disk as a one-way flag. Both `None` (the
    default) preserves the original unbounded-every-game behavior for
    any caller that doesn't opt in.
    """
    schedule = source.get_team_schedule_season(team)
    season = determine_season(schedule)
    finished_games = list_finished_games(schedule, team)

    eligible_games, given_up = games_awaiting_shift_data(
        league, team, finished_games, max_age_days=max_age_days, now=now
    )
    attempt_games = eligible_games if max_games_per_run is None else eligible_games[:max_games_per_run]
    deferred = [g["id"] for g in eligible_games[len(attempt_games) :]]
    attempt_game_ids = {g["id"] for g in attempt_games}

    written: list[int] = []
    skipped: list[int] = []
    unavailable: list[int] = []
    from_api: list[int] = []

    for game in finished_games:
        game_id = game["id"]
        path = shifts_file_path(league, team, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        if game_id not in attempt_game_ids:
            # Either no base document yet (ingest_team_games hasn't run
            # for it -- nothing to reconcile against, try again once it
            # exists) or it's awaiting-but-deferred/given-up this run
            # (see games_awaiting_shift_data above) -- either way, not
            # attempted this run.
            continue

        game_doc_path = game_file_path(league, team, game_id)
        with game_doc_path.open("r", encoding="utf-8") as f:
            game_doc = json.load(f)
        opponent = game_doc["opponent"]
        # Tracked team's own goalies: exact, from this already-ingested
        # game document's own roster (parse_boxscore only ever lists
        # the tracked team's own skaters/goalies) -- no peer-table
        # dependency. The opponent's goalies aren't in this document,
        # so that side falls back to the league-wide peer table.
        tracked_goalie_ids = {g["player_id"] for g in game_doc.get("goalies", [])}
        exclude_ids = tracked_goalie_ids | known_goalie_ids_for_team(league, season, opponent)
        toi_by_player_id = _toi_by_player_id(game_doc["skaters"])

        # The shift-chart API call is a real live HTTP request to an
        # unofficial, undocumented endpoint -- a 404/403/5xx for THIS
        # one game must mark only this game unavailable and move on,
        # never crash the whole run. `CallBudgetExceededError`/
        # `CircuitBreakerOpenError` are deliberately NOT caught here --
        # those are pipeline-level stop conditions, not a per-game data
        # issue (same split PWHL's `enrich_pwhl_games_with_shifts`
        # already makes).
        try:
            chart = source.get_shift_chart(game_id)
        except requests.RequestException as exc:
            print(
                f"[wingdex-pipeline] WARNING: shift data unavailable for game {game_id} "
                f"({exc!r}) -- marking this game's shifts unavailable this run, will "
                "retry on a later run."
            )
            unavailable.append(game_id)
            continue

        if not chart.rows:
            # Not yet published by the primary API (confirmed live lag
            # of ~3-4 weeks, docs/DATA-SOURCES.md 1.10.2) -- NO fallback
            # fetch is attempted (see this function's own docstring,
            # NHL-shift-retry task, 2026-12-30: the legacy HTML reports
            # are confirmed dead and used to waste 2 calls per retry on
            # a guaranteed 404). Marking unavailable for a later-run
            # retry, same as any other per-game failure above.
            print(
                f"[wingdex-pipeline] WARNING: shift-chart API has no rows yet for game "
                f"{game_id} -- not yet published; marking this game's shifts unavailable "
                "this run, will retry on a later run."
            )
            unavailable.append(game_id)
            continue

        intervals = parse_shift_chart_rows(chart, tracked_team=team, exclude_player_ids=exclude_ids)
        source_name = "shiftchart_api"
        source_endpoint = chart.source_endpoint
        raw_bytes = chart.raw_bytes

        max_diff = _max_reconciliation_diff(intervals, toi_by_player_id)
        if max_diff > RECONCILIATION_TOLERANCE_SECONDS:
            print(
                f"[wingdex-pipeline] WARNING: game {game_id} shifts ({source_name}) did not "
                f"reconcile to boxscore TOI (max diff {max_diff}s > "
                f"{RECONCILIATION_TOLERANCE_SECONDS}s tolerance) -- marking unavailable "
                "rather than publishing an unreconciled shift list."
            )
            unavailable.append(game_id)
            continue

        document = GameShiftsDocument(
            league=league,
            game_id=game_id,
            team=team,
            source=source_name,
            source_endpoint=source_endpoint,
            fetched_at=now_iso(),
            raw_response_hash=hashlib.sha256(raw_bytes).hexdigest(),
            reconciliation_max_diff_seconds=max_diff,
            shifts=intervals,
        )
        document_dict = document.to_dict()
        validate_document(document_dict, "shifts.schema.json")

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(document_dict, f, indent=2)
            f.write("\n")
        written.append(game_id)
        from_api.append(game_id)

    return NHLShiftsIngestResult(
        written_game_ids=written,
        skipped_game_ids=skipped,
        unavailable_game_ids=unavailable,
        shiftchart_source_game_ids=from_api,
        deferred_game_ids=deferred,
        given_up_game_ids=given_up,
    )


@dataclass(frozen=True)
class ShiftsEnrichmentResult:
    """Outcome of `enrich_pwhl_games_with_shifts` -- disjoint, every
    finished game id this run knew about lands in exactly one list.
    """

    fetched_game_ids: list[int]
    unavailable_game_ids: list[int]
    already_done_game_ids: list[int]


def _write_pwhl_shift_intervals_if_missing(
    fetched_shifts, *, merged_doc: dict, league: str, team_code: str, game_id: int
) -> None:
    """Parses the SAME already-fetched `gameshifts` response a second
    way (individual intervals, not totals -- see
    sources/pwhl.parse_game_shift_intervals) and writes
    `data/<league>/<team>/shifts/<id>.json` if it doesn't already exist.
    Reconciles against the tracked team's own real, just-merged boxscore
    TOI (`merged_doc["skaters"]`) before writing -- a game that doesn't
    reconcile within tolerance is left unwritten, same fail-closed
    posture as the NHL side, and (per this function's caller) will only
    be retried if its GAME document is ever deleted and re-ingested,
    since `skater_toi_available` already marks the base merge as done
    regardless of this separate write's outcome.
    """
    path = shifts_file_path(league, team_code, game_id)
    if path.exists():
        return

    season = merged_doc["season"]
    opponent = merged_doc["opponent"]
    home_away = merged_doc["home_away"]
    home_code = team_code if home_away == "home" else opponent
    visitor_code = opponent if home_away == "home" else team_code
    # Tracked team's own goalies: exact, from this already-ingested game
    # document's own roster -- no peer-table dependency (avoids the
    # ordering problem of needing this RUN's own freshly-refreshed peer
    # table). The opponent's goalies aren't in this document at all
    # (parse_game_summary only ever lists the tracked team's own
    # skaters/goalies), so that side still falls back to the
    # league-wide peer table, same limitation documented on
    # `known_goalie_ids_for_team`.
    tracked_goalie_ids = {g["player_id"] for g in merged_doc.get("goalies", [])}
    exclude_ids = tracked_goalie_ids | known_goalie_ids_for_team(league, season, opponent)

    intervals = parse_game_shift_intervals(
        fetched_shifts,
        game_id=game_id,
        home_team_code=home_code,
        visitor_team_code=visitor_code,
        tracked_team_code=team_code,
        exclude_player_ids=exclude_ids,
    )
    toi_by_player_id = _toi_by_player_id(merged_doc["skaters"])
    max_diff = _max_reconciliation_diff(intervals, toi_by_player_id)
    if max_diff > RECONCILIATION_TOLERANCE_SECONDS:
        print(
            f"[wingdex-pipeline] WARNING: PWHL game {game_id} shift intervals did not "
            f"reconcile to boxscore TOI (max diff {max_diff}s > "
            f"{RECONCILIATION_TOLERANCE_SECONDS}s tolerance) -- not publishing an "
            "unreconciled shift list for this game."
        )
        return

    document = GameShiftsDocument(
        league=league,
        game_id=game_id,
        team=team_code,
        source="gameshifts",
        source_endpoint=fetched_shifts.source_endpoint,
        fetched_at=now_iso(),
        raw_response_hash=hashlib.sha256(fetched_shifts.raw_bytes).hexdigest(),
        reconciliation_max_diff_seconds=max_diff,
        shifts=intervals,
    )
    document_dict = document.to_dict()
    validate_document(document_dict, "shifts.schema.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document_dict, f, indent=2)
        f.write("\n")


def enrich_pwhl_games_with_shifts(
    source: PWHLSource,
    *,
    league: str,
    team_code: str,
    game_ids: list[int],
    pending_documents: dict[int, dict] | None = None,
) -> ShiftsEnrichmentResult:
    """For every finished game id in `game_ids`, fetch+parse `gameshifts`
    and merge it in exactly once; mark the game `skater_toi_available=
    False` instead of raising if the fetch or parse fails for that one
    game. A `CircuitBreakerOpenError`/`CallBudgetExceededError` from
    `source.get_game_shifts` is NOT caught here -- those are pipeline-
    level stop conditions (the API is unreachable / the run's whole
    budget is gone), not a per-game data issue, and must abort the run
    the same way they would anywhere else this pipeline makes a live
    call.

    `pending_documents` (keyed by game_id): in-memory base documents the
    caller just built THIS run but has not written to disk yet -- every
    one of these is a brand-new game and therefore always gets a shifts
    attempt (there's no "already done" question for a document that
    doesn't exist on disk yet). This function performs the FIRST and
    ONLY write for these, merging shifts in before the base document
    ever hits disk -- deliberately not two separate writes (base, then
    enrich), which would otherwise make a freshly-ingested game
    indistinguishable on disk from one that's already had a shifts
    attempt (both would carry a `skater_toi_available` key immediately),
    defeating the "already attempted" signal below.

    Every OTHER id in `game_ids` (not in `pending_documents`) is read
    from disk: a document already carrying a `skater_toi_available` key
    is "already attempted" and skipped; one without it predates this
    Phase C feature and gets backfilled the same way.
    """
    pending_documents = pending_documents or {}
    fetched: list[int] = []
    unavailable: list[int] = []
    already_done: list[int] = []

    for game_id in game_ids:
        path = game_file_path(league, team_code, game_id)
        is_pending = game_id in pending_documents

        if is_pending:
            doc = pending_documents[game_id]
        else:
            if not path.exists():
                # Every non-pending id in game_ids already existed on
                # disk before this run -- this branch should be
                # unreachable, but a missing file is a different,
                # already-fail-closed problem
                # (check_schedule_completeness below), not this
                # function's concern.
                continue

            with path.open("r", encoding="utf-8") as f:
                doc = json.load(f)

            if "skater_toi_available" in doc:
                already_done.append(game_id)
                continue

        try:
            fetched_shifts = source.get_game_shifts(game_id)
            shift_totals = parse_game_shifts(fetched_shifts)
            merged = merge_shifts_into_game_document(
                doc,
                shift_totals,
                source_endpoint=fetched_shifts.source_endpoint,
                raw_response_hash=hashlib.sha256(fetched_shifts.raw_bytes).hexdigest(),
            )
            fetched.append(game_id)
            # Linemates/deployment task (Phase 3): the SAME gameshifts
            # response this merge already fetched also carries real
            # individual shift intervals (both teams) -- parsed a
            # second time, into a separate per-game document, at ZERO
            # extra live-call cost. Its own idempotency check (does the
            # shifts/ file exist yet) is independent of
            # `skater_toi_available` above, since the two documents
            # serve different features and one can exist without the
            # other (e.g. a game ingested before this feature existed).
            _write_pwhl_shift_intervals_if_missing(
                fetched_shifts, merged_doc=merged, league=league, team_code=team_code, game_id=game_id
            )
        except (requests.RequestException, ValueError) as exc:
            print(
                f"[wingdex-pipeline] WARNING: gameshifts unavailable for PWHL game "
                f"{game_id} ({exc!r}) -- marking this game's skater TOI unavailable "
                "rather than guessing. This game will NOT be retried automatically "
                "(see ingest.py's module docstring); delete its file to force a refetch.",
            )
            merged = merge_shifts_into_game_document(doc, None, source_endpoint=None, raw_response_hash=None)
            unavailable.append(game_id)

        validate_document(merged, "game_player_stats.schema.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
            f.write("\n")

    return ShiftsEnrichmentResult(
        fetched_game_ids=fetched,
        unavailable_game_ids=unavailable,
        already_done_game_ids=already_done,
    )


# --- PWHL shot events (Phase 1, PWHL shot-event task, 2026-12-23) ---

# Below this fraction of a game's real goals confirmed on-ice (per the
# already-ingested shift intervals, at the goal's own elapsed second),
# that game's shots are still written (goal/shot/block totals are
# independently validated against the box score, see
# `_print_pwhl_shot_validation` -- they don't depend on shift
# alignment at all) but excluded from `metrics/line_effectiveness.py`'s
# trio-attribution qualifying set (`GameShotsDocument.
# line_attribution_reliable=False`) -- "unavailable for line stats,"
# per this feature's own task. PROPOSED, not owner-locked against real
# data: checked against the only 3 real finished Clutch games on file
# this season (docs/DATA-SOURCES.md 2.13) -- 2 of 3 games hit 100%
# (9/9, 5/5 real goals confirmed on-ice); the third hit 2/3 (67%,one
# real goal landed in a genuine gap between two of that scorer's own
# recorded shifts, root cause not pursued further -- a gameshifts feed
# gap for that one player around that one moment, not a parsing bug,
# confirmed by inspecting the raw shift list directly). 0.5 was chosen
# to keep that one isolated, already-diagnosed gap from excluding an
# entire game's trio attribution over a single anomalous event, while
# still catching a genuinely broken/misaligned game (most goals
# missing) -- revisit once more real PWHL games exist to check this
# against.
SCORER_ON_ICE_RELIABILITY_THRESHOLD = 0.5


def _scorer_on_ice(shifts: list[ShiftInterval], *, player_id: int, period: int, elapsed_seconds: int) -> bool:
    """Was `player_id` on the ice (per already-ingested shift intervals)
    at this exact (period, elapsed_seconds) moment? Inclusive of a
    shift's own `end_seconds` -- confirmed necessary against real data
    (docs/DATA-SOURCES.md 2.13): two of the three real scorer-on-ice
    misses found during validation were a goal recorded at the EXACT
    second a shift was recorded as ending (an independent-clock
    rounding artifact between the two feeds' own timestamps, not a
    real "she was already on the bench" case) -- an exclusive end bound
    misses both; an inclusive one catches both correctly.
    """
    return any(
        s.player_id == player_id
        and s.period == period
        and s.start_seconds <= elapsed_seconds <= s.end_seconds
        for s in shifts
    )


def _print_pwhl_shot_validation(
    *, game_id: int, game_doc: dict, shots: list[ShotEvent], hit_rate: tuple[int, int]
) -> None:
    """Prints the real reconciliation numbers this task asked for --
    see docs/DATA-SOURCES.md 2.13 for the full derivation of WHY these
    particular comparisons (not the box score's own `shots_on` field,
    which turned out to be a quality-tier-gated subset, not real total
    shots-on-goal -- confirmed against real per-player data) are the
    correct ones. Soft/non-blocking (print only) -- same posture as
    `completeness.py`'s other PWHL-specific checks, not a hard
    fail-closed gate, since this is the first live rollout of a brand
    new check.
    """
    team_code = game_doc["team"]
    tracked_goals = sum(1 for s in shots if s.outcome == "goal" and s.shooter_team == team_code)
    box_goals = sum(sk["goals"] for sk in game_doc["skaters"])
    opponent_goals_from_shots = sum(1 for s in shots if s.outcome == "goal" and s.shooter_team != team_code)
    opponent_on_net_from_shots = sum(
        1 for s in shots if s.outcome in ("goal", "save") and s.shooter_team != team_code
    )
    box_goalie_rows = game_doc["goalies"]
    box_goals_against = sum(g["goals_against"] for g in box_goalie_rows)
    box_shots_against = sum(g["shots_against"] for g in box_goalie_rows)

    block_mismatches = 0
    blocks_by_blocker: dict[int, int] = {}
    for s in shots:
        if s.outcome == "block" and s.blocker_id is not None:
            blocks_by_blocker[s.blocker_id] = blocks_by_blocker.get(s.blocker_id, 0) + 1
    for sk in game_doc["skaters"]:
        if blocks_by_blocker.get(sk["player_id"], 0) != sk["blocked_shots"]:
            block_mismatches += 1

    matched, checked = hit_rate
    print(
        f"  game {game_id}: goals {team_code}={tracked_goals} (box={box_goals}), "
        f"opponent={opponent_goals_from_shots} (box goals_against={box_goals_against}); "
        f"opponent shots-on-goal={opponent_on_net_from_shots} (box shots_against={box_shots_against}); "
        f"blocked-shot-per-player mismatches={block_mismatches}/{len(game_doc['skaters'])}; "
        f"scorer-on-ice hit rate={matched}/{checked}"
    )
    if tracked_goals != box_goals or opponent_goals_from_shots != box_goals_against:
        print(
            f"[wingdex-pipeline] WARNING: game {game_id} goal count mismatch vs box score -- "
            "see numbers above."
        )
    if opponent_on_net_from_shots != box_shots_against:
        print(
            f"[wingdex-pipeline] WARNING: game {game_id} opponent shots-on-goal mismatch vs box "
            "score goalie shots_against -- see numbers above."
        )
    if block_mismatches:
        print(
            f"[wingdex-pipeline] WARNING: game {game_id} has {block_mismatches} player(s) whose "
            "blocked-shot count from play-by-play doesn't match their own box score total."
        )


@dataclass(frozen=True)
class PWHLShotsIngestResult:
    written_game_ids: list[int]
    skipped_game_ids: list[int]
    unreliable_line_attribution_game_ids: list[int]


def ingest_pwhl_team_shots(
    source: PWHLSource, *, league: str, team_code: str, team_id: str, finished_game_ids: list[int]
) -> PWHLShotsIngestResult:
    """One extra `pxpverbose` call per finished game not already written
    to `data/<league>/<team>/shots/<id>.json` -- PWHL counterpart of
    `ingest_team_shots` (NHL). `finished_game_ids` is passed in by the
    caller (every id `ingest_pwhl_team_games` already knows about, new
    or previously-ingested) rather than re-derived from a fresh
    schedule/season/team-id lookup, so this costs exactly the nightly
    budget docs/METRICS.md promises -- +1 call per NEW finished game,
    never +3 more to re-resolve a season/team/schedule this run's own
    `ingest_pwhl_team_games` call already resolved.

    Strength state (ev/pp/pk/other) is derived from this game's own
    already-ingested shift intervals (if any -- a game whose shifts
    aren't on disk yet gets `strength_state="other"` for every shot,
    never guessed) via the same `metrics.deployment` sweep/smoothing
    `metrics/lines.py` and `metrics/deployment.py` already use
    elsewhere -- see `sources.pwhl.parse_play_by_play_shots`'s
    `state_lookup` callable.

    See `_print_pwhl_shot_validation`/`SCORER_ON_ICE_RELIABILITY_THRESHOLD`
    for the real validation this performs and reports for every new
    game (goals, opponent shots-on-goal, per-player blocked-shot
    reconciliation, and the scorer-on-ice alignment check).
    """
    written: list[int] = []
    skipped: list[int] = []
    unreliable: list[int] = []
    segment_seconds = min_strength_segment_seconds(league)
    zones_config = shot_zones_config(league)

    for game_id in finished_game_ids:
        path = shots_file_path(league, team_code, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        game_doc_path = game_file_path(league, team_code, game_id)
        if not game_doc_path.exists():
            # Base document not ingested yet this run -- nothing to
            # validate/attribute against. Skip, retry on a later run.
            continue
        with game_doc_path.open("r", encoding="utf-8") as f:
            game_doc = json.load(f)

        shifts_path = shifts_file_path(league, team_code, game_id)
        shifts: list[ShiftInterval] = []
        segments = None
        if shifts_path.exists():
            with shifts_path.open("r", encoding="utf-8") as f:
                shift_dicts = json.load(f)["shifts"]
            shifts = [shift_interval_from_dict(s) for s in shift_dicts]
            segments = smooth_strength_segments(
                all_strength_segments(shifts), min_segment_seconds=segment_seconds
            )

        def _state_lookup(period: int, elapsed_seconds: int, _segments=segments) -> str | None:
            if _segments is None:
                return None
            return state_at(_segments, period=period, elapsed_seconds=elapsed_seconds)

        fetched = source.get_play_by_play(game_id)
        shots = parse_pwhl_play_by_play_shots(
            fetched,
            game_id=game_id,
            game_date=game_doc["game_date"],
            tracked_team_id=team_id,
            tracked_team_code=team_code,
            opponent_team_code=game_doc["opponent"],
            state_lookup=_state_lookup if segments is not None else None,
            zones_config=zones_config,
        )

        goal_checks = extract_goal_scorer_checks(fetched)
        if shifts:
            checked = len(goal_checks)
            matched = sum(
                1
                for g in goal_checks
                if _scorer_on_ice(
                    shifts, player_id=g.scorer_id, period=g.period, elapsed_seconds=g.elapsed_seconds
                )
            )
        else:
            checked = 0
            matched = 0
        reliable = checked == 0 or (matched / checked) >= SCORER_ON_ICE_RELIABILITY_THRESHOLD
        if not reliable:
            unreliable.append(game_id)
            print(
                f"[wingdex-pipeline] WARNING: game {game_id} scorer-on-ice hit rate "
                f"{matched}/{checked} is below the {SCORER_ON_ICE_RELIABILITY_THRESHOLD:.0%} "
                "reliability threshold -- writing this game's shots (goal/shot/block totals "
                "are independently validated against the box score) but excluding it from "
                "line-effectiveness trio attribution."
            )

        _print_pwhl_shot_validation(
            game_id=game_id, game_doc=game_doc, shots=shots, hit_rate=(matched, checked)
        )

        document = GameShotsDocument(
            league=league,
            game_id=game_id,
            team=team_code,
            source_endpoint=fetched.source_endpoint,
            fetched_at=now_iso(),
            raw_response_hash=hashlib.sha256(fetched.raw_bytes).hexdigest(),
            scorer_on_ice_goals_checked=checked,
            scorer_on_ice_goals_matched=matched,
            line_attribution_reliable=reliable,
            shots=shots,
        )
        document_dict = document.to_dict()
        validate_document(document_dict, "shots.schema.json")

        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(document_dict, f, indent=2)
            f.write("\n")
        written.append(game_id)

    return PWHLShotsIngestResult(
        written_game_ids=written, skipped_game_ids=skipped, unreliable_line_attribution_game_ids=unreliable
    )


@dataclass(frozen=True)
class PWHLIngestResult:
    season_id: str
    team_id: str
    team_code: str
    written_game_ids: list[int]
    skipped_game_ids: list[int]
    shifts: ShiftsEnrichmentResult


def ingest_pwhl_team_games(
    source: PWHLSource,
    *,
    team_code: str,
    league: str = "pwhl",
    check_toi_plausibility: bool = True,
) -> PWHLIngestResult:
    """PWHL counterpart of `ingest_team_games` -- see sources/pwhl.py's
    module docstring for the endpoint shapes this is built from. Same
    idempotency contract: a game already on disk at
    data/<league>/<team>/games/<id>.json is never refetched for its
    gamesummary. Its gameshifts (skater TOI) fetch has the SAME
    idempotency contract but is a separate pass -- see
    `enrich_pwhl_games_with_shifts` and this module's own docstring.

    Costs 3 live calls before the first game fetch (seasons,
    teamsbyseason, schedule), then 1 per NEW finished game for
    gamesummary, plus 1 more per finished game whose shifts haven't been
    attempted yet (every finished game, the first time this runs against
    real data) -- independent of `peers.refresh_pwhl_league_peers`'s own
    2.

    `check_toi_plausibility` (default True): set False against fixtures
    (same `source_name == "live"` gating `wingdex_pipeline.cli.run_pwhl`
    already applies to `compute_and_write_player_metrics`'s own
    `check_completeness`). The committed PWHL fixtures deliberately
    trim a game's own `skaters` list to 3-4 real players for file size
    (see tests/fixtures/pwhl/README.md) -- real, but not a real team's
    full roster, so the ratio this check expects (full team skater TOI
    vs. the game's goalie-TOI proxy) is meaningless against it. This is
    NOT the same gate as `check_schedule_completeness` just below, which
    only compares game-id counts and stays meaningful (and on) for
    fixtures too.
    """
    seasons = source.get_seasons()
    season_row = pwhl_latest_regular_season(seasons)
    season_id = str(season_row["season_id"])

    teams = source.get_teams_by_season(season_id)
    team_id = resolve_team_id(teams, team_code)
    code_by_id = team_code_by_id(teams)

    schedule = source.get_schedule(team_id=team_id, season_id=season_id)
    finished_ids = list_finished_game_ids(schedule.rows)

    written: list[int] = []
    skipped: list[int] = []
    pending_documents: dict[int, dict] = {}
    for game_id in finished_ids:
        path = game_file_path(league, team_code, game_id)
        if path.exists():
            skipped.append(game_id)
            continue

        fetched = source.get_game_summary(game_id)
        document = parse_game_summary(
            fetched,
            season=season_id,
            team_id=team_id,
            team_code=team_code,
            team_code_by_id_map=code_by_id,
            fetched_at=now_iso(),
        )
        document_dict = document.to_dict()
        # Not written to disk yet -- deliberately deferred until after
        # the shifts enrichment pass below merges in real per-game TOI,
        # so a brand-new game gets exactly one write, not two (see
        # enrich_pwhl_games_with_shifts's own docstring on why two
        # writes would break its "already attempted" signal).
        pending_documents[game_id] = document_dict
        written.append(game_id)

    shifts_result = enrich_pwhl_games_with_shifts(
        source,
        league=league,
        team_code=team_code,
        game_ids=finished_ids,
        pending_documents=pending_documents,
    )

    check_schedule_completeness(set(finished_ids), league=league, team=team_code)

    # Plausibility check on the freshly-merged TOI (completeness.py's
    # module docstring has the thresholds and reasoning) -- runs over
    # every one of this team's own finished-game documents currently on
    # disk, not just the ones this run touched, since a prior run's
    # already-merged games are just as much "this run's published data"
    # as anything written just now. Skipped against fixtures -- see this
    # function's own docstring on `check_toi_plausibility`.
    if check_toi_plausibility:
        all_docs = []
        for game_id in finished_ids:
            path = game_file_path(league, team_code, game_id)
            if path.exists():
                with path.open("r", encoding="utf-8") as f:
                    all_docs.append(json.load(f))
        check_game_toi_plausibility(all_docs, league=league)

    return PWHLIngestResult(
        season_id=season_id,
        team_id=team_id,
        team_code=team_code,
        written_game_ids=written,
        skipped_game_ids=skipped,
        shifts=shifts_result,
    )
