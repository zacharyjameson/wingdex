"""NHL data source: live HTTP client, a fixture-backed stand-in for tests,
and pure parsing functions shared by both.

Endpoints and quirks here were verified live during Phase 0 probing (see
docs/DATA-SOURCES.md) against a real game (FLA @ DET, 2026-12-12, game id
2026020521) and real league-wide stats for the 2026-27 season. Notably:

- api-web.nhle.com 307-redirects some calls; `requests` follows redirects
  by default, which is what we rely on.
- api.nhle.com/stats/rest caps `limit` at 100 rows per call regardless of
  what's requested, so league-wide skater pulls need pagination.
- A boxscore's single-game TOI is an "MM:SS" string, not seconds.
- The per-player career-history pull (`get_skater_summary_rows_for_player`
  etc.) is NAME-filtered, not playerId-filtered -- `playerId=<id>` was
  confirmed broken (400 `GAME_OR_PLAYER_ID`) with no fix found; a
  `likeIgnoreCase "%name%"` substring match, reverse-engineered from a
  real nhl.com network capture, is the confirmed-working replacement.
  See `build_name_filtered_career_url`'s docstring and
  docs/DATA-SOURCES.md 1.9.3 for the full story, including why clause
  order matters (`_sort_cayenne_clauses`) and why a name match alone is
  never trusted without also checking the response's own `playerId`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from wingdex_pipeline.http import RateLimitedSession
from wingdex_pipeline.league_config import position_group_for
from wingdex_pipeline.metrics.deployment import is_likely_goalie_by_shift_pattern
from wingdex_pipeline.metrics.shots import zone_for
from wingdex_pipeline.models import (
    BioFields,
    GamePlayerStatsDocument,
    GoalieGameStat,
    ShiftInterval,
    ShotEvent,
    SkaterGameStat,
    parse_mmss_to_seconds,
)

API_WEB_BASE = "https://api-web.nhle.com/v1"
STATS_BASE = "https://api.nhle.com/stats/rest/en"
SHIFTCHART_BASE = f"{STATS_BASE}/shiftcharts"
HTML_REPORTS_BASE = "https://www.nhl.com/scores/htmlreports"
LEAGUE = "nhl"
REGULAR_SEASON_GAME_TYPE = 2
FINISHED_GAME_STATE = "OFF"
STATS_PAGE_SIZE = 100

# See docs/DATA-SOURCES.md 1.9 for the full incident writeup. As of
# 2026-12-17, api.nhle.com/stats/rest started rejecting every
# previously-working query. CONFIRMED LIVE (not guessed) root cause for
# the league-wide pull (skater/summary etc., no playerId filter) -- two
# independent things both had to change:
#
#   1. **Byte-level query encoding.** `requests`' `params=` dict encodes
#      a space as `+` (the application/x-www-form-urlencoded
#      convention). This backend now requires `%20` instead (the
#      encodeURIComponent/browser convention) -- the EXACT same
#      cayenneExp clauses, `+`-encoded, were rejected; `%20`-encoded,
#      accepted. We build the query string by hand with `quote(...,
#      safe="")` rather than passing `params=` to `requests`, to control
#      this exactly. `sort`'s JSON also had to be compact (no spaces
#      from the default `json.dumps` separators) -- untested in
#      isolation whether encoding alone would have been enough without
#      also compacting the JSON, since both were changed together in
#      the one call that first succeeded (see docs/DATA-SOURCES.md 1.9).
#   2. **`seasonId=<X>` (an equality) -> `seasonId<=<X> and
#      seasonId>=<X>`** (an explicit range that happens to pin one
#      season) -- confirmed needed; the equality form, even with correct
#      encoding, was never retried in isolation after finding this, so
#      we can't say for certain the encoding fix alone wouldn't have
#      been enough, but the range form is the one actually confirmed
#      working end to end.
#
# `sort` needs a real stat-column primary key too, not just `playerId`
# alone -- `playerId ASC` is kept as the FINAL tiebreaker (same
# pagination-stability reason as before: a unique trailing sort key
# guarantees a total order across pages even when many players tie on
# the leading stat column). The exact skater/summary sort below is
# captured from nhl.com's own stats pages and confirmed live;
# skater/realtime and goalie/summary use analogous, NOT independently
# captured, "most relevant counting stat(s), then playerId" choices --
# sort order doesn't affect which rows paginate() ultimately collects,
# only how they're grouped into pages, so this is a safe choice even if
# it's not nhl.com's own exact ordering for those two reports.
LEAGUE_SORT_KEYS: dict[str, list[dict[str, str]]] = {
    "skater/summary": [
        {"property": "points", "direction": "DESC"},
        {"property": "goals", "direction": "DESC"},
        {"property": "assists", "direction": "DESC"},
        {"property": "playerId", "direction": "ASC"},
    ],
    "skater/realtime": [
        {"property": "hits", "direction": "DESC"},
        {"property": "blockedShots", "direction": "DESC"},
        {"property": "playerId", "direction": "ASC"},
    ],
    "goalie/summary": [
        {"property": "wins", "direction": "DESC"},
        {"property": "playerId", "direction": "ASC"},
    ],
}


def _encode_query_parts(parts: list[tuple[str, str]]) -> str:
    """Build a query string by hand, percent-encoding every value with
    `quote(..., safe="")` -- `%20` for spaces, NOT `requests`' `params=`
    default of `+` (the application/x-www-form-urlencoded convention).
    See the LEAGUE_SORT_KEYS comment above: this exact difference is
    CONFIRMED to be why api.nhle.com/stats/rest started rejecting our
    requests on 2026-12-17 while otherwise-identical requests from
    nhl.com's own frontend kept working.
    """
    return "&".join(f"{k}={quote(v, safe='')}" for k, v in parts)


def _compact_json(value: Any) -> str:
    """No-space JSON -- matches what nhl.com's own frontend sends for
    `sort`, unlike `json.dumps`'s default (spaced) separators.
    """
    return json.dumps(value, separators=(",", ":"))


def paginate(
    fetch_page: Callable[[int], dict[str, Any]], page_size: int = STATS_PAGE_SIZE
) -> list[dict[str, Any]]:
    """Walk a `{"data": [...], "total": N}`-shaped paginated endpoint.

    `fetch_page(start)` must return that shape for the given offset. Stops
    when we've collected `total` rows, or immediately if a page comes back
    empty (defensive -- an unofficial API that starts returning empty
    pages before `total` is reached should not spin forever).
    """
    rows: list[dict[str, Any]] = []
    total: int | None = None
    start = 0
    while total is None or start < total:
        page = fetch_page(start)
        total = page["total"]
        data = page["data"]
        if not data:
            break
        rows.extend(data)
        start += len(data)
    return rows


@dataclass(frozen=True)
class FetchedBoxscore:
    """A boxscore response plus the provenance Phase 4's planned `data`
    branch needs to stand on its own: exactly which endpoint was called,
    and the raw bytes as received (before any parsing), so a content hash
    can prove the derived file matches what the API actually returned.
    """

    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedPlayByPlay:
    """Same provenance shape as `FetchedBoxscore`, for the
    gamecenter play-by-play endpoint (Phase 2, shot-location task) --
    see `docs/DATA-SOURCES.md` 1.4/1.10 for the observed shape.
    """

    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedShiftChart:
    """`api.nhle.com/stats/rest/en/shiftcharts?cayenneExp=gameId=<id>`
    -- real, public, no key/auth, but published on a ~3-4 week lag (see
    docs/DATA-SOURCES.md 1.10.2). `rows` is the raw, unfiltered list
    (includes `typeCode` 505 goal markers alongside the real 517 shift
    rows -- see `parse_shift_chart_rows`). An empty list means this
    game's shifts have not been published yet, not that the game had
    zero shifts -- the caller falls back to the HTML report.
    """

    rows: list[dict[str, Any]]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedHtmlShiftReport:
    """One side (home OR visitor) of the real, public, no-auth legacy
    `nhl.com/scores/htmlreports` Time-On-Ice report -- the confirmed
    fallback for a game the shiftcharts API hasn't published yet (see
    docs/DATA-SOURCES.md 1.10.2's follow-up probe). Two calls per game
    (TH + TV) are needed to cover both teams.
    """

    html: str
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedStatsRows:
    """A single stats/rest call's rows (already unwrapped from the
    `{"data": [...], "total": N}` envelope) plus the same provenance
    FetchedBoxscore carries. Used by the three playerId-filtered
    career-history pulls below -- see metrics/career.py. Unlike the
    league-wide season pulls (get_skater_summary_rows etc.), these are
    never paginated: a single real player's entire NHL regular-season
    career, across every team they've ever played for, comes back in one
    page (confirmed live: a 16-season veteran's full history is a few
    dozen rows at most, nowhere near the API's 100-row-per-call cap).
    `rows_truncated` is a defensive flag (see NHLLiveSource.
    _fetch_player_stats_rows) for the one way that assumption could ever
    be wrong.
    """

    rows: list[dict[str, Any]]
    raw_bytes: bytes
    source_endpoint: str
    rows_truncated: bool


@dataclass(frozen=True)
class FetchedRoster:
    """`/v1/roster/{team}/current` -- bio task (2026-12-23). Real shape,
    confirmed live 2026-12-23 against DET's current roster:
    `{forwards: [...], defensemen: [...], goalies: [...]}`, each entry
    carrying `id`, `positionCode`, `sweaterNumber`, `shootsCatches`
    ("L"/"R"), `heightInInches` (int), `weightInPounds` (int), plus
    birth info and a headshot URL we never use (no-logo/no-headshot
    rule). See docs/DATA-SOURCES.md 1.7/1.11.
    """

    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedStandings:
    """`/v1/standings/now` -- team-data task (2026-12-30). Confirmed live:
    one call returns every NHL team's current record (GP/W/L/OTL/PTS,
    regulation wins, GF/GA, home/road/last-10 splits, streak, and
    division/conference/wildcard rank sequences) -- see
    docs/DATA-SOURCES.md's team-data entry.
    """

    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedTeamStats:
    """`api.nhle.com/stats/rest/en/team/summary` -- team-data task
    (2026-12-30). Same confirmed-working cayenneExp range-filter shape
    as the league-wide skater pulls (`build_league_stats_page_url`),
    adapted for the team report: GF/GP, GA/GP, PP%, PK%, shots-for/
    against per game, faceoff% for every team, one call (32 rows, well
    under the 100-row cap). See docs/DATA-SOURCES.md's team-data entry.
    """

    rows: list[dict[str, Any]]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedPlayerLanding:
    """`/v1/player/{id}/landing` -- bio task (2026-12-23), used ONLY as a
    per-player fallback for a tracked player no longer on the CURRENT
    roster (traded/waived/retired since). Confirmed live 2026-12-23:
    carries the same `heightInInches`/`weightInPounds`/`shootsCatches`
    fields as the roster entry, plus a much larger set of other fields
    (seasonTotals, careerTotals, badges, ...) this pipeline doesn't use
    for anything else -- see docs/DATA-SOURCES.md 1.11.
    """

    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


def build_league_stats_page_url(report: str, season: str, start: int, limit: int = STATS_PAGE_SIZE) -> str:
    """Pure URL builder for one page of a league-wide (not
    playerId-filtered) stats/rest call -- factored out of
    NHLLiveSource._fetch_stats_page so a test can assert it reproduces
    the EXACT confirmed-working request byte-for-byte without making a
    network call. See docs/DATA-SOURCES.md 1.9 and the LEAGUE_SORT_KEYS
    comment above for what's confirmed vs. not about this shape.
    """
    sort_json = _compact_json(LEAGUE_SORT_KEYS[report])
    cayenne_exp = f"gameTypeId={REGULAR_SEASON_GAME_TYPE} and seasonId<={season} and seasonId>={season}"
    query = _encode_query_parts(
        [
            ("isAggregate", "false"),
            ("isGame", "false"),
            ("sort", sort_json),
            ("start", str(start)),
            ("limit", str(limit)),
            ("cayenneExp", cayenne_exp),
        ]
    )
    return f"{STATS_BASE}/{report}?{query}"


def _sort_cayenne_clauses(clauses: list[tuple[str, str]]) -> str:
    """Join cayenneExp clauses in alphabetical order BY FIELD NAME --
    confirmed live 2026-12-18 (see docs/DATA-SOURCES.md 1.9.3) to be a
    real backend requirement for the name-filtered career shape, not
    just clause *position*: `api.nhle.com/stats/rest` rejects an
    otherwise-correct cayenneExp with `400 (CANONICAL_ORDER)` if its
    clauses aren't sorted this way. Each item is `(field_name, full
    clause text)`; `field_name` is used only for sorting (e.g.
    `"seasonId"` for both the `<=` and `>=` bounds) -- Python's sort is
    stable, so two clauses sharing a field name keep the relative order
    they were given in (this is how `seasonId<=` ends up before
    `seasonId>=`, matching every confirmed-working capture). This is a
    GENERAL rule, not two hardcoded per-report strings: skaters sort as
    `gameTypeId < seasonId < skaterFullName`; goalies sort as
    `gameTypeId < goalieFullName < seasonId` -- different orders, same
    one rule, because the field name itself differs.
    """
    return " and ".join(text for _, text in sorted(clauses, key=lambda c: c[0]))


def build_name_filtered_career_url(
    report: str, *, name_field: str, name: str, season_lo: str, season_hi: str
) -> str:
    """Pure URL builder for the per-player career-history pull.

    CONFIRMED live 2026-12-18 (see docs/DATA-SOURCES.md 1.9.3): the old
    `playerId=<id>` filter is broken for reasons never resolved
    (`400 (GAME_OR_PLAYER_ID)` no matter what else is tried). The
    working replacement, reverse-engineered from a real nhl.com
    stats-page network capture, filters by NAME instead:
    `isAggregate=true` (one row summing every matching season/team into
    a single total, confirmed live -- not one row per season) plus
    `<name_field> likeIgnoreCase "%<name>%"` (a case-insensitive,
    wildcard-wrapped substring match -- NOT `=` exact equality, which
    is rejected with `400 (VALUE)`). Clauses must be in alphabetical
    field-name order (`_sort_cayenne_clauses`) or the whole request is
    rejected with `400 (CANONICAL_ORDER)`.

    `name` is NOT guaranteed unique (`likeIgnoreCase "%...%"` is a
    substring match, and NHL player names collide) -- the caller MUST
    match the response's own `playerId` field against the player it
    meant to fetch before trusting any row. See metrics/career.py's
    `_matching_rows`/`NameFilterMismatchError` and the README's
    "name-filter risk" note.

    `limit=50`, not `STATS_PAGE_SIZE` (100): 50 is the exact value
    confirmed live in every round-3 probe (see docs/DATA-SOURCES.md
    1.9.3); `isAggregate=true` collapses to at most one row per
    matching player regardless, so this is very low-risk either way
    (same reasoning as 1.9.2's own unverified-at-100 caveat), but there
    is no reason to deviate from the exact confirmed value here.
    """
    sort_json = _compact_json(LEAGUE_SORT_KEYS[report])
    cayenne_exp = _sort_cayenne_clauses(
        [
            ("gameTypeId", f"gameTypeId={REGULAR_SEASON_GAME_TYPE}"),
            ("seasonId", f"seasonId<={season_hi}"),
            ("seasonId", f"seasonId>={season_lo}"),
            (name_field, f'{name_field} likeIgnoreCase "%{name}%"'),
        ]
    )
    query = _encode_query_parts(
        [
            ("isAggregate", "true"),
            ("isGame", "false"),
            ("sort", sort_json),
            ("start", "0"),
            ("limit", "50"),
            ("cayenneExp", cayenne_exp),
        ]
    )
    return f"{STATS_BASE}/{report}?{query}"


def build_team_stats_url(season: str, *, start: int = 0, limit: int = 50) -> str:
    """Pure URL builder for the league-wide team/summary pull -- team-
    data task (2026-12-30). Confirmed live 2026-12-30 using the EXACT
    same confirmed-working shape as `build_league_stats_page_url`
    (season as a range, not an equality; `gameTypeId` first,
    alphabetical-by-field cayenneExp order; `%20`-safe hand-built query
    string): all 32 teams fit in one call at limit=50, well under the
    100-row-per-call cap. See docs/DATA-SOURCES.md's team-data entry.
    """
    sort_json = _compact_json(
        [{"property": "points", "direction": "DESC"}, {"property": "teamId", "direction": "ASC"}]
    )
    cayenne_exp = f"gameTypeId={REGULAR_SEASON_GAME_TYPE} and seasonId<={season} and seasonId>={season}"
    query = _encode_query_parts(
        [
            ("isAggregate", "false"),
            ("isGame", "false"),
            ("start", str(start)),
            ("limit", str(limit)),
            ("sort", sort_json),
            ("cayenneExp", cayenne_exp),
        ]
    )
    return f"{STATS_BASE}/team/summary?{query}"


class NHLSource(Protocol):
    def get_team_schedule_season(self, team: str) -> dict[str, Any]: ...
    def get_standings_now(self) -> FetchedStandings: ...
    def get_team_stats_league_wide(self, season: str) -> FetchedTeamStats: ...
    def get_boxscore(self, game_id: int) -> FetchedBoxscore: ...
    def get_play_by_play(self, game_id: int) -> FetchedPlayByPlay: ...
    def get_shift_chart(self, game_id: int) -> FetchedShiftChart: ...
    def get_html_shift_report(self, game_id: int, *, season: str, side: str) -> FetchedHtmlShiftReport: ...
    def get_skater_summary_rows(self, season: str) -> list[dict[str, Any]]: ...
    def get_skater_realtime_rows(self, season: str) -> list[dict[str, Any]]: ...
    def get_goalie_summary_rows(self, season: str) -> list[dict[str, Any]]: ...
    def get_skater_summary_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows: ...
    def get_skater_realtime_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows: ...
    def get_goalie_summary_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows: ...
    def get_skater_summary_sample(self, season: str) -> FetchedStatsRows: ...
    def get_skater_realtime_sample(self, season: str) -> FetchedStatsRows: ...
    def get_goalie_summary_sample(self, season: str) -> FetchedStatsRows: ...
    def get_roster(self, team: str) -> FetchedRoster: ...
    def get_player_landing(self, player_id: int) -> FetchedPlayerLanding: ...


class NHLLiveSource:
    """Hits the real, unofficial NHL endpoints."""

    def __init__(self, http: RateLimitedSession):
        self._http = http

    def get_team_schedule_season(self, team: str) -> dict[str, Any]:
        return self._http.get_json(f"{API_WEB_BASE}/club-schedule-season/{team}/now")

    def get_standings_now(self) -> FetchedStandings:
        url = f"{API_WEB_BASE}/standings/now"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedStandings(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_team_stats_league_wide(self, season: str) -> FetchedTeamStats:
        url = build_team_stats_url(season)
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedTeamStats(rows=data["data"], raw_bytes=raw_bytes, source_endpoint=url)

    def get_boxscore(self, game_id: int) -> FetchedBoxscore:
        url = f"{API_WEB_BASE}/gamecenter/{game_id}/boxscore"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedBoxscore(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_play_by_play(self, game_id: int) -> FetchedPlayByPlay:
        url = f"{API_WEB_BASE}/gamecenter/{game_id}/play-by-play"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedPlayByPlay(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_shift_chart(self, game_id: int) -> FetchedShiftChart:
        url = f"{SHIFTCHART_BASE}?cayenneExp=gameId={game_id}"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedShiftChart(rows=data["data"], raw_bytes=raw_bytes, source_endpoint=url)

    def get_html_shift_report(self, game_id: int, *, season: str, side: str) -> FetchedHtmlShiftReport:
        prefix = "TH" if side == "home" else "TV"
        url = f"{HTML_REPORTS_BASE}/{season}/{prefix}{game_id}.HTM"
        html, raw_bytes = self._http.get_text_with_raw(url)
        return FetchedHtmlShiftReport(html=html, raw_bytes=raw_bytes, source_endpoint=url)

    def get_skater_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return paginate(lambda start: self._fetch_stats_page("skater/summary", season, start))

    def get_skater_realtime_rows(self, season: str) -> list[dict[str, Any]]:
        return paginate(lambda start: self._fetch_stats_page("skater/realtime", season, start))

    def get_goalie_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return paginate(lambda start: self._fetch_stats_page("goalie/summary", season, start))

    def _fetch_stats_page(self, report: str, season: str, start: int) -> dict[str, Any]:
        url = build_league_stats_page_url(report, season, start)
        return self._http.get_json(url)

    def get_skater_summary_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        return self._fetch_name_filtered_stats_rows(
            "skater/summary", name_field="skaterFullName", name=name, season_lo=season_lo, season_hi=season_hi
        )

    def get_skater_realtime_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        return self._fetch_name_filtered_stats_rows(
            "skater/realtime",
            name_field="skaterFullName",
            name=name,
            season_lo=season_lo,
            season_hi=season_hi,
        )

    def get_goalie_summary_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        return self._fetch_name_filtered_stats_rows(
            "goalie/summary", name_field="goalieFullName", name=name, season_lo=season_lo, season_hi=season_hi
        )

    def _fetch_name_filtered_stats_rows(
        self, report: str, *, name_field: str, name: str, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        # This is deliberately NOT the same `paginate()` helper the
        # league-wide season pulls use: `isAggregate=true` with a season
        # RANGE confirmed live (see docs/DATA-SOURCES.md 1.9.3) to
        # collapse a whole matching career -- every season, every team
        # -- into a SINGLE row, not one row per season, so there is
        # nothing to paginate. The `player_id` the caller passed in is
        # NOT used to build this URL at all (the query is name-filtered,
        # not playerId-filtered) -- matching the response back to the
        # right player is the caller's job (metrics/career.py's
        # `_matching_rows`), because `likeIgnoreCase "%name%"` is a
        # substring match and names are not unique.
        url = build_name_filtered_career_url(
            report, name_field=name_field, name=name, season_lo=season_lo, season_hi=season_hi
        )
        data, raw_bytes = self._http.get_json_with_raw(url)
        rows = data["data"]
        total = data["total"]
        return FetchedStatsRows(
            rows=rows,
            raw_bytes=raw_bytes,
            source_endpoint=url,
            # Defensive only -- never observed live, but if a career ever
            # did exceed 100 rows we must say so loudly rather than
            # silently basing a "career baseline" on a truncated career.
            rows_truncated=total > len(rows),
        )

    def get_skater_summary_sample(self, season: str) -> FetchedStatsRows:
        return self._fetch_stats_sample("skater/summary", season)

    def get_skater_realtime_sample(self, season: str) -> FetchedStatsRows:
        return self._fetch_stats_sample("skater/realtime", season)

    def get_goalie_summary_sample(self, season: str) -> FetchedStatsRows:
        return self._fetch_stats_sample("goalie/summary", season)

    def _fetch_stats_sample(self, report: str, season: str) -> FetchedStatsRows:
        """One small page (no pagination) of the LEAGUE-WIDE query shape
        -- distinct from _fetch_player_stats_rows' playerId-filtered
        shape -- used only by contract_canary.py's on-demand live check,
        to confirm the league-wide shape cheaply (1 call) without
        pulling the whole league the way get_skater_summary_rows etc.
        (used by peers.py for a real nightly run) would.
        """
        url = build_league_stats_page_url(report, season, start=0, limit=5)
        data, raw_bytes = self._http.get_json_with_raw(url)
        rows = data["data"]
        total = data["total"]
        return FetchedStatsRows(
            rows=rows, raw_bytes=raw_bytes, source_endpoint=url, rows_truncated=total > len(rows)
        )

    def get_roster(self, team: str) -> FetchedRoster:
        url = f"{API_WEB_BASE}/roster/{team}/current"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedRoster(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
        url = f"{API_WEB_BASE}/player/{player_id}/landing"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedPlayerLanding(data=data, raw_bytes=raw_bytes, source_endpoint=url)


class NHLFixtureSource:
    """Reads committed fixture files instead of the network. Used by tests
    and by `--source fixtures` CLI runs. Fixtures are small, curated
    subsets of real responses captured during Phase 0 -- see
    pipeline/tests/fixtures/nhl/README.md.
    """

    def __init__(self, fixture_dir: Path):
        self._dir = fixture_dir

    def get_team_schedule_season(self, team: str) -> dict[str, Any]:
        return self._load(f"schedule_{team.lower()}.json")

    def get_standings_now(self) -> FetchedStandings:
        path = self._dir / "standings_now.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        return FetchedStandings(
            data=data, raw_bytes=raw_bytes, source_endpoint=f"{API_WEB_BASE}/standings/now"
        )

    def get_team_stats_league_wide(self, season: str) -> FetchedTeamStats:
        path = self._dir / "team_summary.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        return FetchedTeamStats(
            rows=data["data"], raw_bytes=raw_bytes, source_endpoint=f"{STATS_BASE}/team/summary"
        )

    def get_boxscore(self, game_id: int) -> FetchedBoxscore:
        path = self._dir / f"boxscore_{game_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        # source_endpoint documents where this fixture was actually
        # captured from (see tests/fixtures/nhl/README.md) -- it always
        # describes where the data came from, not how the test harness
        # happens to retrieve it right now.
        source_endpoint = f"{API_WEB_BASE}/gamecenter/{game_id}/boxscore"
        return FetchedBoxscore(data=data, raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def get_play_by_play(self, game_id: int) -> FetchedPlayByPlay:
        path = self._dir / f"pbp_{game_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        source_endpoint = f"{API_WEB_BASE}/gamecenter/{game_id}/play-by-play"
        return FetchedPlayByPlay(data=data, raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def get_shift_chart(self, game_id: int) -> FetchedShiftChart:
        path = self._dir / f"shiftchart_{game_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        source_endpoint = f"{SHIFTCHART_BASE}?cayenneExp=gameId={game_id}"
        return FetchedShiftChart(rows=data["data"], raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def get_html_shift_report(self, game_id: int, *, season: str, side: str) -> FetchedHtmlShiftReport:
        prefix = "TH" if side == "home" else "TV"
        path = self._dir / f"shiftreport_{prefix}_{game_id}.html"
        raw_bytes = path.read_bytes()
        html = raw_bytes.decode("utf-8")
        source_endpoint = f"{HTML_REPORTS_BASE}/{season}/{prefix}{game_id}.HTM"
        return FetchedHtmlShiftReport(html=html, raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def get_skater_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return self._load("skater_summary.json")["data"]

    def get_skater_realtime_rows(self, season: str) -> list[dict[str, Any]]:
        return self._load("skater_realtime.json")["data"]

    def get_goalie_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return self._load("goalie_summary.json")["data"]

    def get_skater_summary_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        # name/season_lo/season_hi are accepted for interface parity with
        # NHLLiveSource but ignored here -- fixtures are still looked up
        # by player_id filename, same as before this shape change.
        return self._load_stats_rows("skater/summary", f"career_skater_summary_{player_id}.json")

    def get_skater_realtime_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        return self._load_stats_rows("skater/realtime", f"career_skater_realtime_{player_id}.json")

    def get_goalie_summary_rows_for_player(
        self, player_id: int, name: str, *, season_lo: str, season_hi: str
    ) -> FetchedStatsRows:
        return self._load_stats_rows("goalie/summary", f"career_goalie_summary_{player_id}.json")

    def get_skater_summary_sample(self, season: str) -> FetchedStatsRows:
        return self._load_stats_rows("skater/summary", "skater_summary.json")

    def get_skater_realtime_sample(self, season: str) -> FetchedStatsRows:
        return self._load_stats_rows("skater/realtime", "skater_realtime.json")

    def get_goalie_summary_sample(self, season: str) -> FetchedStatsRows:
        return self._load_stats_rows("goalie/summary", "goalie_summary.json")

    def _load_stats_rows(self, report: str, filename: str) -> FetchedStatsRows:
        path = self._dir / filename
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        source_endpoint = f"{STATS_BASE}/{report}"
        return FetchedStatsRows(
            rows=data["data"],
            raw_bytes=raw_bytes,
            source_endpoint=source_endpoint,
            rows_truncated=data["total"] > len(data["data"]),
        )

    def get_roster(self, team: str) -> FetchedRoster:
        path = self._dir / f"roster_{team.lower()}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        source_endpoint = f"{API_WEB_BASE}/roster/{team}/current"
        return FetchedRoster(data=data, raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
        path = self._dir / f"landing_{player_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        source_endpoint = f"{API_WEB_BASE}/player/{player_id}/landing"
        return FetchedPlayerLanding(data=data, raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def _load(self, filename: str) -> Any:
        with (self._dir / filename).open("r", encoding="utf-8") as f:
            return json.load(f)


def list_finished_games(schedule: dict[str, Any], team: str) -> list[dict[str, Any]]:
    """Regular-season, finished games for `team` from a club-schedule-season
    response, in chronological order (the endpoint already returns them
    that way, but we don't rely on that silently).
    """
    games = [
        g
        for g in schedule.get("games", [])
        if g.get("gameState") == FINISHED_GAME_STATE and g.get("gameType") == REGULAR_SEASON_GAME_TYPE
    ]
    return sorted(games, key=lambda g: g["gameDate"])


FUTURE_GAME_STATE = "FUT"


def list_upcoming_games(schedule: dict[str, Any], team: str, *, limit: int = 5) -> list[dict[str, Any]]:
    """Regular-season, not-yet-played games for `team`, in chronological
    order, capped at `limit` -- team-data task (2026-12-30). Reads the
    SAME already-fetched schedule response `list_finished_games` reads
    (confirmed live: a single club-schedule-season/{team}/now call
    returns the entire season, finished AND unplayed -- docs/DATA-
    SOURCES.md 1.1), so this costs zero additional live calls when
    called from the same run that already fetched the schedule for
    `ingest_team_games`.
    """
    games = [
        g
        for g in schedule.get("games", [])
        if g.get("gameState") == FUTURE_GAME_STATE and g.get("gameType") == REGULAR_SEASON_GAME_TYPE
    ]
    games.sort(key=lambda g: g["gameDate"])
    return games[:limit]


def _game_result_for_team(game: dict[str, Any], team: str) -> dict[str, Any]:
    home = game["homeTeam"]
    away = game["awayTeam"]
    if home["abbrev"] == team:
        home_away, team_score, opp_score, opponent = "home", home["score"], away["score"], away["abbrev"]
    else:
        home_away, team_score, opp_score, opponent = "away", away["score"], home["score"], home["abbrev"]
    last_period_type = game.get("gameOutcome", {}).get("lastPeriodType") or game.get(
        "periodDescriptor", {}
    ).get("periodType", "REG")
    if team_score > opp_score:
        result = "W"
    elif last_period_type in ("OT", "SO"):
        result = "OTL"
    else:
        result = "L"
    return {
        "game_id": game["id"],
        "date": game["gameDate"],
        "opponent": opponent,
        "home_away": home_away,
        "team_score": team_score,
        "opponent_score": opp_score,
        "result": result,
    }


def build_recent_results(schedule: dict[str, Any], team: str, *, limit: int = 10) -> list[dict[str, Any]]:
    """Team-data task (2026-12-30): this team's own last `limit` finished
    regular-season results (opponent, home/away, score, W/L/OTL) --
    built entirely from the already-fetched schedule response, zero new
    live calls. OTL is read off the real finished-game outcome
    (`gameOutcome.lastPeriodType`, falling back to `periodDescriptor` for
    an older/fixture shape that lacks it), never guessed from the score
    alone -- a game that ends in regulation is always a plain W/L.
    """
    finished = list_finished_games(schedule, team)
    return [_game_result_for_team(g, team) for g in finished[-limit:]]


def build_upcoming_games(schedule: dict[str, Any], team: str, *, limit: int = 5) -> list[dict[str, Any]]:
    upcoming = list_upcoming_games(schedule, team, limit=limit)
    out = []
    for g in upcoming:
        home = g["homeTeam"]
        away = g["awayTeam"]
        if home["abbrev"] == team:
            home_away, opponent = "home", away["abbrev"]
        else:
            home_away, opponent = "away", home["abbrev"]
        out.append({"game_id": g["id"], "date": g["gameDate"], "opponent": opponent, "home_away": home_away})
    return out


_STREAK_CODE_MAP = {"W": "W", "L": "L", "OT": "OT", "O": "OT", "SO": "OT"}


def _standings_row_from_entry(entry: dict[str, Any], *, team: str, league_total: int) -> dict[str, Any]:
    """One team's row of `/v1/standings/now` -- team-data task
    (2026-12-30). `rank.*` "of" counts are computed from however many
    rows of the SAME scope (division/conference) are present in the
    dataset this function is called against -- correct for a real,
    full 32-team live pull; a deliberately trimmed test fixture that
    mixes partial divisions will report a smaller, but still internally
    consistent, "of" count for that same reason.
    """
    abbrev = entry["teamAbbrev"]["default"]
    streak_code = _STREAK_CODE_MAP.get(entry.get("streakCode"))
    rank: dict[str, Any] = {"league": {"value": entry["leagueSequence"], "of": league_total, "name": None}}
    return {
        "team": abbrev,
        "name": entry["teamName"]["default"],
        "is_tracked_team": abbrev == team,
        "conference": entry.get("conferenceName"),
        "division": entry.get("divisionName"),
        "games_played": entry["gamesPlayed"],
        "wins": entry["wins"],
        "losses": entry["losses"],
        "ot_losses": entry.get("otLosses"),
        "shootout_losses": entry.get("shootoutLosses"),
        "points": entry["points"],
        "points_pct": entry["pointPctg"],
        "regulation_wins": entry.get("regulationWins"),
        "goals_for": entry["goalFor"],
        "goals_against": entry["goalAgainst"],
        "goal_differential": entry["goalDifferential"],
        "last_10": {
            "wins": entry.get("l10Wins", 0),
            "losses": entry.get("l10Losses", 0),
            "ot_losses": entry.get("l10OtLosses", 0),
        },
        "streak": {"code": streak_code, "count": entry.get("streakCount", 0) if streak_code else 0},
        "home": {
            "wins": entry.get("homeWins", 0),
            "losses": entry.get("homeLosses", 0),
            "ot_losses": entry.get("homeOtLosses", 0),
        },
        "away": {
            "wins": entry.get("roadWins", 0),
            "losses": entry.get("roadLosses", 0),
            "ot_losses": entry.get("roadOtLosses", 0),
        },
        "rank": rank,
    }


def parse_nhl_standings(fetched: FetchedStandings, *, team: str) -> dict[str, Any]:
    """Build this team's own standings row, its division table, and the
    `as_of` date -- team-data task (2026-12-30). See docs/DATA-SOURCES.md's
    team-data entry for the confirmed real shape of `/v1/standings/now`.
    """
    rows = fetched.data["standings"]
    league_total = len(rows)
    parsed = [_standings_row_from_entry(r, team=team, league_total=league_total) for r in rows]
    by_abbrev = {r["team"]: r for r in parsed}
    if team not in by_abbrev:
        raise KeyError(f"Team {team!r} not found in standings response")

    # Division/conference/wildcard rank "of" counts, and the division
    # table itself, scoped to the SAME dataset passed in (see
    # _standings_row_from_entry's own docstring on why this is correct
    # for both a real full pull and a deliberately trimmed fixture).
    team_entry = next(r for r in rows if r["teamAbbrev"]["default"] == team)
    division_name = team_entry.get("divisionName")
    conference_name = team_entry.get("conferenceName")
    division_rows = [r for r in rows if r.get("divisionName") == division_name]
    conference_rows = [r for r in rows if r.get("conferenceName") == conference_name]
    wildcard_rows = [r for r in conference_rows if r.get("wildcardSequence")]

    team_row = by_abbrev[team]
    if division_name is not None:
        team_row["rank"]["division"] = {
            "value": team_entry["divisionSequence"],
            "of": len(division_rows),
            "name": division_name,
        }
    if conference_name is not None:
        team_row["rank"]["conference"] = {
            "value": team_entry["conferenceSequence"],
            "of": len(conference_rows),
            "name": conference_name,
        }
    if team_entry.get("wildcardSequence"):
        team_row["rank"]["wildcard"] = {
            "value": team_entry["wildcardSequence"],
            "of": len(wildcard_rows),
            "name": None,
        }

    division_table_rows = sorted(division_rows, key=lambda r: r["divisionSequence"])
    standings_table_rows = [by_abbrev[r["teamAbbrev"]["default"]] for r in division_table_rows]

    as_of = fetched.data.get("standingsDateTimeUtc", "")[:10] or team_entry.get("date", "")

    return {
        "as_of": as_of,
        "team_record": team_row,
        "standings_table": {"scope": "division", "rows": standings_table_rows},
    }


_TEAM_VITALS_FIELD_MAP = {
    "goals_for_per_game": "goalsForPerGame",
    "goals_against_per_game": "goalsAgainstPerGame",
    "power_play_pct": "powerPlayPct",
    "penalty_kill_pct": "penaltyKillPct",
    "shots_for_per_game": "shotsForPerGame",
    "shots_against_per_game": "shotsAgainstPerGame",
    "faceoff_pct": "faceoffWinPct",
}


def parse_nhl_team_stats(fetched: FetchedTeamStats) -> dict[str, dict[str, float]]:
    """Every team's raw computed vitals (team-data task, 2026-12-30),
    keyed by team abbrev -- see docs/DATA-SOURCES.md's team-data entry
    for the confirmed `team/summary` fields this reads. `shooting_pct`/
    `save_pct` are computed here (the endpoint has no such field
    directly): team shooting % = goalsFor / total shots for; team save
    % = 1 - goalsAgainst / total shots against. Ranking against the rest
    of the league is the caller's job (metrics/team_record.py) -- this
    function only extracts/derives one team's own numbers.
    """
    out: dict[str, dict[str, float]] = {}
    for row in fetched.rows:
        abbrev = _TEAM_FULL_NAME_TO_ABBREV.get(row["teamFullName"])
        if abbrev is None:
            continue
        values = {key: row[field] for key, field in _TEAM_VITALS_FIELD_MAP.items()}
        games_played = row["gamesPlayed"]
        shots_for_total = row["shotsForPerGame"] * games_played
        shots_against_total = row["shotsAgainstPerGame"] * games_played
        values["shooting_pct"] = (row["goalsFor"] / shots_for_total) if shots_for_total > 0 else 0.0
        values["save_pct"] = (
            (1 - row["goalsAgainst"] / shots_against_total) if shots_against_total > 0 else 0.0
        )
        out[abbrev] = values
    return out


# `team/summary` identifies a team by its full name, not its abbreviation
# (confirmed live 2026-12-30) -- this pipeline tracks teams by abbrev
# everywhere else, so this maps back. Deliberately a small, explicit,
# reviewable table (not derived from another feed) -- see
# docs/DATA-SOURCES.md's team-data entry.
_TEAM_FULL_NAME_TO_ABBREV = {
    "Anaheim Ducks": "ANA",
    "Boston Bruins": "BOS",
    "Buffalo Sabres": "BUF",
    "Calgary Flames": "CGY",
    "Carolina Hurricanes": "CAR",
    "Chicago Blackhawks": "CHI",
    "Colorado Avalanche": "COL",
    "Columbus Blue Jackets": "CBJ",
    "Dallas Stars": "DAL",
    "Detroit Red Wings": "DET",
    "Edmonton Oilers": "EDM",
    "Florida Panthers": "FLA",
    "Los Angeles Kings": "LAK",
    "Minnesota Wild": "MIN",
    "Montreal Canadiens": "MTL",
    "Montréal Canadiens": "MTL",
    "Nashville Predators": "NSH",
    "New Jersey Devils": "NJD",
    "New York Islanders": "NYI",
    "New York Rangers": "NYR",
    "Ottawa Senators": "OTT",
    "Philadelphia Flyers": "PHI",
    "Pittsburgh Penguins": "PIT",
    "San Jose Sharks": "SJS",
    "Seattle Kraken": "SEA",
    "St Louis Blues": "STL",
    "St. Louis Blues": "STL",
    "Tampa Bay Lightning": "TBL",
    "Toronto Maple Leafs": "TOR",
    "Utah Mammoth": "UTA",
    "Utah Hockey Club": "UTA",
    "Vancouver Canucks": "VAN",
    "Vegas Golden Knights": "VGK",
    "Washington Capitals": "WSH",
    "Winnipeg Jets": "WPG",
}


def _bio_fields_from_entry(entry: dict[str, Any]) -> BioFields:
    return BioFields(
        height_in=entry.get("heightInInches"),
        weight_lb=entry.get("weightInPounds"),
        shoots_catches=entry.get("shootsCatches"),
    )


def parse_roster_bio(fetched: FetchedRoster) -> dict[int, BioFields]:
    """Every player_id -> BioFields found in a roster response, across
    all three position groups (forwards/defensemen/goalies)."""
    result: dict[int, BioFields] = {}
    for group in ("forwards", "defensemen", "goalies"):
        for entry in fetched.data.get(group, []):
            result[entry["id"]] = _bio_fields_from_entry(entry)
    return result


def parse_landing_bio(fetched: FetchedPlayerLanding) -> BioFields:
    return _bio_fields_from_entry(fetched.data)


def parse_boxscore(
    fetched: FetchedBoxscore, *, season: str, team: str, fetched_at: str
) -> GamePlayerStatsDocument:
    """Parse a fetched boxscore into a per-game document.

    `team` is the one team this document is scoped to (ingestion always
    fetches one team's own schedule, one team's own boxscores -- see
    ingest.py). This is also how mid-season trades are handled correctly
    with no extra logic: a traded player's pre-trade games with his old
    team were never fetched into this team's `games/` directory in the
    first place, so a rolling trend built from "every file in
    data/nhl/<team>/games/ that mentions this player" is automatically
    scoped to "games with this team" -- there's deliberately no separate
    per-skater team field, because the document-level `team` already is
    the per-game team. See test_nhl_parsing.py's trade-scoping test,
    which exercises this against the real Kirby Dach case (confirmed
    mid-season MTL -> DET trade in the league peer data).
    """
    raw = fetched.data
    away_abbrev = raw["awayTeam"]["abbrev"]
    home_abbrev = raw["homeTeam"]["abbrev"]

    if team == home_abbrev:
        home_away, opponent, side_key = "home", away_abbrev, "homeTeam"
    elif team == away_abbrev:
        home_away, opponent, side_key = "away", home_abbrev, "awayTeam"
    else:
        raise ValueError(
            f"Team {team!r} did not play in game {raw.get('id')} ({away_abbrev} @ {home_abbrev})"
        )

    player_stats = raw["playerByGameStats"][side_key]

    # Both filters below (skaters and goalies) use exactly ONE criterion
    # to decide "did this player actually appear in this game": is
    # `toi_seconds` truthy, i.e. strictly greater than zero (a literal
    # `"00:00"` and an entirely omitted `toi` both parse to a falsy
    # value -- see `parse_mmss_to_seconds` -- so both are excluded the
    # same way). That is the ONLY criterion. It is deliberately NEVER
    # "every counting stat (goals/assists/points/shots/hits/saves/etc.)
    # is zero" -- a real player can log a genuine shift with zero events
    # (a quiet 12 minutes on the fourth line, a goalie who sees one shot
    # in relief and makes the save) and that is a real, valid game that
    # must be kept, not mistaken for a phantom non-participant. See
    # TestNonParticipatingSkaterExcluded's
    # test_a_real_player_with_all_zero_counting_stats_is_kept in
    # test_nhl_parsing.py for the regression test that pins this down.
    skaters = [
        parsed
        for group in ("forwards", "defense")
        for row in player_stats.get(group, [])
        if (parsed := _parse_skater_row(row)).toi_seconds
    ]
    # For skaters, this is defensive, NOT a confirmed live quirk like the
    # goalie one below: checked every fixture boxscore and all 594 real
    # DET skater-game rows ingested so far (2026-27 season, as of the
    # owner's Phase 2b review) and found zero skaters with a falsy
    # `toi` -- every skater who appears in forwards[]/defense[] has
    # actually played. That makes sense (18 dressed skaters normally all
    # take real shifts, unlike a backup goalie who can dress and never
    # touch the ice), but it's not provably impossible (e.g. an in-game
    # injury before a first shift), so this filter mirrors the goalie
    # one as a precaution -- if it ever starts dropping real rows, that
    # itself would be worth noticing and investigating, not silently
    # papering over.
    #
    # Every DRESSED goalie shows up in `playerByGameStats...goalies[]`,
    # including a backup who never left the bench -- confirmed against
    # real live data (not the trimmed fixtures) during the owner's Phase
    # 2 review: a true non-participant backup gets a row with
    # `toi: "00:00"`/omitted, `shotsAgainst: 0`, `starter: false`,
    # `decision: null`. Left in, this inflates "games played with this
    # team" (and the games actually fed into the rolling-window trend)
    # for every goalie on a two-goalie roster -- a real goalie who faced
    # 18 games' worth of shots this season showed up with 29 "games" once
    # every game his *backup* dressed for was counted too.
    goalies = [
        parsed for row in player_stats.get("goalies", []) if (parsed := _parse_goalie_row(row)).toi_seconds
    ]

    return GamePlayerStatsDocument(
        league=LEAGUE,
        season=season,
        game_id=raw["id"],
        game_date=raw["gameDate"],
        team=team,
        opponent=opponent,
        home_away=home_away,
        source_endpoint=fetched.source_endpoint,
        fetched_at=fetched_at,
        raw_response_hash=hashlib.sha256(fetched.raw_bytes).hexdigest(),
        # NHL skater TOI is part of this same boxscore call, not a
        # separate fetch (see models.GamePlayerStatsDocument's
        # docstring) -- always available, nothing to attribute to a
        # second endpoint.
        skater_toi_available=True,
        skater_toi_source_endpoint=None,
        skater_toi_raw_response_hash=None,
        skaters=skaters,
        goalies=goalies,
    )


def _parse_skater_row(row: dict[str, Any]) -> SkaterGameStat:
    position = row["position"]
    return SkaterGameStat(
        player_id=row["playerId"],
        name=row["name"]["default"],
        sweater_number=row.get("sweaterNumber"),
        position=position,
        position_group=position_group_for(LEAGUE, position),
        goals=row["goals"],
        assists=row["assists"],
        points=row["points"],
        plus_minus=row["plusMinus"],
        pim=row["pim"],
        shots_on_goal=row["sog"],
        hits=row["hits"],
        blocked_shots=row["blockedShots"],
        giveaways=row.get("giveaways"),
        takeaways=row.get("takeaways"),
        faceoff_win_pct=row.get("faceoffWinningPctg"),
        toi_seconds=parse_mmss_to_seconds(row.get("toi")),
        shifts=row.get("shifts"),
    )


def _parse_goalie_row(row: dict[str, Any]) -> GoalieGameStat:
    return GoalieGameStat(
        player_id=row["playerId"],
        name=row["name"]["default"],
        sweater_number=row.get("sweaterNumber"),
        position=row["position"],
        shots_against=row.get("shotsAgainst", 0),
        saves=row.get("saves", 0),
        goals_against=row.get("goalsAgainst", 0),
        save_pct=row.get("savePctg"),
        toi_seconds=parse_mmss_to_seconds(row.get("toi")),
        decision=row.get("decision"),
        starter=bool(row.get("starter", False)),
    )


# Shootout attempts are excluded from shot ingestion entirely -- a
# fundamentally different 1-on-1 context, not a sample of a player's
# normal shot profile (see models.py's ShotEvent docstring).
_SHOOTOUT_PERIOD_TYPE = "SO"
_SHOT_TYPE_DESC_KEYS = {"shot-on-goal", "missed-shot", "blocked-shot", "goal"}
_OUTCOME_BY_TYPE_DESC_KEY = {
    "shot-on-goal": "save",
    "goal": "goal",
    "missed-shot": "miss",
    "blocked-shot": "block",
}


def normalize_shot_coords(x: float, y: float, *, attacking_side: str) -> tuple[float, float]:
    """Flip raw ice coordinates so the shooter's team always attacks
    positive x -- a 180-degree rotation about center ice (negate both
    x and y), the standard convention for "every shot normalized to one
    attacking direction," not a left/right mirror (docs/DATA-SOURCES.md
    1.10.4). `attacking_side` is "left" or "right", already resolved by
    the caller from `homeTeamDefendingSide` plus whether the shooter's
    team is home or away.
    """
    if attacking_side == "left":
        return -x, -y
    return x, y


def _attacking_side(*, shooter_is_home: bool, home_team_defending_side: str) -> str:
    """Home attacks the OPPOSITE of what it defends; away attacks the
    SAME side home defends (they're on opposite ends of the ice).
    """
    home_attacking_side = "left" if home_team_defending_side == "right" else "right"
    if shooter_is_home:
        return home_attacking_side
    return "right" if home_attacking_side == "left" else "left"


def _strength_state(situation_code: str | None, *, shooter_is_home: bool) -> str:
    """`situationCode` is a 4-digit string:
    [awayGoalieInNet, awaySkaters, homeSkaters, homeGoalieInNet] --
    confirmed against real penalty events (docs/DATA-SOURCES.md 1.10.1):
    a penalty on the away team flips the next code's homeSkaters digit
    up (home power play), and vice versa. Missing/malformed codes (e.g.
    a shootout attempt, already filtered out upstream, or a genuinely
    absent field) fall back to "other" rather than guessing.
    """
    if not situation_code or len(situation_code) != 4 or not situation_code.isdigit():
        return "other"
    away_goalie_in, away_skaters, home_skaters, home_goalie_in = (int(c) for c in situation_code)
    if shooter_is_home:
        own_skaters, opp_skaters, own_goalie_in, opp_goalie_in = (
            home_skaters,
            away_skaters,
            home_goalie_in,
            away_goalie_in,
        )
    else:
        own_skaters, opp_skaters, own_goalie_in, opp_goalie_in = (
            away_skaters,
            home_skaters,
            away_goalie_in,
            home_goalie_in,
        )
    if own_skaters > opp_skaters:
        return "pp"
    if own_skaters < opp_skaters:
        return "pk"
    if own_goalie_in and opp_goalie_in:
        return "ev"
    return "other"


def parse_play_by_play_shots(
    fetched: FetchedPlayByPlay, *, team: str, zones_config: dict[str, Any]
) -> list[ShotEvent]:
    """Every shot attempt (goal/save/miss/block) in a finished game,
    for BOTH teams -- `team` is only used to confirm this game actually
    involves the team we're ingesting for (same validation
    `parse_boxscore` does), not to filter the output: a goalie's zone
    read needs shots AGAINST his team too, and a single finished game
    only needs fetching once regardless of which team's players end up
    using it (see models.py's GameShotsDocument docstring).
    """
    raw = fetched.data
    home = raw["homeTeam"]
    away = raw["awayTeam"]
    home_abbrev, away_abbrev = home["abbrev"], away["abbrev"]
    if team not in (home_abbrev, away_abbrev):
        raise ValueError(
            f"Team {team!r} did not play in game {raw.get('id')} ({away_abbrev} @ {home_abbrev})"
        )

    team_id_by_player_id = {rs["playerId"]: rs["teamId"] for rs in raw["rosterSpots"]}
    home_id = home["id"]
    game_date = raw["gameDate"]

    shots: list[ShotEvent] = []
    for play in raw.get("plays", []):
        type_desc_key = play.get("typeDescKey")
        if type_desc_key not in _SHOT_TYPE_DESC_KEYS:
            continue
        if play.get("periodDescriptor", {}).get("periodType") == _SHOOTOUT_PERIOD_TYPE:
            continue

        details = play.get("details", {})
        shooter_id = (
            details.get("scoringPlayerId") if type_desc_key == "goal" else details.get("shootingPlayerId")
        )
        x, y = details.get("xCoord"), details.get("yCoord")
        if shooter_id is None or x is None or y is None:
            # Defensive only -- never observed missing on a real shot-type
            # event during probing, but a shot we can't locate or attribute
            # is worth skipping loudly-by-omission rather than guessing.
            continue

        shooter_team_id = team_id_by_player_id.get(shooter_id)
        shooter_is_home = shooter_team_id == home_id
        shooter_team_abbrev = home_abbrev if shooter_is_home else away_abbrev

        attacking_side = _attacking_side(
            shooter_is_home=shooter_is_home,
            home_team_defending_side=play.get("homeTeamDefendingSide", "right"),
        )
        x_norm, y_norm = normalize_shot_coords(x, y, attacking_side=attacking_side)

        shots.append(
            ShotEvent(
                game_id=raw["id"],
                game_date=game_date,
                period=play["periodDescriptor"]["number"],
                time_in_period=play["timeInPeriod"],
                shooter_id=shooter_id,
                shooter_team=shooter_team_abbrev,
                goalie_id=details.get("goalieInNetId"),
                # Confirmed live (docs/DATA-SOURCES.md 1.10): a blocked
                # shot's `blockingPlayerId` can belong to the SHOOTER's
                # own team (`"reason": "teammate-blocked"` -- a shot
                # deflected by a teammate in front of the net before it
                # could reach the goalie). Real, not a parsing bug --
                # attribution to the shooter above is unaffected either
                # way.
                blocker_id=details.get("blockingPlayerId") if type_desc_key == "blocked-shot" else None,
                x=float(x),
                y=float(y),
                x_norm=float(x_norm),
                y_norm=float(y_norm),
                zone=zone_for(x_norm, y_norm, zones_config),
                shot_type=details.get("shotType"),
                outcome=_OUTCOME_BY_TYPE_DESC_KEY[type_desc_key],
                strength_state=_strength_state(play.get("situationCode"), shooter_is_home=shooter_is_home),
            )
        )
    return shots


# --- Shifts (Phase 3, linemates/deployment task) --------------------

# Only a `typeCode` 517 row is a real shift -- 505 rows are goal
# markers interleaved into the same feed (confirmed live, docs/
# DATA-SOURCES.md 1.10.1), with no duration at all.
SHIFT_CHART_ROW_TYPE = 517


def parse_shift_chart_rows(
    fetched: FetchedShiftChart, *, tracked_team: str, exclude_player_ids: set[int]
) -> list[ShiftInterval]:
    """Real shifts (both teams) from the shiftcharts API -- empty input
    (`fetched.rows == []`) means this game isn't published there yet;
    the caller is responsible for falling back to the HTML report in
    that case, not this function (it has no opinion on sourcing, only
    parsing). `exclude_player_ids` is every known goalie id for both
    teams in this game (see ingest.py's `known_goalie_ids_for_team`) --
    filtered out entirely, never represented as a `ShiftInterval` at
    all.
    """
    intervals: list[ShiftInterval] = []
    for row in fetched.rows:
        if row.get("typeCode") != SHIFT_CHART_ROW_TYPE:
            continue
        player_id = row["playerId"]
        if player_id in exclude_player_ids:
            continue
        start = parse_mmss_to_seconds(row["startTime"])
        end = parse_mmss_to_seconds(row["endTime"])
        team_code = row["teamAbbrev"]
        intervals.append(
            ShiftInterval(
                game_id=row["gameId"],
                period=row["period"],
                team=team_code,
                is_tracked_team=(team_code == tracked_team),
                player_id=player_id,
                jersey_number=None,
                start_seconds=start,
                end_seconds=end,
                duration_seconds=end - start,
            )
        )
    return intervals


# --- HTML shift report fallback (NHL only; see docs/DATA-SOURCES.md
# 1.10.2 for why this exists: the shiftcharts API publishes on a
# ~3-4 week lag, these legacy reports do not). Real, public, no auth,
# confirmed live. A player is identified only by jersey number + name
# in this format -- never a numeric id -- so the TRACKED team's shifts
# are resolved to a real player_id via that team's own already-known
# roster (sweater_number -> player_id, from the already-ingested game
# document); the OPPONENT's shifts keep `player_id=None` throughout,
# which is never a problem since opponent identity is never used, only
# presence (see metrics/deployment.py's module docstring).


class _ShiftReportCellExtractor(HTMLParser):
    """Flattens every `<td>...</td>` in document order into plain
    text. Deliberately ignores table/row nesting entirely -- the report
    is a fixed, well-known legacy format (unchanged for many seasons;
    the same one public shift-scraping tools like `nhlscrapi` and
    `hockey-scraper` already rely on), and a flat cell sequence is far
    simpler and just as reliable to pattern-match against than tracking
    nested `<table>` structure.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: list[str] = []
        self._in_td = False
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "td":
            self._in_td = True
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "td":
            text = "".join(self._buf).replace("\xa0", " ").strip()
            self.cells.append(text)
            self._in_td = False

    def handle_data(self, data: str) -> None:
        if self._in_td:
            self._buf.append(data)


_PLAYER_HEADER_RE = re.compile(r"^(\d+)\s+([^,]+),\s*(.+)$")


class HtmlShiftReportParseError(ValueError):
    """Raised when the report's structure doesn't match the expected,
    long-stable legacy format -- a real page change, not guessed around.
    The caller treats this the same as a failed reconciliation: that
    game's shifts are marked unavailable, never faked.
    """


def parse_html_shift_report(html_text: str) -> list[dict[str, Any]]:
    """Every shift row in one TH/TV report, as plain dicts:
    `{jersey_number, last_name, first_name, period, start_seconds,
    end_seconds, duration_seconds}` (seconds elapsed in that period --
    the report's own "Elapsed / Game" pair, we keep only Elapsed, same
    convention as every other period-local time in this pipeline).
    Raises `HtmlShiftReportParseError` if not one single player header
    is found at all (an error page, an unexpected redirect, or a real
    format change) -- never returns an empty list silently in that case.
    """
    extractor = _ShiftReportCellExtractor()
    extractor.feed(html_text)
    cells = extractor.cells

    rows: list[dict[str, Any]] = []
    i = 0
    n = len(cells)
    players_found = 0
    while i < n:
        m = _PLAYER_HEADER_RE.match(cells[i])
        if not m:
            i += 1
            continue
        players_found += 1
        jersey_number = int(m.group(1))
        last_name = m.group(2).strip()
        first_name = m.group(3).strip()
        i += 1
        if i < n and cells[i].startswith("Shift"):
            i += 6  # the 6-cell column header row for this player's shift table
        while i + 5 < n:
            row = cells[i : i + 6]
            if not row[0].isdigit() or " / " not in row[2] or " / " not in row[3]:
                break
            try:
                period = int(row[1])
                start_seconds = parse_mmss_to_seconds(row[2].split(" / ")[0])
                end_seconds = parse_mmss_to_seconds(row[3].split(" / ")[0])
                duration_seconds = parse_mmss_to_seconds(row[4])
            except ValueError as exc:
                raise HtmlShiftReportParseError(
                    f"Shift row did not match the expected M:SS shape: {row!r}"
                ) from exc
            rows.append(
                {
                    "jersey_number": jersey_number,
                    "last_name": last_name,
                    "first_name": first_name,
                    "period": period,
                    "start_seconds": start_seconds,
                    "end_seconds": end_seconds,
                    "duration_seconds": duration_seconds,
                }
            )
            i += 6
    if players_found == 0:
        raise HtmlShiftReportParseError("No player shift tables found at all -- unexpected page shape")
    return rows


def build_shift_intervals_from_html(
    *,
    game_id: int,
    tracked_rows: list[dict[str, Any]],
    opponent_rows: list[dict[str, Any]],
    tracked_team: str,
    opponent_team: str,
    tracked_player_id_by_jersey: dict[int, int],
    tracked_exclude_player_ids: set[int],
) -> list[ShiftInterval]:
    """Combine the tracked team's and the opponent's parsed HTML rows
    into one game's `ShiftInterval` list. The tracked side is resolved
    to real player_id via `tracked_player_id_by_jersey` (built from the
    already-ingested game document's own skaters+goalies, see
    ingest.py) and has its own goalie(s) excluded by id, same as the
    API path. The opponent side never gets a real player_id (see module
    docstring) and has its goalie(s) excluded by the shift-PATTERN
    heuristic instead (metrics/deployment.py's
    `is_likely_goalie_by_shift_pattern`), since no roster cross-
    reference is available for them without an extra live call.
    """
    intervals: list[ShiftInterval] = []
    for row in tracked_rows:
        player_id = tracked_player_id_by_jersey.get(row["jersey_number"])
        if player_id is None or player_id in tracked_exclude_player_ids:
            continue
        intervals.append(
            ShiftInterval(
                game_id=game_id,
                period=row["period"],
                team=tracked_team,
                is_tracked_team=True,
                player_id=player_id,
                jersey_number=row["jersey_number"],
                start_seconds=row["start_seconds"],
                end_seconds=row["end_seconds"],
                duration_seconds=row["duration_seconds"],
            )
        )

    totals_by_jersey: dict[int, tuple[int, int]] = {}
    for row in opponent_rows:
        shifts, total = totals_by_jersey.get(row["jersey_number"], (0, 0))
        totals_by_jersey[row["jersey_number"]] = (shifts + 1, total + row["duration_seconds"])
    opponent_goalie_jerseys = {
        jersey
        for jersey, (shift_count, total_seconds) in totals_by_jersey.items()
        if is_likely_goalie_by_shift_pattern(total_seconds=total_seconds, shift_count=shift_count)
    }
    for row in opponent_rows:
        if row["jersey_number"] in opponent_goalie_jerseys:
            continue
        intervals.append(
            ShiftInterval(
                game_id=game_id,
                period=row["period"],
                team=opponent_team,
                is_tracked_team=False,
                player_id=None,
                jersey_number=row["jersey_number"],
                start_seconds=row["start_seconds"],
                end_seconds=row["end_seconds"],
                duration_seconds=row["duration_seconds"],
            )
        )
    return intervals
