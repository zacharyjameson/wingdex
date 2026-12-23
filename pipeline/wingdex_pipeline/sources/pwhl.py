"""PWHL / HockeyTech (LeagueStat) data source: live HTTP client, a
fixture-backed stand-in for tests, and pure parsing functions shared by
both.

Endpoints and quirks here were verified live during Phase 0/0-followup
probing (see docs/DATA-SOURCES.md section 2) against the Detroit Clutch's
2026-27 regular season. Notably:

- Base URL `https://lscluster.hockeytech.com/feed/index.php`, with
  `key=446521baf8c38984` and `client_code=pwhl` required on every call
  (both unofficial, but publicly embedded in the PWHL's own site -- not
  a secret this project is exposing).
- Every response is JSONP-wrapped: a leading `(` and trailing `)` around
  the JSON body, even though no `callback=` param is ever passed. Must
  be stripped before parsing -- `requests`' own `.json()` cannot do this,
  so this module uses `RateLimitedSession.get_text_with_raw` and parses
  the unwrapped text itself.
- Season ids are small sequential integers, NOT year-encoded (unlike the
  NHL's `20262027`) -- looked up fresh each run from `?feed=modulekit&
  view=seasons`, never hardcoded (a new one appears every few months,
  and preseason/playoffs interleave with regular season numerically).
- Team ids are resolved by team CODE (e.g. "DET") against
  `?feed=modulekit&view=teamsbyseason`, same "look up, don't hardcode"
  reasoning, even though the Clutch's own id (10) has been stable since
  the probe.
- A finished game is one whose schedule row has NUMERIC home/visiting
  goal counts (future games show the literal string `"-"`) -- there is
  no `gameState`-equivalent flag on this feed's schedule rows.
- The `gamesummary` box score has NO per-game skater ice time at all
  (goalies get it there directly, via `seconds`). **Skater TOI exists on
  a DIFFERENT view, `?feed=modulekit&view=gameshifts&game_id=<id>`**
  (confirmed live, Phase C probe 2026-12-22 -- see
  docs/DATA-SOURCES.md 2.11.1): one entry per skater with a `shifts[]`
  array of `{period, start_time, end_time, length, ...}`, all `MM:SS`
  countdown-clock strings; summing `length` across a player's shifts
  matched her season-aggregate TOI (from the league skater-stats view,
  2.6/2.9) to the second for every player checked. This pipeline fetches
  that view once per finished game (`get_game_shifts`,
  `parse_game_shifts`) and merges the result into the game document
  built from `gamesummary` (`merge_shifts_into_game_document`) -- see
  ingest.py's `enrich_pwhl_games_with_shifts`. A skater's row still
  exists in `gamesummary`'s own lineup regardless of whether her shifts
  were found (lineup presence is still the authoritative "did she dress
  and appear" signal, same as before this probe -- see
  completeness.py's `skater_requires_toi` parameter, now driven by
  config/leagues.json's `capabilities.skater_game_level_toi`, true as of
  this change); a missing/failed shifts fetch for a game just leaves
  that game's skaters' `toi_seconds`/`shifts` honestly `null`
  (`GamePlayerStatsDocument.skater_toi_available=False` for that game),
  never guessed. Goalies keep the same TOI>0 filter the NHL side uses
  (confirmed live: a dressed, never-used backup goalie gets a real row
  with `seconds: 0` -- same pattern as the NHL's bench goalie quirk).
- The feed requires visible attribution wherever it's used in a real
  feature (not just this probe): "Official statistics provided by
  Professional Women's Hockey League" (linking to leaguestat.com) and
  "Powered by HockeyTech.com" (its own required link) -- see the
  `Copyright` block returned by `teamsbyseason` and docs/DATA-SOURCES.md
  2.9.4. The site adds these in its footer (Phase C).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from wingdex_pipeline.http import RateLimitedSession
from wingdex_pipeline.league_config import UnknownPositionCodeError, position_group_for
from wingdex_pipeline.models import (
    GamePlayerStatsDocument,
    GoalieGameStat,
    ShiftInterval,
    SkaterGameStat,
    parse_mmss_to_seconds,
)

LEAGUE = "pwhl"
# Confirmed live (real `gameshifts` data, all 3 of Detroit's finished
# games this season): the max `start_time` (countdown-remaining)
# observed in periods 1-3 is exactly 1200s/20:00 in every one -- a
# standard 20-minute regulation period, same as NHL. PWHL overtime
# length is NOT independently confirmed (no OT games observed yet this
# season) -- `parse_game_shift_intervals` falls back to the longest
# observed start_time in a non-regulation period as a best-effort
# period length in that case, documented there.
REGULATION_PERIOD_SECONDS = 1200
BASE_URL = "https://lscluster.hockeytech.com/feed/index.php"
FEED_KEY = "446521baf8c38984"
CLIENT_CODE = "pwhl"

_JSONP_RE = re.compile(r"^\((.*)\)\s*$", re.DOTALL)


def strip_jsonp(text: str) -> dict[str, Any] | list[Any]:
    """Unwrap `(<json>)` -> parsed JSON if the wrapper is there; parse
    as plain JSON directly otherwise. Phase 0 probing assumed every
    response on this feed was JSONP-wrapped (no leading `(`/trailing
    `)` was ever seen missing in the handful of endpoints checked then)
    -- confirmed WRONG against a live `--source live` run (2026-12-22):
    `?feed=modulekit&view=seasons` (and, by the same code path,
    `view=teamsbyseason`) returns a plain, unwrapped JSON body, while
    `?feed=statviewfeed&view=schedule` (and, presumably, the
    `view=players` season-stats reports) IS wrapped. There's no
    `callback=` param on either call to explain the difference, and no
    obvious pattern (`modulekit` vs. `statviewfeed`) has been confirmed
    as the actual rule rather than a coincidence of these two
    endpoints -- so this function is deliberately tolerant of either
    shape per call, rather than asserting one. See
    docs/DATA-SOURCES.md 2.2/2.9.7.
    """
    stripped = text.strip()
    match = _JSONP_RE.match(stripped)
    if match:
        return json.loads(match.group(1))
    return json.loads(stripped)


def _build_url(params: dict[str, str]) -> str:
    base_params = {"key": FEED_KEY, "client_code": CLIENT_CODE, **params}
    query = "&".join(f"{k}={v}" for k, v in base_params.items())
    return f"{BASE_URL}?{query}"


def build_seasons_url() -> str:
    return _build_url({"feed": "modulekit", "view": "seasons"})


def build_teams_by_season_url(season_id: str) -> str:
    return _build_url({"feed": "modulekit", "view": "teamsbyseason", "season_id": season_id})


def build_schedule_url(*, team_id: str, season_id: str) -> str:
    return _build_url(
        {"feed": "statviewfeed", "view": "schedule", "team": team_id, "season": season_id, "month": "-1"}
    )


def build_game_summary_url(game_id: int) -> str:
    return _build_url({"feed": "gc", "tab": "gamesummary", "game_id": str(game_id)})


def build_gameshifts_url(game_id: int) -> str:
    """Phase C (docs/DATA-SOURCES.md 2.11.1): the view that actually
    carries per-game SKATER ice time -- `gamesummary` (above) does not.
    Confirmed live for every one of Detroit's 3 finished games this
    season.
    """
    return _build_url({"feed": "modulekit", "view": "gameshifts", "game_id": str(game_id)})


def build_skater_season_url(season_id: str) -> str:
    return _build_url(
        {
            "feed": "statviewfeed",
            "view": "players",
            "season": season_id,
            "team": "all",
            "position": "skaters",
            "limit": "500",
        }
    )


def build_goalie_season_url(season_id: str) -> str:
    return _build_url(
        {
            "feed": "statviewfeed",
            "view": "players",
            "season": season_id,
            "team": "all",
            "position": "goalies",
            "limit": "500",
        }
    )


def latest_regular_season(seasons: list[dict[str, Any]]) -> dict[str, Any]:
    """The current regular season row from `?feed=modulekit&view=seasons`
    -- the row with the highest `season_id` among those whose
    `season_name` contains "Regular Season" (never hardcoded: a new
    season_id appears every year and preseason/playoffs interleave
    numerically -- see module docstring and docs/DATA-SOURCES.md 2.1).
    """
    regular = [s for s in seasons if "Regular Season" in s.get("season_name", "")]
    if not regular:
        raise ValueError(f"No 'Regular Season' row found in seasons list: {seasons}")
    return max(regular, key=lambda s: int(s["season_id"]))


def resolve_team_id(teams: list[dict[str, Any]], team_code: str) -> str:
    """This team's id for the given season, resolved by CODE (e.g.
    "DET") against `?feed=modulekit&view=teamsbyseason` -- never
    hardcoded, even though the Clutch's id (10) has been stable since
    Phase 0 (see module docstring: team ids are stable season-to-season
    but PWHL has added expansion teams before).
    """
    for team in teams:
        if team.get("code") == team_code:
            return str(team["id"])
    raise ValueError(f"No team with code {team_code!r} found in teamsbyseason: {teams}")


def team_code_by_id(teams: list[dict[str, Any]]) -> dict[str, str]:
    return {str(t["id"]): t["code"] for t in teams}


def list_finished_game_ids(schedule_rows: list[dict[str, Any]]) -> list[int]:
    """Every game on this team's schedule whose score is already in
    (both goal counts are numeric, not the literal string "-" a
    not-yet-played game shows) -- see module docstring. Takes already-
    flattened row dicts (as `FetchedSeasonRows.rows`/`_flatten_
    statviewfeed_rows` produce them -- the `prop`/`row` envelope is
    stripped before this function ever sees them). Sorted by game_id
    ascending, a reasonable chronological proxy for THIS purpose
    (deciding what to fetch), since each game's real date comes from
    its own gamesummary fetch once fetched -- see ingest.py.
    """
    finished: list[int] = []
    for row in schedule_rows:
        home_score = row.get("home_goal_count")
        visiting_score = row.get("visiting_goal_count")
        if _is_numeric(home_score) and _is_numeric(visiting_score):
            finished.append(int(row["game_id"]))
    return sorted(finished)


def _is_numeric(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lstrip("-").isdigit() and value.strip() != "-"


@dataclass(frozen=True)
class FetchedGameSummary:
    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedGameShifts:
    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class SkaterShiftSummary:
    """One skater's shift totals for one game, from `parse_game_shifts`."""

    toi_seconds: int
    shifts: int


