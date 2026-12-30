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
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from wingdex_pipeline.http import RateLimitedSession
from wingdex_pipeline.league_config import UnknownPositionCodeError, position_group_for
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


def build_play_by_play_url(game_id: int) -> str:
    """Phase 1 (PWHL shot events, 2026-12-23, docs/DATA-SOURCES.md 2.13):
    `pxpverbose` -- already used read-only in earlier probes (2.5/2.9/
    2.11.2/2.12) for shot x/y and net-placement checks, never wired
    into the ingestion pipeline until now. One call per finished game,
    same idempotency contract as `gamesummary`/`gameshifts`.
    """
    return _build_url({"feed": "gc", "tab": "pxpverbose", "game_id": str(game_id)})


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


def build_player_profile_url(player_id: str) -> str:
    return _build_url({"feed": "modulekit", "view": "player", "category": "profile", "player_id": player_id})


def build_scorebar_url(*, days_back: int, days_ahead: int) -> str:
    """Team-data task (2026-12-30): no dedicated PWHL standings view was
    found live (3 guesses against this feed all failed to return usable
    data -- `statviewfeed&view=standings` is an invalid view entirely;
    `modulekit&view=statviewtype&type=standings` returns an empty list;
    `modulekit&view=standings` is a recognized view but returns a null
    `Standings` key for the current season -- see docs/DATA-SOURCES.md's
    team-data entry for the exact responses). Standings are derived
    instead from this already-confirmed-live league-wide schedule/
    results feed (docs/DATA-SOURCES.md 2.11.3): every row carries BOTH
    teams' real, CURRENT season record (wins/regulation losses/OT
    losses/shootout losses -- the SAME values repeated on every row a
    team appears in, confirmed live 2026-12-30, not a point-in-time
    snapshot as of that specific game) and, for a completed game, real
    final scores -- enough to derive the full league standings table
    (GP/W/L/OTL/SOL/PTS/GF/GA/diff/rank) plus a team's own recent
    results and upcoming schedule, all from one call.
    """
    return _build_url(
        {
            "feed": "modulekit",
            "view": "scorebar",
            "numberofdaysback": str(days_back),
            "numberofdaysahead": str(days_ahead),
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


FINISHED_SCOREBAR_STATUS = "4"


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


_REGULATION_STATUS = "Final"
_SHOOTOUT_STATUS = "Final SO"


def pwhl_game_finish_type(row: dict[str, Any]) -> str | None:
    """Classify a finished scorebar row's finish type from its own
    `GameStatusStringLong` field -- the only field this feed carries
    that actually says how a game ended. Real observed values (season
    11, 2026-12-30 re-check): "Final" (regulation), "Final SO"
    (shootout), "Final 1st OT"/"Final 2nd OT"/"Final 3rd OT" (overtime,
    multi-OT games really do occur). Returns `None` when the string is
    missing or matches none of these -- the caller must then exclude
    that one game from standings math rather than guess (see
    `parse_pwhl_standings`'s own docstring: this is the fail-closed path
    the owner's points-rule bug report explicitly asked for, replacing
    the old "mark the N most recent losses as OTL" inference, which is
    now removed entirely).
    """
    status = row.get("GameStatusStringLong")
    if not isinstance(status, str):
        return None
    if status == _REGULATION_STATUS:
        return "regulation"
    if status == _SHOOTOUT_STATUS:
        return "shootout"
    if status.startswith(_REGULATION_STATUS) and "OT" in status:
        return "overtime"
    return None


class _GameOutcome:
    __slots__ = ("date", "finish", "is_win", "team_goals", "opp_goals", "is_home")

    def __init__(
        self,
        *,
        date: str,
        finish: str,
        is_win: bool,
        team_goals: int,
        opp_goals: int,
        is_home: bool,
    ):
        self.date = date
        self.finish = finish
        self.is_win = is_win
        self.team_goals = team_goals
        self.opp_goals = opp_goals
        self.is_home = is_home


def _pwhl_team_game_outcome(row: dict[str, Any], code: str) -> _GameOutcome | None:
    """One team's own result in a single finished scorebar row, or
    `None` if the finish type can't be determined (see
    `pwhl_game_finish_type`) -- the win/loss itself is always knowable
    from the score alone, but whether a LOSS was regulation or extra-time
    depends on the finish type, so an undeterminable game is excluded
    uniformly rather than guessed at either outcome.
    """
    finish = pwhl_game_finish_type(row)
    if finish is None:
        return None
    is_home = row["HomeCode"] == code
    team_goals = _int(row["HomeGoals"]) if is_home else _int(row["VisitorGoals"])
    opp_goals = _int(row["VisitorGoals"]) if is_home else _int(row["HomeGoals"])
    return _GameOutcome(
        date=row["Date"],
        finish=finish,
        is_win=team_goals > opp_goals,
        team_goals=team_goals,
        opp_goals=opp_goals,
        is_home=is_home,
    )


def _assign_ranks_with_ties(
    rows: list[dict[str, Any]],
    *,
    key: Any,
    rank_field: str,
    conference_name: str | None = None,
) -> None:
    """Competition ranking (1, 1, 3, 4, ...): rows sharing an identical
    tiebreak key get the SAME rank value and a visible `tie_note` --
    the league's own tiebreak order (points, then points %, then
    regulation wins, then regulation-plus-overtime wins) is the most
    this derivation can compute from the scorebar feed alone; a tie
    surviving all four is marked, never arbitrarily broken by team code
    or any other guess (the owner's bug report's explicit "do NOT
    guess" instruction). Mutates each row's own `rank[rank_field]` in
    place.
    """
    ordered = sorted(rows, key=key)
    total = len(ordered)
    i = 0
    while i < total:
        j = i
        while j + 1 < total and key(ordered[j + 1]) == key(ordered[i]):
            j += 1
        group = ordered[i : j + 1]
        rank_value = i + 1
        tie_note = (
            f"Tied with {len(group) - 1} other team(s) on points, points %, regulation wins, and "
            "regulation-plus-overtime wins; further league tiebreakers are not computed here."
            if len(group) > 1
            else None
        )
        for row in group:
            row["rank"][rank_field] = {
                "value": rank_value,
                "of": total,
                "name": conference_name,
                "tie_note": tie_note,
            }
        i = j + 1


def parse_pwhl_standings(
    rows: list[dict[str, Any]],
    *,
    team: str,
    season_id: str,
    as_of_date: str | None = None,
) -> dict[str, Any]:
    """Build the full league standings table from the scorebar feed --
    team-data task (2026-12-30, see `build_scorebar_url`'s docstring for
    why), REBUILT from the ground up (2026-12-30 points-rule bug fix) to
    use the league's real 3-2-1-0 points system (regulation win 3,
    overtime-or-shootout win 2, overtime-or-shootout loss 1, regulation
    loss 0 -- confirmed against the PWHL's own published rulebook/
    beginners-guide text, not assumed) instead of the NHL's 2-1-0, and
    to derive every team's record from PER-GAME results rather than
    trusting this feed's own running cumulative win/loss totals (which
    don't split wins by how they were won at all, and whose OT-vs-
    shootout LOSS split can't be attributed to specific games -- the old
    code's "mark the N most recent losses as OTL" inference is gone).

    Each completed game's finish type (regulation/overtime/shootout)
    comes from its own `GameStatusStringLong` field via
    `pwhl_game_finish_type`. A game whose finish type can't be
    determined is EXCLUDED from every team's record entirely (never
    guessed either way) and reported in the returned `excluded_games`
    list, which the completeness check and the site can both surface.

    Win/loss categories tracked per team: RW (regulation win), OTW
    (overtime win), SOW (shootout win), RL (regulation loss). Losses in
    overtime or a shootout are folded into ONE combined `ot_losses`
    count (not split), since (a) the league's own public standings
    format displays one combined OTL number, and (b) no tiebreaker this
    function computes needs them split -- documented here as the
    deliberate resolution of that choice. Wins, by contrast, ARE tracked
    three ways internally (RW/OTW/SOW) because the league's own
    tiebreak order needs "regulation-plus-overtime wins" with shootout
    wins specifically EXCLUDED -- see `_assign_ranks_with_ties`. The
    persisted `ot_wins` field is OTW+SOW combined (matching the public
    "RW-OTW-OTL-RL" four-number record format), never split in the
    document itself.

    Points = 3*RW + 2*(OTW+SOW) + 1*OTL. Points % = points / (games
    played * 3) -- 3 being the maximum points available per game under
    this system (mirrors how points_pct is computed for the NHL's own
    2-point system elsewhere, just with this league's own per-game
    ceiling). Rank is computed by the league's own tiebreak order
    (points, then points %, then regulation wins, then regulation-plus-
    overtime wins); any tie surviving all four is marked with a visible
    `tie_note`, never arbitrarily broken.

    `as_of_date` (optional, "YYYY-MM-DD") restricts every computation to
    games on or before that date -- lets this function reproduce the
    standings as they stood at any past point in the season (used by
    this module's own tests to reproduce a real, independently-known
    historical snapshot). When omitted, every game in `rows` for this
    `season_id` is considered.
    """
    season_rows = [r for r in rows if r.get("SeasonID") == season_id]
    if not season_rows:
        raise ValueError(f"No scorebar rows found for season_id={season_id!r}")
    universe_rows = season_rows if as_of_date is None else [r for r in season_rows if r["Date"] <= as_of_date]

    team_names: dict[str, str] = {}
    team_conference: dict[str, str] = {}
    games_by_team: dict[str, list[dict[str, Any]]] = {}
    for row in season_rows:
        for side in ("Home", "Visitor"):
            code = row[f"{side}Code"]
            team_names[code] = row[f"{side}LongName"]
            team_conference[code] = row[f"{side}Division"] if side == "Home" else row["VisitingDivision"]
            games_by_team.setdefault(code, [])
    for row in universe_rows:
        for side in ("Home", "Visitor"):
            games_by_team[row[f"{side}Code"]].append(row)

    if team not in team_names:
        raise KeyError(f"Team {team!r} not found in scorebar response for season {season_id!r}")

    excluded_games: dict[int, dict[str, Any]] = {}  # game_id -> record, de-duped across both participants
    parsed_rows: list[dict[str, Any]] = []

    for code, name in team_names.items():
        completed = [g for g in games_by_team[code] if g.get("GameStatus") == FINISHED_SCOREBAR_STATUS]
        completed.sort(key=lambda g: g["Date"])

        rw = otw = sow = rl = otl = 0
        gf = ga = 0
        game_outcomes: list[str] = []  # chronological "W"/"L"/"OTL" -- OT and SO losses share one code here
        # too, same as the streak vocabulary NHL's own _STREAK_CODE_MAP already
        # collapses "O"/"SO" into one "OT" streak code -- never split for this purpose.
        home_split = {"wins": 0, "losses": 0, "ot_losses": 0}
        away_split = {"wins": 0, "losses": 0, "ot_losses": 0}

        for g in completed:
            outcome = _pwhl_team_game_outcome(g, code)
            if outcome is None:
                game_id = int(g["ID"])
                excluded_games.setdefault(
                    game_id,
                    {
                        "game_id": game_id,
                        "date": g["Date"],
                        "home": g["HomeCode"],
                        "away": g["VisitorCode"],
                        "reason": (
                            "finish type could not be determined from GameStatusStringLong="
                            f"{g.get('GameStatusStringLong')!r}"
                        ),
                    },
                )
                continue

            gf += outcome.team_goals
            ga += outcome.opp_goals
            split = home_split if outcome.is_home else away_split

            if outcome.is_win:
                if outcome.finish == "regulation":
                    rw += 1
                elif outcome.finish == "overtime":
                    otw += 1
                else:
                    sow += 1
                game_outcomes.append("W")
                split["wins"] += 1
            elif outcome.finish == "regulation":
                rl += 1
                game_outcomes.append("L")
                split["losses"] += 1
            else:
                otl += 1
                game_outcomes.append("OTL")
                split["ot_losses"] += 1

        ot_wins_combined = otw + sow
        wins_total = rw + ot_wins_combined
        games_played = wins_total + rl + otl
        points = rw * 3 + ot_wins_combined * 2 + otl
        points_pct = round(points / (games_played * 3), 4) if games_played else 0.0

        last10 = game_outcomes[-10:]
        last10_summary = {
            "wins": last10.count("W"),
            "losses": last10.count("L"),
            "ot_losses": last10.count("OTL"),
        }
        streak_code, streak_count = None, 0
        if game_outcomes:
            last = game_outcomes[-1]
            streak_code = "OT" if last == "OTL" else last
            for outcome_code in reversed(game_outcomes):
                this_code = "OT" if outcome_code == "OTL" else outcome_code
                if this_code != streak_code:
                    break
                streak_count += 1

        parsed_rows.append(
            {
                "team": code,
                "name": name,
                "is_tracked_team": code == team,
                "conference": team_conference[code],
                "division": None,
                "games_played": games_played,
                "wins": wins_total,
                "losses": rl,
                "ot_losses": otl,
                "shootout_losses": None,
                "ot_wins": ot_wins_combined,
                "points": points,
                "points_pct": points_pct,
                "regulation_wins": rw,
                "goals_for": gf,
                "goals_against": ga,
                "goal_differential": gf - ga,
                "last_10": last10_summary,
                "streak": {"code": streak_code, "count": streak_count},
                "home": home_split,
                "away": away_split,
                "rank": {"league": {"value": 0, "of": len(team_names), "name": None, "tie_note": None}},
                "_reg_plus_ot_wins": rw + otw,  # tiebreak-only; stripped before returning
            }
        )

    # League tiebreak order (re-confirmed against the PWHL's own
    # published points-system text, 2026-12-30): points desc, then
    # points % desc (equivalent to "fewer games played" among teams tied
    # on points), then regulation wins desc, then regulation-plus-
    # overtime wins desc -- shootout wins are explicitly EXCLUDED from
    # this last criterion even though a shootout win counts the same 2
    # points as an overtime win toward the points total above. See this
    # function's own docstring and `_assign_ranks_with_ties`.
    def _tiebreak_key(row: dict[str, Any]) -> tuple[int, float, int, int]:
        return (-row["points"], -row["points_pct"], -row["regulation_wins"], -row["_reg_plus_ot_wins"])

    _assign_ranks_with_ties(parsed_rows, key=_tiebreak_key, rank_field="league")

    by_conference: dict[str | None, list[dict[str, Any]]] = {}
    for row in parsed_rows:
        by_conference.setdefault(row["conference"], []).append(row)
    for conference_name, rows_in_conference in by_conference.items():
        _assign_ranks_with_ties(
            rows_in_conference, key=_tiebreak_key, rank_field="conference", conference_name=conference_name
        )

    for row in parsed_rows:
        del row["_reg_plus_ot_wins"]

    # _assign_ranks_with_ties mutates each row's own rank dict in place
    # but doesn't reorder parsed_rows itself (team-discovery order) --
    # the site (and every ordering-sensitive test) expects a standings
    # table actually IN rank order. Two teams sharing a rank (a real
    # tie) get a stable secondary sort by team code, since there's no
    # further criterion to break them by -- not meaningful rank
    # information, just deterministic output.
    parsed_rows.sort(key=lambda r: (r["rank"]["league"]["value"], r["team"]))

    completed_universe = [r for r in universe_rows if r.get("GameStatus") == FINISHED_SCOREBAR_STATUS]
    included_dates = [r["Date"] for r in completed_universe if int(r["ID"]) not in excluded_games]
    as_of = as_of_date if as_of_date is not None else (max(included_dates) if included_dates else "")

    team_row = next(r for r in parsed_rows if r["team"] == team)
    return {
        "team_record": team_row,
        "standings_table": {"scope": "league", "rows": parsed_rows},
        "excluded_games": sorted(excluded_games.values(), key=lambda g: g["date"]),
        "as_of": as_of,
    }


def build_pwhl_recent_results(
    rows: list[dict[str, Any]], *, team: str, season_id: str, limit: int = 10
) -> list[dict[str, Any]]:
    """This team's own last `limit` finished results, from the same
    scorebar rows `parse_pwhl_standings` reads -- zero additional live
    calls (team-data task, 2026-12-30). As of the 2026-12-30 points-rule
    fix, a loss's finish type is now determined per-game (via
    `pwhl_game_finish_type`) rather than always shown as a plain "L" --
    the old simplification this function used to document is gone. A
    game whose finish type can't be determined is excluded here too
    (consistent with `parse_pwhl_standings`' own exclusion), rather than
    guessing between "L" and "OTL" for it.
    """
    season_rows = [
        r
        for r in rows
        if r.get("SeasonID") == season_id
        and r.get("GameStatus") == FINISHED_SCOREBAR_STATUS
        and (r["HomeCode"] == team or r["VisitorCode"] == team)
    ]
    season_rows.sort(key=lambda r: r["Date"])
    out = []
    for g in season_rows:
        outcome = _pwhl_team_game_outcome(g, team)
        if outcome is None:
            continue
        opponent = g["VisitorCode"] if outcome.is_home else g["HomeCode"]
        if outcome.is_win:
            result = "W"
        elif outcome.finish == "regulation":
            result = "L"
        else:
            result = "OTL"
        out.append(
            {
                "game_id": int(g["ID"]),
                "date": g["Date"],
                "opponent": opponent,
                "home_away": "home" if outcome.is_home else "away",
                "team_score": outcome.team_goals,
                "opponent_score": outcome.opp_goals,
                "result": result,
            }
        )
    return out[-limit:]


def build_pwhl_upcoming_games(
    rows: list[dict[str, Any]], *, team: str, season_id: str, limit: int = 5
) -> list[dict[str, Any]]:
    season_rows = [
        r
        for r in rows
        if r.get("SeasonID") == season_id
        and r.get("GameStatus") != FINISHED_SCOREBAR_STATUS
        and (r["HomeCode"] == team or r["VisitorCode"] == team)
    ]
    season_rows.sort(key=lambda r: r["Date"])
    out = []
    for g in season_rows[:limit]:
        is_home = g["HomeCode"] == team
        opponent = g["VisitorCode"] if is_home else g["HomeCode"]
        out.append(
            {
                "game_id": int(g["ID"]),
                "date": g["Date"],
                "opponent": opponent,
                "home_away": "home" if is_home else "away",
            }
        )
    return out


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
class FetchedPlayByPlay:
    data: dict[str, Any]
    raw_bytes: bytes
    source_endpoint: str


@dataclass(frozen=True)
class FetchedPlayerProfile:
    """`?feed=modulekit&view=player&category=profile&player_id=<id>` --
    bio task (2026-12-23). `category=seasonstats` on this same
    `view=player` feed was already confirmed live (docs/DATA-SOURCES.md
    2.11.3) for career baselines; `category=bio` and `category=
    playercard` both 404'd with a "Statview category error" body
    (confirmed live 2026-12-23) -- `category=profile` is the one that
    actually returns bio data. See docs/DATA-SOURCES.md 2.16 for the
    full real shape observed (Cayla Barnes, player_id 196)."""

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


@dataclass(frozen=True)
class FetchedScorebar:
    """`?feed=modulekit&view=scorebar` -- team-data task (2026-12-30).
    See `build_scorebar_url`'s docstring for why this stands in for a
    dedicated standings endpoint that doesn't exist on this feed.
    """

    rows: list[dict[str, Any]]
    raw_bytes: bytes
    source_endpoint: str


class PWHLSource(Protocol):
    def get_seasons(self) -> list[dict[str, Any]]: ...
    def get_teams_by_season(self, season_id: str) -> list[dict[str, Any]]: ...
    def get_schedule(self, *, team_id: str, season_id: str) -> FetchedSeasonRows: ...
    def get_scorebar(self, *, days_back: int, days_ahead: int) -> FetchedScorebar: ...
    def get_game_summary(self, game_id: int) -> FetchedGameSummary: ...
    def get_game_shifts(self, game_id: int) -> FetchedGameShifts: ...
    def get_play_by_play(self, game_id: int) -> FetchedPlayByPlay: ...
    def get_skater_season_rows(self, season_id: str) -> FetchedSeasonRows: ...
    def get_goalie_season_rows(self, season_id: str) -> FetchedSeasonRows: ...
    def get_player_profile(self, player_id: str) -> FetchedPlayerProfile: ...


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

    def get_scorebar(self, *, days_back: int, days_ahead: int) -> FetchedScorebar:
        url = build_scorebar_url(days_back=days_back, days_ahead=days_ahead)
        text, raw_bytes = self._http.get_text_with_raw(url)
        payload = strip_jsonp(text)
        rows = payload["SiteKit"]["Scorebar"]
        return FetchedScorebar(rows=rows, raw_bytes=raw_bytes, source_endpoint=url)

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

    def get_play_by_play(self, game_id: int) -> FetchedPlayByPlay:
        url = build_play_by_play_url(game_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        data = strip_jsonp(text)
        return FetchedPlayByPlay(data=data, raw_bytes=raw_bytes, source_endpoint=url)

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

    def get_player_profile(self, player_id: str) -> FetchedPlayerProfile:
        url = build_player_profile_url(player_id)
        text, raw_bytes = self._http.get_text_with_raw(url)
        data = strip_jsonp(text)
        return FetchedPlayerProfile(data=data, raw_bytes=raw_bytes, source_endpoint=url)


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

    def get_scorebar(self, *, days_back: int, days_ahead: int) -> FetchedScorebar:
        path = self._dir / "scorebar.json"
        raw_bytes = path.read_bytes()
        payload = json.loads(raw_bytes)
        rows = payload["SiteKit"]["Scorebar"]
        return FetchedScorebar(
            rows=rows, raw_bytes=raw_bytes, source_endpoint=build_scorebar_url(days_back=0, days_ahead=0)
        )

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

    def get_play_by_play(self, game_id: int) -> FetchedPlayByPlay:
        path = self._dir / f"pxpverbose_{game_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        return FetchedPlayByPlay(
            data=data, raw_bytes=raw_bytes, source_endpoint=build_play_by_play_url(game_id)
        )

    def get_skater_season_rows(self, season_id: str) -> FetchedSeasonRows:
        return self._load_rows("skaters_season.json", build_skater_season_url(season_id))

    def get_goalie_season_rows(self, season_id: str) -> FetchedSeasonRows:
        return self._load_rows("goalies_season.json", build_goalie_season_url(season_id))

    def get_player_profile(self, player_id: str) -> FetchedPlayerProfile:
        path = self._dir / f"profile_{player_id}.json"
        raw_bytes = path.read_bytes()
        data = json.loads(raw_bytes)
        return FetchedPlayerProfile(
            data=data, raw_bytes=raw_bytes, source_endpoint=build_player_profile_url(player_id)
        )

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


_HEIGHT_FEET_INCHES_RE = re.compile(r"^(\d+)'\s*(\d+)\"?$")


def _parse_height_to_inches(height: Any) -> int | None:
    """`"5'2\""` (feet-inches, the real `profile` bio shape -- see
    docs/DATA-SOURCES.md 2.16) -> 62. Never a pure-inches int the way
    NHL's `heightInInches` already is -- this parses the string
    ourselves rather than assuming a numeric field exists. `None` for
    anything that doesn't match (missing, empty, or an unexpected
    shape) -- a nullable bio field left unresolved is honest; a wrong
    guess at parsing it would not be.
    """
    if not isinstance(height, str):
        return None
    match = _HEIGHT_FEET_INCHES_RE.match(height.strip())
    if not match:
        return None
    feet, inches = int(match.group(1)), int(match.group(2))
    return feet * 12 + inches


def _parse_weight_lb(weight: Any) -> int | None:
    """Confirmed live 2026-12-23 (Cayla Barnes, player_id 196): the
    `profile` feed's own `weight` field is the literal string `"0"`
    when a player's weight isn't on file -- a real sentinel for "not
    recorded," not an actual 0lb weight, so it's treated as null here
    rather than published as a nonsense number.
    """
    if weight in (None, "", "0", 0):
        return None
    try:
        return int(weight)
    except (TypeError, ValueError):
        return None


def parse_profile_bio(fetched: FetchedPlayerProfile) -> BioFields:
    """`category=profile`'s `Player` object splits handedness into two
    separate fields -- `shoots` (skaters) and `catches` (goalies) --
    unlike NHL's one shared `shootsCatches`; exactly one of the two is
    ever non-empty for a given player (confirmed live 2026-12-23), so
    this picks whichever one is set."""
    player = fetched.data.get("SiteKit", {}).get("Player") or {}
    shoots = player.get("shoots") or None
    catches = player.get("catches") or None
    return BioFields(
        height_in=_parse_height_to_inches(player.get("height")),
        weight_lb=_parse_weight_lb(player.get("weight")),
        shoots_catches=shoots or catches,
    )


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
        raise ValueError(f"Unexpected gameshifts envelope shape: {fetched.data!r}") from exc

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


# --- Shot events (Phase 1, PWHL shot-event task, 2026-12-23) -------

# Confirmed live across all 3 of Detroit's finished games this season
# (docs/DATA-SOURCES.md 2.13): every goal is represented TWICE in
# `pxpverbose` -- once as a `shot` event (quality 5 "Quality goal" or 6
# "Non quality goal"), carrying the same shooter/location/time as any
# other shot, and once more as a separate `goal` event carrying
# scorer/assist/plus-minus detail. The `shot` event is NOT a duplicate
# to discard -- it IS the shot attempt; the `goal` event is the
# duplicate (an informational companion record, never counted as a
# second attempt). This pipeline therefore builds every `ShotEvent`
# from `shot`/`blocked_shot` events only, and reads `goal` events
# SEPARATELY (see `extract_goal_scorer_checks`), purely for the
# scorer-on-ice alignment check -- never for shot counting, to avoid
# double-counting every goal.
GOAL_QUALITY_CODES = {"5", "6"}

# Confirmed live, same 3 games: quality values on a `shot` event are
# ALWAYS one of "1" (Quality on net), "2" (Non quality on net), "5", or
# "6" above -- never a code meaning "missed the net" (there is no such
# code; the feed has no missed-shot event type at all, see module
# docstring/docs/DATA-SOURCES.md 2.5/2.9.1/2.11.2 -- Corsi-style
# "attempts" are a proxy here, excluding misses, same situation NHL's
# own docs already flag for this feed's play-by-play generally).
_SHOT_EVENT_TYPES = ("shot", "blocked_shot")


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)


def _shooter_relative_strength_state(
    tracked_relative_state: str | None, *, shooter_is_tracked_team: bool
) -> str:
    """`tracked_relative_state` ("ev"/"pp"/"pk"/None) is always from the
    TRACKED team's own perspective (metrics.deployment.StrengthSegment's
    convention) -- flip it to the SHOOTER's own perspective, matching
    NHL's `_strength_state` convention (sources/nhl.py): "pp" always
    means the SHOOTER's team has the on-ice advantage, regardless of
    which team that is. `None` (dead time, or no shift data at all for
    this game) maps to "other", never a guess.
    """
    if tracked_relative_state is None:
        return "other"
    if tracked_relative_state == "ev":
        return "ev"
    if shooter_is_tracked_team:
        return tracked_relative_state
    return "pk" if tracked_relative_state == "pp" else "pp"


STATUS_ORIENTED = "oriented"
STATUS_UNORIENTED = "unoriented"

# PROPOSED, not owner-locked (orientation-derivation task, 2026-12-23,
# docs/DATA-SOURCES.md 2.14) -- see derive_period_orientations' own
# docstring for what these gate.
MIN_SHOTS_FOR_MEDIAN_CROSSCHECK = 3
CENTER_MARGIN_UNITS = 20


@dataclass(frozen=True)
class PeriodOrientation:
    """One (game, period)'s derived attacking-direction result --
    see `derive_period_orientations`'s docstring for the algorithm.
    `attacking_side_by_team` maps a raw `team_id` string to `+1` (this
    team attacks toward HIGH x, i.e. needs no flip -- the convention
    `config/leagues.json`'s PWHL `shot_zones.zones` map already
    assumes) or `-1` (attacks toward LOW x -- needs a 180-degree
    mirror about rink center to normalize). Empty when `status` is
    `STATUS_UNORIENTED`.
    """

    status: str
    reason: str | None
    attacking_side_by_team: dict[str, int]


def _side(x: float, center: float, margin: float = 0.0) -> int | None:
    """+1 if x is clearly on the high side of center, -1 if clearly on
    the low side, None if within `margin` of center (inconclusive --
    never treated as evidence either way)."""
    delta = x - center
    if abs(delta) <= margin:
        return None
    return 1 if delta > 0 else -1


def _team_goal_anchor_side(goal_xs: list[float], *, center: float) -> tuple[int | None, str | None]:
    """A team's own goal(s) in one period anchor its attacking side --
    see module docstring point 1. Every one of the team's OWN goals
    that period must land on the same side of center; if they don't,
    this team's goal evidence is internally inconsistent and unusable
    as an anchor (`None`, with a reason), rather than picking one
    arbitrarily."""
    if not goal_xs:
        return None, None
    sides = {_side(x, center) for x in goal_xs}
    sides.discard(None)
    if len(sides) != 1:
        return None, "conflicting_goal_evidence_same_team"
    return next(iter(sides)), None


def derive_period_orientations(
    shots_by_period_team: dict[int, dict[str, list[tuple[float, float, str]]]],
    *,
    rink_center_x: float,
    rink_center_y: float,
    center_margin_units: float = CENTER_MARGIN_UNITS,
    min_shots_for_median: int = MIN_SHOTS_FOR_MEDIAN_CROSSCHECK,
) -> dict[int, PeriodOrientation]:
    """Derive each period's attacking direction, per team, from the
    period's own shot events only -- no fixed alternating-period rule
    (docs/DATA-SOURCES.md 2.12.3 already confirmed PWHL doesn't follow
    one), and never from a different game or a season-wide guess.

    `shots_by_period_team[period][team_id]` is a list of `(x, y,
    outcome)` for every `shot`/`blocked_shot` event that team took in
    that period (outcome in `"goal"/"save"/"block"`) -- a goal is
    counted here too (it's also a `shot` event, see GOAL_QUALITY_CODES'
    docstring), since a goal's own location anchors its scoring team's
    attacking side.

    **Signals, strongest first, exactly per the task this was built
    under:**

    1. **Goal anchor.** A team's own goal(s) this period must agree on
       one side of rink center (`_team_goal_anchor_side`) to be usable.
    2. **Mutual constraint.** The two teams always attack opposite ends
       in a period. If BOTH teams have an independent goal anchor, they
       must disagree (opposite sides) -- if they agree, that's a
       physical impossibility (both can't attack the same end), and the
       period is UNORIENTED, not silently resolved one way. If only ONE
       team has an anchor, the other's side is INFERRED as its negation.
       If NEITHER team scored, there's no anchor at all -- deliberately
       NOT falling back to medians alone as the PRIMARY signal (a
       weaker, standalone-unreliable signal per 2.12.3's own finding).
    3. **Median cross-check.** For each team with at least
       `min_shots_for_median` shots this period whose median x sits
       outside `center_margin_units` of rink center, its median's side
       must agree with its (own-or-inferred) attacking side. A real
       disagreement -- even when a human might reason about WHY one
       signal is probably right (see 2.12.3/2.14's game-386 example) --
       marks the whole period UNORIENTED: this function never guesses
       which of two disagreeing signals to trust.

    A period with other than exactly two distinct team ids in it (a
    defensive, likely-unreachable case against this feed) is also
    UNORIENTED, reason `"not_exactly_two_teams"`.
    """
    results: dict[int, PeriodOrientation] = {}
    for period, team_shots in shots_by_period_team.items():
        team_ids = sorted(team_shots)
        if len(team_ids) != 2:
            results[period] = PeriodOrientation(STATUS_UNORIENTED, "not_exactly_two_teams", {})
            continue
        team_a, team_b = team_ids

        goal_xs = {
            tid: [x for x, _y, outcome in rows if outcome == "goal"] for tid, rows in team_shots.items()
        }
        anchor_side: dict[str, int | None] = {}
        anchor_reason: str | None = None
        for tid in team_ids:
            side, reason = _team_goal_anchor_side(goal_xs[tid], center=rink_center_x)
            anchor_side[tid] = side
            anchor_reason = anchor_reason or reason
        if anchor_reason is not None:
            results[period] = PeriodOrientation(STATUS_UNORIENTED, anchor_reason, {})
            continue

        side_a, side_b = anchor_side[team_a], anchor_side[team_b]
        if side_a is not None and side_b is not None:
            if side_a == side_b:
                results[period] = PeriodOrientation(
                    STATUS_UNORIENTED, "both_teams_goal_evidence_same_side", {}
                )
                continue
            attacking_side = {team_a: side_a, team_b: side_b}
        elif side_a is not None:
            attacking_side = {team_a: side_a, team_b: -side_a}
        elif side_b is not None:
            attacking_side = {team_a: -side_b, team_b: side_b}
        else:
            results[period] = PeriodOrientation(STATUS_UNORIENTED, "no_goal_evidence_this_period", {})
            continue

        contradicted = False
        for tid in team_ids:
            xs = [x for x, _y, _outcome in team_shots[tid]]
            if len(xs) < min_shots_for_median:
                continue
            median_side = _side(statistics.median(xs), rink_center_x, margin=center_margin_units)
            if median_side is not None and median_side != attacking_side[tid]:
                contradicted = True
                break
        if contradicted:
            results[period] = PeriodOrientation(STATUS_UNORIENTED, "shot_median_contradicts_orientation", {})
            continue

        results[period] = PeriodOrientation(STATUS_ORIENTED, None, attacking_side)
    return results


def _normalize_pwhl_shot_coords(
    x: float, y: float, *, attacking_side: int, rink_center_x: float, rink_center_y: float
) -> tuple[float, float]:
    """Mirror (x, y) about rink center when this team attacks the LOW
    side, so every shooter's team ends up attacking HIGH x -- a
    convention internal to this module (the feed's own raw units,
    center near the high end of the raw 0-570 coordinate range), fed
    into `_units_to_feet` below before anything zone-related touches
    it. Same 180-degree "mirror both axes" idea as NHL's
    `normalize_shot_coords`, just about this feed's own
    (rink_center_x, rink_center_y) instead of (0, 0)."""
    if attacking_side == 1:
        return x, y
    return 2 * rink_center_x - x, 2 * rink_center_y - y


def _units_to_feet(
    x_units: float,
    y_units: float,
    *,
    rink_center_x: float,
    rink_center_y: float,
    units_per_foot_x: float,
    units_per_foot_y: float,
) -> tuple[float, float]:
    """Converts a post-mirror (attacking-HIGH-x) PWHL coordinate, in
    this feed's own raw units, into real feet centered on true center
    ice -- the SAME convention NHL's `x_norm`/`y_norm` already use
    (center ice (0,0), shooter's team always attacking +x), so one
    shared, gapless, feet-based zone map (`config/leagues.json`'s
    `shot_zones.zones`) now works for both leagues' shots unchanged
    (real-rink-graphic task, 2026-12-23, docs/DATA-SOURCES.md's own
    dated entry has the full derivation).

    **The two scale factors are not equally well-supported by real
    data.** `units_per_foot_x` (~2.854) comes from a tight least-
    squares fit through 4 independent anchor points derived from where
    real goals cluster (the goal line) plus this feed's own already-
    established rink-center/blue-line estimates -- residuals under
    0.1 ft at every anchor. `units_per_foot_y` (~3.5) has no equally
    strong anchor (no net-width or similar cross-check signal exists
    in this feed) -- it's fit from the empirical half-width of every
    real raw event coordinate (not just shots) across the games on
    file, which is a real but weaker form of evidence. **PROPOSED, not
    owner-locked, the y-axis figure explicitly more provisional than
    the x-axis one** -- both live in `config/leagues.json`'s
    `pwhl.shot_zones` block, never hardcoded here.
    """
    feet_x = (x_units - rink_center_x) / units_per_foot_x
    feet_y = (y_units - rink_center_y) / units_per_foot_y
    return feet_x, feet_y


def parse_play_by_play_shots(
    fetched: FetchedPlayByPlay,
    *,
    game_id: int,
    game_date: str,
    tracked_team_id: str,
    tracked_team_code: str,
    opponent_team_code: str,
    state_lookup: Callable[[int, int], str | None] | None,
    zones_config: dict[str, Any] | None = None,
) -> list[ShotEvent]:
    """Every shot attempt (save or goal, via `shot` events; block, via
    `blocked_shot` events) in a finished game, for BOTH teams -- same
    "fetch once regardless of which team ends up using it" shape as
    the NHL side's `parse_play_by_play_shots` (sources/nhl.py).

    **Orientation (2026-12-23, docs/DATA-SOURCES.md 2.14): derived per
    (game, period), not a fixed rule.** PWHL has no per-period
    attacking-direction field, and the fixed alternating-period rule
    NHL implicitly has (via `homeTeamDefendingSide`) was already
    confirmed NOT to hold here (2.12.3). This function makes two passes
    over the period's events: first collecting every shot's raw (x, y,
    outcome) grouped by (period, team), deriving each period's
    orientation via `derive_period_orientations`, then building the
    final `ShotEvent`s. A period whose evidence doesn't agree stays
    UNORIENTED -- those shots still carry their real raw `x`/`y` and
    count in every total, but `x_norm`/`y_norm`/`zone` stay `None`,
    same nullability contract as before this round (never a guess).
    `zones_config=None` (a caller that hasn't wired this up) keeps the
    old all-`None` behavior for every shot, not just unoriented ones.

    **Strength state is derived, not read from the feed** -- PWHL's
    play-by-play carries no strength-state field at all (unlike NHL's
    `situationCode`). `state_lookup(period, elapsed_seconds)` is a
    plain callable the caller (ingest.py) builds from this game's own
    already-ingested shift data via `metrics.deployment`'s
    strength-state sweep (`all_strength_segments` +
    `smooth_strength_segments`, the SAME smoothing already applied
    everywhere else strength state is read on this site) -- kept as a
    callable, not a direct `metrics` import, so this module has no
    dependency on the metrics layer. `state_lookup=None` (no shift data
    available for this game at all) makes every event's strength_state
    "other", never a guess.

    Team identity is resolved WITHOUT a separate teams-by-season call:
    every event's own `team_id` is compared against `tracked_team_id`
    (already known from this run's own team resolution) -- matches
    `tracked_team_code`; anything else is `opponent_team_code` (a game
    only ever has two teams in it). Avoids a second live call purely to
    re-derive a mapping this run already has.
    """
    events = fetched.data["GC"]["Pxpverbose"]

    # Pass 1: parse every shot/blocked_shot event's core fields once,
    # keeping them in a plain list (preserving feed order for the final
    # output) while also grouping (x, y, outcome) by (period, team_id)
    # for the orientation derivation below.
    parsed: list[dict[str, Any]] = []
    by_period_team: dict[int, dict[str, list[tuple[float, float, str]]]] = {}
    for ev in events:
        event_type = ev.get("event")
        if event_type not in _SHOT_EVENT_TYPES:
            continue
        try:
            period = int(ev["period_id"])
            elapsed_seconds = int(ev["s"])
            shooter_team_id = str(ev["team_id"])
            shooter_id = int(ev["player_id"])
        except (KeyError, TypeError, ValueError):
            print(
                "[wingdex-pipeline] WARNING: skipping malformed PWHL pxpverbose "
                f"{event_type!r} event for game {game_id} (missing/unparseable core "
                f"field) -- row: {ev!r}"
            )
            continue

        x, y = ev.get("x_location"), ev.get("y_location")
        if x is None or y is None:
            # Defensive only -- never observed missing on a real shot/block
            # event during probing, but a shot we can't locate is worth
            # skipping loudly-by-omission rather than guessing.
            continue
        x, y = float(x), float(y)

        if event_type == "blocked_shot":
            outcome = "block"
            blocker_id = _int_or_none(ev.get("blocker_player_id"))
        else:
            quality = str(ev["quality"]) if ev.get("quality") is not None else None
            outcome = "goal" if quality in GOAL_QUALITY_CODES else "save"
            blocker_id = None

        parsed.append(
            {
                "period": period,
                "elapsed_seconds": elapsed_seconds,
                "shooter_team_id": shooter_team_id,
                "shooter_id": shooter_id,
                "x": x,
                "y": y,
                "outcome": outcome,
                "blocker_id": blocker_id,
                "ev": ev,
            }
        )
        by_period_team.setdefault(period, {}).setdefault(shooter_team_id, []).append((x, y, outcome))

    orientations: dict[int, PeriodOrientation] = {}
    if zones_config is not None:
        orientations = derive_period_orientations(
            by_period_team,
            rink_center_x=zones_config["rink_center_x"],
            rink_center_y=zones_config["rink_center_y"],
        )

    # Pass 2: build the final ShotEvents, applying each one's period's
    # already-derived orientation (or None for every field, if this
    # period is unoriented or no zones_config was supplied at all).
    shots: list[ShotEvent] = []
    for row in parsed:
        period = row["period"]
        shooter_team_id = row["shooter_team_id"]
        shooter_is_tracked = shooter_team_id == str(tracked_team_id)
        shooter_team_code = tracked_team_code if shooter_is_tracked else opponent_team_code

        x_norm = y_norm = None
        zone = None
        orientation = orientations.get(period)
        if orientation is not None and orientation.status == STATUS_ORIENTED and zones_config is not None:
            attacking_side = orientation.attacking_side_by_team.get(shooter_team_id)
            if attacking_side is not None:
                x_mirrored, y_mirrored = _normalize_pwhl_shot_coords(
                    row["x"],
                    row["y"],
                    attacking_side=attacking_side,
                    rink_center_x=zones_config["rink_center_x"],
                    rink_center_y=zones_config["rink_center_y"],
                )
                x_norm, y_norm = _units_to_feet(
                    x_mirrored,
                    y_mirrored,
                    rink_center_x=zones_config["rink_center_x"],
                    rink_center_y=zones_config["rink_center_y"],
                    units_per_foot_x=zones_config["units_per_foot_x"],
                    units_per_foot_y=zones_config["units_per_foot_y"],
                )
                zone = zone_for(x_norm, y_norm, zones_config)

        tracked_state = state_lookup(period, row["elapsed_seconds"]) if state_lookup is not None else None
        strength_state = _shooter_relative_strength_state(
            tracked_state, shooter_is_tracked_team=shooter_is_tracked
        )
        ev = row["ev"]

        shots.append(
            ShotEvent(
                game_id=game_id,
                game_date=game_date,
                period=period,
                time_in_period=ev.get("time_formatted") or ev.get("time") or "0:00",
                shooter_id=row["shooter_id"],
                shooter_team=shooter_team_code,
                goalie_id=_int_or_none(ev.get("goalie_id")),
                blocker_id=row["blocker_id"],
                x=row["x"],
                y=row["y"],
                x_norm=x_norm,
                y_norm=y_norm,
                zone=zone,
                shot_type=ev.get("shot_type_description"),
                outcome=row["outcome"],
                strength_state=strength_state,
                shot_quality=ev.get("shot_quality_description"),
            )
        )
    return shots


@dataclass(frozen=True)
class GoalScorerCheck:
    """One goal's (period, elapsed_seconds, scorer_id) -- used only by
    ingest.py's scorer-on-ice alignment check (docs/DATA-SOURCES.md
    2.13), never for shot counting (see `GOAL_QUALITY_CODES`'s
    docstring above on why `goal` events are never turned into
    `ShotEvent`s themselves).
    """

    period: int
    elapsed_seconds: int
    scorer_id: int


def extract_goal_scorer_checks(fetched: FetchedPlayByPlay) -> list[GoalScorerCheck]:
    events = fetched.data["GC"]["Pxpverbose"]
    checks: list[GoalScorerCheck] = []
    for ev in events:
        if ev.get("event") != "goal":
            continue
        try:
            period = int(ev["period_id"])
            elapsed_seconds = int(ev["s"])
            scorer_id = int(ev["goal_player_id"])
        except (KeyError, TypeError, ValueError):
            continue
        checks.append(GoalScorerCheck(period=period, elapsed_seconds=elapsed_seconds, scorer_id=scorer_id))
    return checks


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
