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
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from wingdex_pipeline.http import RateLimitedSession
from wingdex_pipeline.league_config import position_group_for
from wingdex_pipeline.models import (
    GamePlayerStatsDocument,
    GoalieGameStat,
    SkaterGameStat,
    parse_mmss_to_seconds,
)

API_WEB_BASE = "https://api-web.nhle.com/v1"
STATS_BASE = "https://api.nhle.com/stats/rest/en"
LEAGUE = "nhl"
REGULAR_SEASON_GAME_TYPE = 2
FINISHED_GAME_STATE = "OFF"
STATS_PAGE_SIZE = 100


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


class NHLSource(Protocol):
    def get_team_schedule_season(self, team: str) -> dict[str, Any]: ...
    def get_boxscore(self, game_id: int) -> FetchedBoxscore: ...
    def get_skater_summary_rows(self, season: str) -> list[dict[str, Any]]: ...
    def get_skater_realtime_rows(self, season: str) -> list[dict[str, Any]]: ...
    def get_goalie_summary_rows(self, season: str) -> list[dict[str, Any]]: ...


class NHLLiveSource:
    """Hits the real, unofficial NHL endpoints."""

    def __init__(self, http: RateLimitedSession):
        self._http = http

    def get_team_schedule_season(self, team: str) -> dict[str, Any]:
        return self._http.get_json(f"{API_WEB_BASE}/club-schedule-season/{team}/now")

    def get_boxscore(self, game_id: int) -> FetchedBoxscore:
        url = f"{API_WEB_BASE}/gamecenter/{game_id}/boxscore"
        data, raw_bytes = self._http.get_json_with_raw(url)
        return FetchedBoxscore(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_skater_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return paginate(lambda start: self._fetch_stats_page("skater/summary", season, start))

    def get_skater_realtime_rows(self, season: str) -> list[dict[str, Any]]:
        return paginate(lambda start: self._fetch_stats_page("skater/realtime", season, start))

    def get_goalie_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return paginate(lambda start: self._fetch_stats_page("goalie/summary", season, start))

    def _fetch_stats_page(self, report: str, season: str, start: int) -> dict[str, Any]:
        url = f"{STATS_BASE}/{report}"
        params = {
            "isAggregate": "false",
            "isGame": "false",
            "start": start,
            "limit": STATS_PAGE_SIZE,
            # Sort by playerId (not a stat column) so page boundaries are
            # stable even if two players are tied on whatever stat we'd
            # otherwise sort by.
            "sort": json.dumps([{"property": "playerId", "direction": "ASC"}]),
            "cayenneExp": f"seasonId={season} and gameTypeId={REGULAR_SEASON_GAME_TYPE}",
        }
        return self._http.get_json(url, params=params)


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

    def get_skater_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return self._load("skater_summary.json")["data"]

    def get_skater_realtime_rows(self, season: str) -> list[dict[str, Any]]:
        return self._load("skater_realtime.json")["data"]

    def get_goalie_summary_rows(self, season: str) -> list[dict[str, Any]]:
        return self._load("goalie_summary.json")["data"]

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
        if g.get("gameState") == FINISHED_GAME_STATE
        and g.get("gameType") == REGULAR_SEASON_GAME_TYPE
    ]
    return sorted(games, key=lambda g: g["gameDate"])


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
            f"Team {team!r} did not play in game {raw.get('id')} "
            f"({away_abbrev} @ {home_abbrev})"
        )

    player_stats = raw["playerByGameStats"][side_key]
    skaters = [
        _parse_skater_row(row)
        for group in ("forwards", "defense")
        for row in player_stats.get(group, [])
    ]
    # Every DRESSED goalie shows up in `playerByGameStats...goalies[]`,
    # including a backup who never left the bench -- confirmed against
    # real live data (not the trimmed fixtures) during the owner's Phase
    # 2 review: a true non-participant backup gets a row with
    # `toi: "00:00"`/omitted, `shotsAgainst: 0`, `starter: false`,
    # `decision: null`. Left in, this inflates "games played with this
    # team" (and the games actually fed into the rolling-window trend)
    # for every goalie on a two-goalie roster -- a real goalie who faced
    # 18 games' worth of shots this season showed up with 29 "games" once
    # every game his *backup* dressed for was counted too. A goalie who
    # recorded zero TOI didn't play in this game, full stop, so his row
    # is dropped here rather than carried through as a phantom
    # appearance with all-zero stats.
    goalies = [
        parsed
        for row in player_stats.get("goalies", [])
        if (parsed := _parse_goalie_row(row)).toi_seconds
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
