"""Contract canary: a loud, specific check that each external endpoint
this pipeline depends on still returns the shape our parsing code
actually reads.

**Why this exists.** On 2026-12-17 we found live that
`api.nhle.com/stats/rest`'s `skater/summary`, `skater/realtime`, and
`goalie/summary` reports had started rejecting every previously-working
query shape with HTTP 400 and a terse `{"message": "Unsupported request
(<CODE>)"}` body (see `docs/DATA-SOURCES.md` section 1.9 for the full
bisection). That particular failure mode already surfaces loudly on its
own (`requests.HTTPError`, pipeline run exits nonzero) -- but the other
failure mode, a *successful* response whose shape quietly changed (a
renamed field, a dropped one), would currently surface as a bare
`KeyError` deep inside `peers.py` or `metrics/career.py`, with no hint
about which endpoint or field broke. This module exists for that second
case: a small, explicit, separately-testable statement of exactly which
fields our code reads from each report, checked on purpose rather than
discovered by accident.

**Deliberately narrow.** These checks assert only the fields this
pipeline's parsing code actually reads (see `peers.py`'s
`merge_skater_peers`/`parse_goalie_peers` and `metrics/career.py`'s
`_normalize_skater_season_row`/`_normalize_goalie_season_row` for where
each field list came from) -- this is not an attempt to document the
full shape of an undocumented API, which would be a losing, never-ending
chase.

**Two uses, two different costs:**

1. `tests/test_contract_canary.py` runs every check below against every
   committed fixture, fully offline, as part of the normal test suite.
   This mostly guards against a fixture drifting from what the parsing
   code expects (e.g. a hand-edit, or a stale fixture after a parsing
   change) -- cheap and automatic, but it CANNOT detect a real upstream
   change, because fixtures never change on their own.
2. `run_live_canary` (wired to `wingdex-pipeline canary`, see cli.py)
   makes one cheap live call per (report type x query shape) this
   pipeline depends on -- 7 calls total, still a single-row-per-call,
   no-pagination check, not the ~19-call full league pull `peers.py`
   makes on a real run. There are deliberately **two query shapes
   checked per report, as separate, separately-reported checks**:
   - `*_league_wide` -- the season-filtered, no-playerId shape
     `peers.py` uses (via `get_*_sample`, a single small page, not the
     full paginated pull).
   - `*_career` -- the playerId-filtered shape `metrics/career.py` uses
     (via `get_*_rows_for_player`).
   **Why separate, not combined:** section 1.9 documents these two
   shapes failing independently, for different reasons, on the same
   day (one is now confirmed fixed, the other is not, as of this
   writing) -- a single merged "stats/rest is broken" result would
   have hidden that distinction. Reporting them separately means a
   future failure tells you which *query shape* broke, not just which
   *report type*. This canary confirms "is the shape of a successful
   response still what we read" for each; it does not attempt every
   possible query variant (e.g. the full paginated league pull) --
   that would stop being lightweight. Not part of the nightly `run`
   command's own call budget -- see its docstring on why it's a
   separate, explicit, on-demand tool.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.metrics.career import CAREER_SEASON_LO, previous_season_id
from wingdex_pipeline.sources.nhl import NHLSource
from wingdex_pipeline.sources.pwhl import PWHLSource, list_finished_game_ids, resolve_team_id
from wingdex_pipeline.sources.pwhl import latest_regular_season as pwhl_latest_regular_season


class ContractViolation(Exception):
    """A response no longer has the shape our parsing code reads."""


def _require(row: dict[str, Any], fields: list[str], *, context: str) -> None:
    missing = [f for f in fields if f not in row]
    if missing:
        raise ContractViolation(
            f"{context}: missing expected field(s) {missing} (row had: {sorted(row.keys())})"
        )


def check_skater_summary_rows(rows: list[dict[str, Any]]) -> None:
    """Fields `peers.merge_skater_peers` reads via `[...]` (required,
    not `.get`) from a skater/summary row -- the same report type
    whether queried by season (peers.py) or by playerId
    (metrics/career.py's `_normalize_skater_season_row`, which also
    needs `seasonId` and reads `timeOnIcePerGame`/`points`/`shots` via
    `.get`, so they're not required here).
    """
    if not rows:
        raise ContractViolation("skater/summary: expected at least one row, got zero")
    _require(
        rows[0],
        [
            "playerId",
            "seasonId",
            "gamesPlayed",
            "points",
            "shots",
            "goals",
            "assists",
            "positionCode",
            "skaterFullName",
            "teamAbbrevs",
        ],
        context="skater/summary row",
    )


def check_skater_realtime_rows(rows: list[dict[str, Any]]) -> None:
    """`playerId` is the only field read as required (it's the join key
    back to a skater/summary row, in both peers.py and career.py);
    hits/blockedShots/giveaways/takeaways are all read via `.get`,
    because a player genuinely can be missing one of these in a given
    season (observed live, not hypothetical) without that being a
    contract break.
    """
    if not rows:
        raise ContractViolation("skater/realtime: expected at least one row, got zero")
    _require(rows[0], ["playerId", "seasonId"], context="skater/realtime row")


def check_skater_summary_career_row(rows: list[dict[str, Any]]) -> None:
    """The career (isAggregate=true, name-filtered) shape is NOT the
    same row shape as the league-wide per-season pull above --
    confirmed live 2026-12-18 (see docs/DATA-SOURCES.md 1.9.3):
    `isAggregate=true` collapses every season/team into one row and
    drops `seasonId`/`teamAbbrevs` entirely. Checking this shape against
    `check_skater_summary_rows` (as an earlier version of this canary
    did) would always fail on a perfectly healthy response. These are
    the fields `metrics/career.py`'s `_sum_skater_summary_rows` actually
    reads (`gamesPlayed`/`timeOnIcePerGame`/`points`/`shots` via `.get`,
    `playerId` as the hard match key) -- required here anyway, even
    though career.py itself tolerates their absence with `or 0`, because
    THIS canary's whole purpose is catching a silent rename before it
    turns into a silently-wrong zero instead of a loud KeyError.
    """
    if not rows:
        raise ContractViolation("skater/summary (career): expected at least one row, got zero")
    _require(
        rows[0],
        ["playerId", "gamesPlayed", "timeOnIcePerGame", "points", "shots", "skaterFullName"],
        context="skater/summary (career) row",
    )


def check_skater_realtime_career_row(rows: list[dict[str, Any]]) -> None:
    """See check_skater_summary_career_row -- same isAggregate=true
    shape, no seasonId. Fields `_sum_skater_realtime_rows` reads.
    """
    if not rows:
        raise ContractViolation("skater/realtime (career): expected at least one row, got zero")
    _require(rows[0], ["playerId", "hits", "blockedShots"], context="skater/realtime (career) row")


def check_player_id_match(rows: list[dict[str, Any]], player_id: int, *, context: str) -> None:
    """The career fetch is name-filtered, not playerId-filtered (see
    docs/DATA-SOURCES.md 1.9.3) -- a `likeIgnoreCase "%name%"` substring
    match could in principle return someone else's row, or nobody's.
    This is the live canary's version of metrics/career.py's own
    `_matching_rows` safety check: confirm the response actually
    contains OUR player, not just that its shape parses.
    """
    if not rows:
        raise ContractViolation(f"{context}: expected at least one row for player_id={player_id}, got zero")
    matched = [r for r in rows if r.get("playerId") == player_id]
    if not matched:
        raise ContractViolation(
            f"{context}: no row matched player_id={player_id} "
            f"(got playerIds: {[r.get('playerId') for r in rows]})"
        )


def check_goalie_summary_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ContractViolation("goalie/summary: expected at least one row, got zero")
    _require(
        rows[0],
        [
            "playerId",
            "seasonId",
            "goalieFullName",
            "teamAbbrevs",
            "gamesPlayed",
            "wins",
            "losses",
            "shotsAgainst",
            "saves",
            "goalsAgainst",
            "shutouts",
        ],
        context="goalie/summary row",
    )


def check_goalie_summary_career_row(rows: list[dict[str, Any]]) -> None:
    """Career (isAggregate=true, name-filtered) shape -- no
    `seasonId`/`teamAbbrevs`, same reasoning as
    check_skater_summary_career_row. Fields `_sum_goalie_summary_rows`
    reads. Unlike the skater summary career row, goalie/summary's
    `timeOnIce` here is confirmed live to already be a TOTAL across the
    queried range, not a per-game average -- still just a field-presence
    check here, the unit distinction lives in career.py's own comment.
    """
    if not rows:
        raise ContractViolation("goalie/summary (career): expected at least one row, got zero")
    _require(
        rows[0],
        ["playerId", "gamesPlayed", "timeOnIce", "shotsAgainst", "saves", "goalsAgainst", "goalieFullName"],
        context="goalie/summary (career) row",
    )


def check_boxscore(data: dict[str, Any]) -> None:
    """The nested shape `sources.nhl.parse_boxscore` reads: both teams'
    abbrevs (to decide home/away/opponent), and both sides' three player
    groups (forwards/defense/goalies) under playerByGameStats -- it's
    fine for a group to be an empty list (a team dressing zero of one
    group would be bizarre but not a contract break), just not absent.
    """
    _require(data, ["id", "awayTeam", "homeTeam", "playerByGameStats"], context="boxscore")
    for side in ("awayTeam", "homeTeam"):
        _require(data[side], ["abbrev"], context=f"boxscore.{side}")
    stats = data["playerByGameStats"]
    for side_key in ("awayTeam", "homeTeam"):
        _require(stats, [side_key], context="boxscore.playerByGameStats")
        side_stats = stats[side_key]
        for group in ("forwards", "defense", "goalies"):
            if group not in side_stats:
                raise ContractViolation(
                    f"boxscore.playerByGameStats.{side_key}: missing group {group!r} "
                    f"(had: {sorted(side_stats.keys())})"
                )


@dataclass(frozen=True)
class CanaryCheckResult:
    endpoint: str
    ok: bool
    detail: str


def _try(results: list[CanaryCheckResult], endpoint: str, fn: Callable[[], None]) -> None:
    """Run one check, never letting it raise past this point -- so one
    endpoint failing doesn't stop the rest from being checked and
    reported in the same pass.
    """
    try:
        fn()
        results.append(CanaryCheckResult(endpoint, True, "ok"))
    except Exception as exc:  # noqa: BLE001 - deliberately broad, see docstring
        results.append(CanaryCheckResult(endpoint, False, f"{type(exc).__name__}: {exc}"))


def run_live_canary(
    source: NHLSource,
    *,
    sample_player_id: int,
    sample_player_name: str,
    sample_goalie_id: int,
    sample_goalie_name: str,
    sample_game_id: int,
    sample_season: str,
) -> list[CanaryCheckResult]:
    """One cheap live (or fixture) call per (report type x query shape)
    this pipeline depends on, each checked against this module's
    check_* functions. See the module docstring for why the league-wide
    and career (name-filtered, see docs/DATA-SOURCES.md 1.9.3) shapes
    are checked separately rather than treated as one "stats/rest"
    check.

    `sample_player_name`/`sample_goalie_name` must be the REAL full name
    (from the league peer table, not an abbreviated boxscore name -- see
    metrics/player_metrics.py's call site) for `sample_player_id`/
    `sample_goalie_id`, since the career fetch is now name-filtered. The
    `_career` checks additionally assert the response's own `playerId`
    actually matches the sample id (`check_player_id_match`), not just
    that the response shape parses -- the real risk this shape
    introduced (a substring name match finding the wrong player, or no
    one) that playerId-filtering never had.
    """
    results: list[CanaryCheckResult] = []
    season_lo = CAREER_SEASON_LO
    season_hi = previous_season_id(sample_season)

    _try(results, "boxscore", lambda: check_boxscore(source.get_boxscore(sample_game_id).data))

    _try(
        results,
        "skater_summary_league_wide",
        lambda: check_skater_summary_rows(source.get_skater_summary_sample(sample_season).rows),
    )

    def _check_skater_summary_career() -> None:
        rows = source.get_skater_summary_rows_for_player(
            sample_player_id, sample_player_name, season_lo=season_lo, season_hi=season_hi
        ).rows
        check_skater_summary_career_row(rows)
        check_player_id_match(rows, sample_player_id, context="skater_summary_career")

    _try(results, "skater_summary_career", _check_skater_summary_career)

    _try(
        results,
        "skater_realtime_league_wide",
        lambda: check_skater_realtime_rows(source.get_skater_realtime_sample(sample_season).rows),
    )

    def _check_skater_realtime_career() -> None:
        rows = source.get_skater_realtime_rows_for_player(
            sample_player_id, sample_player_name, season_lo=season_lo, season_hi=season_hi
        ).rows
        check_skater_realtime_career_row(rows)
        check_player_id_match(rows, sample_player_id, context="skater_realtime_career")

    _try(results, "skater_realtime_career", _check_skater_realtime_career)

    _try(
        results,
        "goalie_summary_league_wide",
        lambda: check_goalie_summary_rows(source.get_goalie_summary_sample(sample_season).rows),
    )

    def _check_goalie_summary_career() -> None:
        rows = source.get_goalie_summary_rows_for_player(
            sample_goalie_id, sample_goalie_name, season_lo=season_lo, season_hi=season_hi
        ).rows
        check_goalie_summary_career_row(rows)
        check_player_id_match(rows, sample_goalie_id, context="goalie_summary_career")

    _try(results, "goalie_summary_career", _check_goalie_summary_career)

    return results


# PWHL/HockeyTech checks (Phase B). Same "deliberately narrow" scope as
# the NHL checks above: only the fields this pipeline's own parsing code
# (sources/pwhl.py) actually reads, not a full documentation of an
# undocumented feed. No career check exists -- there is no per-player
# career endpoint on this feed at all (docs/DATA-SOURCES.md 2.8).
def check_pwhl_schedule_row(row: dict[str, Any]) -> None:
    _require(row, ["game_id", "home_goal_count", "visiting_goal_count"], context="pwhl schedule row")


def check_pwhl_game_summary(data: dict[str, Any]) -> None:
    """Fields `sources.pwhl.parse_game_summary` reads: the game-level
    meta block, and both team lineups' player/goalie lists present (an
    empty list would be bizarre but not a contract break, same
    reasoning as `check_boxscore`).
    """
    try:
        gs = data["GC"]["Gamesummary"]
    except KeyError as exc:
        raise ContractViolation(
            f"pwhl gamesummary: missing GC.Gamesummary (had: {sorted(data.keys())})"
        ) from exc
    _require(gs, ["meta", "home_team_lineup", "visitor_team_lineup"], context="pwhl gamesummary")
    _require(gs["meta"], ["id", "home_team", "visiting_team", "date_played"], context="pwhl gamesummary.meta")
    for key in ("home_team_lineup", "visitor_team_lineup"):
        _require(gs[key], ["players", "goalies"], context=f"pwhl gamesummary.{key}")


def check_pwhl_game_shifts(data: dict[str, Any]) -> None:
    """Fields `sources.pwhl.parse_game_shifts` reads (Phase C, docs/
    DATA-SOURCES.md 2.11.1): the `SiteKit.Gameshifts.{home,visitor}`
    envelope, and `player_id` present on at least one entry on
    whichever side has players (an empty side would be bizarre but not
    a contract break, same reasoning as `check_pwhl_game_summary`'s
    lineup lists) -- `shifts` itself isn't required present/non-empty
    here, since `parse_game_shifts` already tolerates a player with no
    shifts recorded (treated as 0 TOI, not a contract break).
    """
    try:
        sections = data["SiteKit"]["Gameshifts"]
        home = sections["home"]
        visitor = sections["visitor"]
    except KeyError as exc:
        raise ContractViolation(
            f"pwhl gameshifts: missing SiteKit.Gameshifts.home/visitor (had: {sorted(data.keys())})"
        ) from exc
    for side_name, side in (("home", home), ("visitor", visitor)):
        if side:
            _require(side[0], ["player_id"], context=f"pwhl gameshifts.{side_name}")


def check_pwhl_skater_season_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ContractViolation("pwhl skater season rows: expected at least one row, got zero")
    _require(
        rows[0],
        ["player_id", "name", "position", "team_code", "games_played", "goals", "assists", "points", "shots"],
        context="pwhl skater season row",
    )


def check_pwhl_goalie_season_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ContractViolation("pwhl goalie season rows: expected at least one row, got zero")
    _require(
        rows[0],
        [
            "player_id",
            "name",
            "team_code",
            "games_played",
            "shots",
            "saves",
            "goals_against",
            "save_percentage",
        ],
        context="pwhl goalie season row",
    )


def run_live_pwhl_canary(source: PWHLSource, *, team_code: str) -> list[CanaryCheckResult]:
    """7 live (or fixture) calls: seasons, teamsbyseason, schedule, one
    finished game's gamesummary AND gameshifts (if any are finished --
    both skipped gracefully with an explicit result otherwise, never a
    crash), league skater season rows, league goalie season rows.
    """
    results: list[CanaryCheckResult] = []

    seasons = source.get_seasons()
    season_id: str | None = None

    def _check_seasons() -> None:
        nonlocal season_id
        if not seasons:
            raise ContractViolation("pwhl seasons: expected at least one row, got zero")
        row = pwhl_latest_regular_season(seasons)
        _require(row, ["season_id", "season_name"], context="pwhl season row")
        season_id = str(row["season_id"])

    _try(results, "pwhl_seasons", _check_seasons)
    if season_id is None:
        return results

    teams = source.get_teams_by_season(season_id)
    team_id: str | None = None

    def _check_teams() -> None:
        nonlocal team_id
        if not teams:
            raise ContractViolation("pwhl teamsbyseason: expected at least one row, got zero")
        _require(teams[0], ["id", "code", "name"], context="pwhl team row")
        team_id = resolve_team_id(teams, team_code)

    _try(results, "pwhl_teams_by_season", _check_teams)
    if team_id is None:
        return results

    schedule = source.get_schedule(team_id=team_id, season_id=season_id)

    def _check_schedule() -> None:
        if not schedule.rows:
            raise ContractViolation("pwhl schedule: expected at least one row, got zero")
        check_pwhl_schedule_row(schedule.rows[0])

    _try(results, "pwhl_schedule", _check_schedule)

    finished_ids = list_finished_game_ids(schedule.rows)
    if finished_ids:
        _try(
            results,
            "pwhl_game_summary",
            lambda: check_pwhl_game_summary(source.get_game_summary(finished_ids[0]).data),
        )
        _try(
            results,
            "pwhl_game_shifts",
            lambda: check_pwhl_game_shifts(source.get_game_shifts(finished_ids[0]).data),
        )
    else:
        results.append(
            CanaryCheckResult(
                "pwhl_game_summary", True, "skipped: no finished games on this team's schedule yet"
            )
        )
        results.append(
            CanaryCheckResult(
                "pwhl_game_shifts", True, "skipped: no finished games on this team's schedule yet"
            )
        )

    _try(
        results,
        "pwhl_skater_season_rows",
        lambda: check_pwhl_skater_season_rows(source.get_skater_season_rows(season_id).rows),
    )
    _try(
        results,
        "pwhl_goalie_season_rows",
        lambda: check_pwhl_goalie_season_rows(source.get_goalie_season_rows(season_id).rows),
    )

    return results