@dataclass(frozen=True)
class FetchedSeasonRows:
    """Already-flattened `row` dicts from a `statviewfeed` list response
    (schedule, league skater/goalie season stats) -- the `prop`/`row`
    split and section/header scaffolding are stripped here, once, so
    every caller downstream works with plain field dicts the same way
    the NHL source's rows already are.
    """

    rows: list[dict[str, Any]]
    raw_bytes: bytes
    source_endpoint: str


class PWHLSource(Protocol):
    def get_seasons(self) -> list[dict[str, Any]]: ...
    def get_teams_by_season(self, season_id: str) -> list[dict[str, Any]]: ...
    def get_schedule(self, *, team_id: str, season_id: str) -> FetchedSeasonRows: ...
    def get_game_summary(self, game_id: int) -> FetchedGameSummary: ...
    def get_game_shifts(self, game_id: int) -> FetchedGameShifts: ...
    def get_skater_season_rows(self, season_id: str) -> FetchedSeasonRows: ...
    def get_goalie_season_rows(self, season_id: str) -> FetchedSeasonRows: ...


def _flatten_statviewfeed_rows(payload: list[Any]) -> list[dict[str, Any]]:
    """`[{"sections": [{"data": [{"prop": {...}, "row": {...}}, ...]}]}]`
    -> the list of `row` dicts -- the shape every `statviewfeed` response
    (schedule, league skater/goalie season stats) shares. Raises
    ValueError (not a silent empty list) if the envelope doesn't match,
    since a shape change here would otherwise look like "zero rows",
    not "the API changed."
    """
    try:
        sections = payload[0]["sections"]
        rows = [entry["row"] for section in sections for entry in section["data"]]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"Unexpected statviewfeed envelope shape: {payload!r}") from exc
    return rows


class PWHLLiveSource:
    """Hits the real, unofficial PWHL/HockeyTech feed."""

    def __init__(self, http: RateLimitedSession):
        self._http = http

    def get_seasons(self) -> list[dict[str, Any]]:
        text, _raw = self._http.get_text_with_raw(build_seasons_url())
        payload = strip_jsonp(text)
        return payload["SiteKit"]["Seasons"]

    def get_teams_by_season(self, season_id: str) -> list[dict[str, Any]]:
        text, _raw = self._http.get_text_with_raw(build_teams_by_season_url(season_id))
        payload = strip_jsonp(text)
        return payload["SiteKit"]["Teamsbyseason"]

    def get_schedule(self, *, team_id: str, season_id: str) -> FetchedSeasonRows:
        url = build_schedule_url(team_id=team_id, season_id=season_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        payload = strip_jsonp(text)
        rows = _flatten_statviewfeed_rows(payload)
        return FetchedSeasonRows(rows=rows, raw_bytes=raw_bytes, source_endpoint=url)

    def get_game_summary(self, game_id: int) -> FetchedGameSummary:
        url = build_game_summary_url(game_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        data = strip_jsonp(text)
        return FetchedGameSummary(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_game_shifts(self, game_id: int) -> FetchedGameShifts:
        url = build_gameshifts_url(game_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        data = strip_jsonp(text)
        return FetchedGameShifts(data=data, raw_bytes=raw_bytes, source_endpoint=url)

    def get_skater_season_rows(self, season_id: str) -> FetchedSeasonRows:
        url = build_skater_season_url(season_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        payload = strip_jsonp(text)
        rows = _flatten_statviewfeed_rows(payload)
        return FetchedSeasonRows(rows=rows, raw_bytes=raw_bytes, source_endpoint=url)

    def get_goalie_season_rows(self, season_id: str) -> FetchedSeasonRows:
        url = build_goalie_season_url(season_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        payload = strip_jsonp(text)
        rows = _flatten_statviewfeed_rows(payload)
        return FetchedSeasonRows(rows=rows, raw_bytes=raw_bytes, source_endpoint=url)


class PWHLFixtureSource:
    """Reads committed fixture files instead of the network. Used by
    tests and by `--source fixtures --league pwhl` CLI runs. Fixtures
    are small, curated subsets of real JSONP responses captured during
    Phase 0 probing, already unwrapped to plain JSON for simplicity (see
    pipeline/tests/fixtures/pwhl/README.md) -- the JSONP-unwrap step
    itself is exercised separately, against real raw text, in
    test_pwhl_parsing.py.
    """

    def __init__(self, fixture_dir: Path):
        self._dir = fixture_dir

    def get_seasons(self) -> list[dict[str, Any]]:
        return self._load("seasons.json")["SiteKit"]["Seasons"]

    def get_teams_by_season(self, season_id: str) -> list[dict[str, Any]]:
        return self._load("teams.json")["SiteKit"]["Teamsbyseason"]

    def get_schedule(self, *, team_id: str, season_id: str) -> FetchedSeasonRows:
        return self._load_rows("schedule_det.json", f"{BASE_URL}?feed=statviewfeed&view=schedule")

    def get_game_summary(self, game_id: int) -> FetchedGameSummary:
        path = self._dir / f"gamesummary_{game_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        return FetchedGameSummary(
            data=data, raw_bytes=raw_bytes, source_endpoint=build_game_summary_url(game_id)
        )

    def get_game_shifts(self, game_id: int) -> FetchedGameShifts:
        path = self._dir / f"gameshifts_{game_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        return FetchedGameShifts(
            data=data, raw_bytes=raw_bytes, source_endpoint=build_gameshifts_url(game_id)
        )

    def get_skater_season_rows(self, season_id: str) -> FetchedSeasonRows:
        return self._load_rows("skaters_season.json", build_skater_season_url(season_id))

    def get_goalie_season_rows(self, season_id: str) -> FetchedSeasonRows:
        return self._load_rows("goalies_season.json", build_goalie_season_url(season_id))

    def _load_rows(self, filename: str, source_endpoint: str) -> FetchedSeasonRows:
        path = self._dir / filename
        raw_bytes = path.read_bytes()
        payload = json.loads(raw_bytes)
        rows = _flatten_statviewfeed_rows(payload)
        return FetchedSeasonRows(rows=rows, raw_bytes=raw_bytes, source_endpoint=source_endpoint)

    def _load(self, filename: str) -> Any:
        with (self._dir / filename).open("r", encoding="utf-8") as f:
            return json.load(f)


def _int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    return int(value)


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _parse_pwhl_skater_row(row: dict[str, Any]) -> SkaterGameStat:
    """One skater row from `home_team_lineup.players[]`/
    `visitor_team_lineup.players[]`. Confirmed fields, per-game
    (docs/DATA-SOURCES.md 2.4): goals/assists/plusminus/pim arrive as
    real JSON ints; shots/shots_on/hits/faceoff_*/shots_blocked_by_player
    arrive as STRINGS -- coerced here, once, rather than trusting the
    feed's own inconsistent typing downstream. No `points` field on this
    row at all (unlike the league season-stats endpoint) -- computed as
    goals + assists, same arithmetic every box score uses.
    """
    position = row["position_str"]
    goals = _int(row.get("goals"))
    assists = _int(row.get("assists"))
    faceoff_attempts = _int(row.get("faceoff_attempts"))
    faceoff_wins = _int(row.get("faceoff_wins"))
    return SkaterGameStat(
        player_id=int(row["player_id"]),
        name=f"{row['first_name']} {row['last_name']}".strip(),
        sweater_number=_int(row["jersey_number"]) if row.get("jersey_number") not in (None, "") else None,
        position=position,
        position_group=position_group_for(LEAGUE, position),
        goals=goals,
        assists=assists,
        points=goals + assists,
        plus_minus=_int(row.get("plusminus")),
        pim=_int(row.get("pim")),
        shots_on_goal=_int(row.get("shots_on")),
        hits=_int(row.get("hits")),
        blocked_shots=_int(row.get("shots_blocked_by_player")),
        # Confirmed absent from this feed entirely, not just unused --
        # see docs/DATA-SOURCES.md 2.4/2.5.
        giveaways=None,
        takeaways=None,
        faceoff_win_pct=(faceoff_wins / faceoff_attempts) if faceoff_attempts > 0 else None,
        # This function only ever reads the gamesummary row, which has
        # no skater TOI (see module docstring) -- these start None and
        # are filled in afterward, separately, from the gameshifts view
        # by `merge_shifts_into_game_document`, if and when that fetch
        # succeeds for this game.
        toi_seconds=None,
        shifts=None,
    )


def _parse_pwhl_goalie_row(row: dict[str, Any]) -> GoalieGameStat:
    """One goalie row from `home_team_lineup.goalies[]`/
    `visitor_team_lineup.goalies[]`. Unlike skaters, PWHL goalies DO
    carry real per-game TOI (`seconds`) -- confirmed live, same
    dressed-but-never-played backup quirk as the NHL side (a backup who
    never left the bench gets `seconds: 0`, filtered out by
    `parse_game_summary` the same way `sources/nhl.py` filters a
    zero-TOI goalie). `decision` (W/L) is not present on this row at
    all in the observed shape -- left None (never guessed from the
    final score) rather than derived from an assumption about which
    goalie "gets" a team's win.
    """
    return GoalieGameStat(
        player_id=int(row["player_id"]),
        name=f"{row['first_name']} {row['last_name']}".strip(),
        sweater_number=_int(row["jersey_number"]) if row.get("jersey_number") not in (None, "") else None,
        position=row.get("position_str", "G"),
        shots_against=_int(row.get("shots_against")),
        saves=_int(row.get("saves")),
        goals_against=_int(row.get("goals_against")),
        save_pct=(
            _int(row.get("saves")) / _int(row.get("shots_against"))
            if _int(row.get("shots_against")) > 0
            else None
        ),
        toi_seconds=_int(row.get("seconds")) or None,
        decision=None,
        starter=row.get("start") == "1",
    )


def parse_game_summary(
    fetched: FetchedGameSummary,
    *,
    season: str,
    team_id: str,
    team_code: str,
    team_code_by_id_map: dict[str, str],
    fetched_at: str,
) -> GamePlayerStatsDocument:
    """Parse a fetched gamesummary into a per-game document, scoped to
    ONE team (`team_id`) -- same "ingestion always fetches one team's
    own games" convention `sources/nhl.py.parse_boxscore` uses, for the
    same reason (a mid-season trade, if PWHL ever has one, is then
    handled for free: a traded player's games with her old team were
    never fetched into THIS team's games/ directory).
    """
    gs = fetched.data["GC"]["Gamesummary"]
    meta = gs["meta"]
    home_team_id, visiting_team_id = meta["home_team"], meta["visiting_team"]

    if team_id == home_team_id:
        home_away, opponent_id, lineup_key = "home", visiting_team_id, "home_team_lineup"
    elif team_id == visiting_team_id:
        home_away, opponent_id, lineup_key = "away", home_team_id, "visitor_team_lineup"
    else:
        raise ValueError(
            f"Team id {team_id!r} did not play in game {meta.get('id')} "
            f"(home={home_team_id}, visiting={visiting_team_id})"
        )

    opponent = team_code_by_id_map.get(opponent_id, opponent_id)
    lineup = gs[lineup_key]

    # Every player listed in the lineup is, by construction, someone who
    # dressed for and appeared in this game -- there's no TOI field to
    # separately confirm that for a skater (see module docstring), so
    # row presence itself IS the "did she play" signal here, unlike the
    # NHL side's toi_seconds>0 filter. Goalies DO get that same TOI
    # filter, since a dressed-but-unused backup goalie is a real,
    # confirmed pattern in this feed too.
    skaters = [_parse_pwhl_skater_row(row) for row in lineup.get("players", [])]
    goalies = [
        parsed for row in lineup.get("goalies", []) if (parsed := _parse_pwhl_goalie_row(row)).toi_seconds
    ]

    return GamePlayerStatsDocument(
        league=LEAGUE,
        season=season,
        game_id=int(meta["id"]),
        game_date=meta["date_played"],
        team=team_code,
        opponent=opponent,
        home_away=home_away,
        source_endpoint=fetched.source_endpoint,
        fetched_at=fetched_at,
        raw_response_hash=hashlib.sha256(fetched.raw_bytes).hexdigest(),
        # Honest default: this function only ever reads the gamesummary
        # response, which has no skater TOI at all (see module
        # docstring). Skater TOI is a SEPARATE fetch (gameshifts),
        # merged in afterward by `merge_shifts_into_game_document` --
        # see that function and ingest.py's enrich_pwhl_games_with_shifts.
        skater_toi_available=False,
        skater_toi_source_endpoint=None,
        skater_toi_raw_response_hash=None,
        skaters=skaters,
        goalies=goalies,
    )


def parse_game_shifts(fetched: FetchedGameShifts) -> dict[int, SkaterShiftSummary]:
    """Every skater's (player_id -> SkaterShiftSummary) for one game, from
    `?feed=modulekit&view=gameshifts` (docs/DATA-SOURCES.md 2.11.1).

    Shape: `payload["SiteKit"]["Gameshifts"]["home"/"visitor"]`, each a
    list of player entries with `player_id` and a `shifts[]` array of
    `{period, start_time, end_time, length, goal_on_shift,
    penalty_on_shift}`, `length` an `MM:SS` countdown-clock string (same
    format `parse_mmss_to_seconds` already handles for season-aggregate
    TOI). Both sides are merged into one dict keyed by player_id --
    which team a player is on doesn't matter here, `parse_game_summary`'s
    caller already knows which players are on ITS team's lineup and
    looks them up by id.

    Raises ValueError if the top-level envelope
    (`SiteKit`/`Gameshifts`/`home`/`visitor`) doesn't match at all --
    same "a shape change here would otherwise look like zero players,
    not an API change" reasoning as `_flatten_statviewfeed_rows`. A
    malformed INDIVIDUAL player or shift entry (missing player_id,
    unparseable length) is skipped with a loud warning instead -- one
    bad row elsewhere in a game's shift list should never block every
    other player's real TOI for that game.
    """
    try:
        sections = fetched.data["SiteKit"]["Gameshifts"]
        home = sections["home"]
        visitor = sections["visitor"]
    except (KeyError, TypeError) as exc:
        raise ValueError(
            f"Unexpected gameshifts envelope shape: {fetched.data!r}"
        ) from exc

    totals: dict[int, SkaterShiftSummary] = {}
    for side_name, side_players in (("home", home), ("visitor", visitor)):
        for player in side_players:
            player_id_raw = player.get("player_id")
            try:
                player_id = int(player_id_raw)
            except (TypeError, ValueError):
                print(
                    "[wingdex-pipeline] WARNING: skipping gameshifts player row with "
                    f"unparseable player_id {player_id_raw!r} on the {side_name} side "
                    f"({fetched.source_endpoint}) -- row: {player!r}"
                )
                continue

            total_seconds = 0
            shift_count = 0
            for shift in player.get("shifts") or []:
                length = shift.get("length") if isinstance(shift, dict) else None
                try:
                    seconds = parse_mmss_to_seconds(length)
                except ValueError:
                    print(
                        "[wingdex-pipeline] WARNING: skipping malformed shift "
                        f"(unparseable length {length!r}) for player_id={player_id} "
                        f"({fetched.source_endpoint})"
                    )
                    continue
                if seconds is None:
                    continue
                total_seconds += seconds
                shift_count += 1

            totals[player_id] = SkaterShiftSummary(toi_seconds=total_seconds, shifts=shift_count)

    return totals


def parse_game_shift_intervals(
    fetched: FetchedGameShifts,
    *,
    game_id: int,
    home_team_code: str,
    visitor_team_code: str,
    tracked_team_code: str,
    exclude_player_ids: set[int],
) -> list[ShiftInterval]:
    """The SAME `gameshifts` response `parse_game_shifts` reads, but kept
    as individual `ShiftInterval`s (both teams) instead of collapsed into
    per-player totals -- this is the richer shape Phase 3 (linemates/
    deployment) needs for shift-overlap math. Deliberately a second,
    separate parser over the same fetched data (not a refactor of
    `parse_game_shifts`) so the existing, already-correct TOI/shift-count
    enrichment this document's `skaters[].toi_seconds` depends on is
    never put at risk by a change made for a different feature.

    `start_time`/`end_time` in the raw feed are COUNTDOWN
    clock strings (time REMAINING in the period, confirmed live by
    checking `start_time - end_time == length` in seconds across all 750
    real shifts in Detroit's first 3 games -- holds exactly, zero
    mismatches) -- converted here to the elapsed-seconds-in-period
    convention `ShiftInterval` uses everywhere else
    (`period_length - remaining`). Regulation periods (1-3) are a
    confirmed 1200s (20:00); a non-regulation period's length is NOT
    independently confirmed (PWHL hasn't needed overtime in any game
    probed so far) and falls back to the longest `start_time` observed
    in that period, this game, as a best-effort period length.

    Goalies are excluded via `exclude_player_ids` (see
    ingest.py's `known_goalie_ids_for_team`), same contract as the NHL
    side. A malformed individual shift (unparseable time, as in the one
    real blank-`end_time`/zero-`length` row observed in Detroit's own
    data) is skipped with a warning, never guessed -- same defensive
    posture as `parse_game_shifts`.
    """
    try:
        sections = fetched.data["SiteKit"]["Gameshifts"]
        home = sections["home"]
        visitor = sections["visitor"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unexpected gameshifts envelope shape: {fetched.data!r}") from exc

    raw_shifts: list[tuple[str, int, dict[str, Any]]] = []
    for side_players, team_code in (
        (home, home_team_code),
        (visitor, visitor_team_code),
    ):
        for player in side_players:
            try:
                player_id = int(player.get("player_id"))
            except (TypeError, ValueError):
                continue
            for shift in player.get("shifts") or []:
                if not isinstance(shift, dict):
                    continue
                raw_shifts.append((team_code, player_id, shift))

    period_lengths: dict[int, int] = {}
    for _, _, shift in raw_shifts:
        try:
            period = int(shift["period"])
            remaining = parse_mmss_to_seconds(shift["start_time"])
        except (KeyError, ValueError, TypeError):
            continue
        if remaining is None:
            continue
        if period in (1, 2, 3):
            period_lengths[period] = REGULATION_PERIOD_SECONDS
        else:
            period_lengths[period] = max(period_lengths.get(period, 0), remaining)

    intervals: list[ShiftInterval] = []
    for team_code, player_id, shift in raw_shifts:
        if player_id in exclude_player_ids:
            continue
        try:
            period = int(shift["period"])
            start_remaining = parse_mmss_to_seconds(shift["start_time"])
            end_remaining = parse_mmss_to_seconds(shift["end_time"])
            length = parse_mmss_to_seconds(shift["length"])
        except (KeyError, ValueError, TypeError):
            print(
                "[wingdex-pipeline] WARNING: skipping malformed gameshifts shift "
                f"for player_id={player_id} ({fetched.source_endpoint}) -- row: {shift!r}"
            )
            continue
        if start_remaining is None or end_remaining is None or length is None:
            print(
                "[wingdex-pipeline] WARNING: skipping gameshifts shift with a blank "
                f"time field for player_id={player_id} ({fetched.source_endpoint}) -- "
                f"row: {shift!r}"
            )
            continue
        period_length = period_lengths.get(period, REGULATION_PERIOD_SECONDS)
        start_seconds = period_length - start_remaining
        end_seconds = period_length - end_remaining
        if end_seconds <= start_seconds:
            print(
                "[wingdex-pipeline] WARNING: skipping gameshifts shift with "
                f"non-positive duration after countdown conversion for "
                f"player_id={player_id} ({fetched.source_endpoint}) -- row: {shift!r}"
            )
            continue
        intervals.append(
            ShiftInterval(
                game_id=game_id,
                period=period,
                team=team_code,
                is_tracked_team=(team_code == tracked_team_code),
                player_id=player_id,
                jersey_number=None,
                start_seconds=start_seconds,
                end_seconds=end_seconds,
                duration_seconds=end_seconds - start_seconds,
            )
        )
    return intervals


def merge_shifts_into_game_document(
    doc: dict[str, Any],
    shift_totals: dict[int, SkaterShiftSummary] | None,
    *,
    source_endpoint: str | None,
    raw_response_hash: str | None,
) -> dict[str, Any]:
    """Apply a (possibly None, meaning "unavailable") gameshifts result
    to an already-built, already-written game document dict (NOT the
    `GamePlayerStatsDocument` dataclass -- this operates on the plain
    dict a document round-trips to/from disk as, so it works uniformly
    whether the document was just built this run or is being backfilled
    from an earlier run that predates this feature -- see ingest.py's
    `enrich_pwhl_games_with_shifts`).

    `shift_totals=None` means the fetch/parse for this game failed or
    was never attempted -- every skater's toi_seconds/shifts is left
    (or reset to) None, and `skater_toi_available` is False. A skater
    present in the lineup but absent from a OTHERWISE-successful shifts
    response (a real possibility this function has to tolerate, even if
    unobserved so far -- defensive, not assumed) is handled the same
    way at the per-player level: None, not a guess, while the game-level
    flag still says the FETCH itself succeeded.

    Returns a new dict; `doc` itself is never mutated (same convention
    migrations.py already uses for in-place document transforms).
    """
    available = shift_totals is not None
    new_skaters = []
    for row in doc["skaters"]:
        row = dict(row)
        if available:
            summary = shift_totals.get(row["player_id"])
            row["toi_seconds"] = summary.toi_seconds if summary is not None else None
            row["shifts"] = summary.shifts if summary is not None else None
        else:
            row["toi_seconds"] = None
            row["shifts"] = None
        new_skaters.append(row)

    return {
        **doc,
        "skaters": new_skaters,
        "skater_toi_available": available,
        "skater_toi_source_endpoint": source_endpoint if available else None,
        "skater_toi_raw_response_hash": raw_response_hash if available else None,
    }


# Position codes observed in the league skater-stats endpoint that this
# league's config/leagues.json position_groups genuinely cannot classify
# -- confirmed live (docs/DATA-SOURCES.md 2.9.3): exactly one row
# league-wide was tagged bare "F" (ambiguous handedness, no LW/RW/C
# split given). Skipped (with a loud, visible warning), not a fatal
# error for the WHOLE league pull -- a single ambiguous bench player
# elsewhere in the league should never block every other player's
# ranking. This is deliberately narrow: an NHL row with an unmapped
# position code still fails closed (see league_config.position_group_for),
# since that pipeline has never observed this kind of row.
def _skater_peer_position_group_or_none(position: str) -> str | None:
    try:
        return position_group_for(LEAGUE, position)
    except UnknownPositionCodeError:
        return None
