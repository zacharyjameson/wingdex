"""Builds data/<league>/<team>/team_record.json: the team home page's
data -- full league standings (this team highlighted), league-wide team
vitals (GF/GP, PP%, PK%, etc.) where the league's own feed actually
supports them, and this team's own recent results + upcoming schedule.

Team-data task (2026-12-30). See docs/DATA-SOURCES.md's team-data entry
for the exact endpoints/shapes this reads, and
data/schema/team_record.schema.json for the document contract.

Separate document from team_summary.json (player-leader/form-highlight
data, built by metrics/team_summary.py) -- this one is entirely about
the TEAM's own results and league standing, no per-player data at all.
"""

from __future__ import annotations

import json
from typing import Any

from wingdex_pipeline.io_paths import team_record_path
from wingdex_pipeline.league_config import team_vitals_stats
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.sources.nhl import (
    FetchedStandings,
    FetchedTeamStats,
    build_recent_results,
    build_upcoming_games,
    parse_nhl_standings,
    parse_nhl_team_stats,
)
from wingdex_pipeline.sources.pwhl import (
    build_pwhl_recent_results,
    build_pwhl_upcoming_games,
    parse_pwhl_standings,
)


def _rank_within(values: dict[str, float], *, team: str, higher_is_better: bool) -> tuple[int, int]:
    """1-based rank of `team` among every key in `values`, best first.
    Ties keep the order `sorted` gives them (stable, by team code) --
    simple and deterministic; this isn't a stat shown with percentiles/
    confidence tiers elsewhere on the site, just a plain "Nth of M"."""
    ordered = sorted(values.items(), key=lambda kv: kv[1], reverse=higher_is_better)
    for i, (key, _value) in enumerate(ordered, start=1):
        if key == team:
            return i, len(ordered)
    raise KeyError(team)


def _build_nhl_team_vitals(team_stats_by_team: dict[str, dict[str, float]], *, team: str) -> dict[str, Any]:
    vitals_defs = team_vitals_stats("nhl")
    stats = []
    for stat_def in vitals_defs:
        key = stat_def["key"]
        values = {t: row[key] for t, row in team_stats_by_team.items() if key in row}
        if team not in values:
            continue
        value = values[team]
        rank_value, rank_of = _rank_within(values, team=team, higher_is_better=stat_def["higher_is_better"])
        stats.append(
            {
                "key": key,
                "label": stat_def["label"],
                "value": value,
                "higher_is_better": stat_def["higher_is_better"],
                "rank": {"value": rank_value, "of": rank_of, "name": None},
            }
        )
    return {"available": True, "unavailable_reason": None, "stats": stats}


def compute_team_record(
    *,
    league: str,
    team: str,
    season: str,
    generated_at: str,
    data_source: str,
    standings_fetch: FetchedStandings | None = None,
    team_stats_fetch: FetchedTeamStats | None = None,
    scorebar_rows: list[dict[str, Any]] | None = None,
    schedule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure builder -- takes already-fetched raw responses (never fetches
    anything itself) and returns the validated document dict. NHL needs
    `standings_fetch` + `team_stats_fetch` + `schedule` (the SAME
    club-schedule-season response `ingest_team_games` already fetched
    this run, reused here at zero extra live-call cost for recent/
    upcoming games). PWHL needs `scorebar_rows` only -- standings,
    recent results, AND upcoming games are all derived from that one
    feed (see sources/pwhl.py's build_scorebar_url docstring).
    """
    if league == "nhl":
        if standings_fetch is None or team_stats_fetch is None or schedule is None:
            raise ValueError("NHL team record needs standings_fetch, team_stats_fetch, and schedule")
        standings = parse_nhl_standings(standings_fetch, team=team)
        team_stats_by_team = parse_nhl_team_stats(team_stats_fetch)
        team_vitals = _build_nhl_team_vitals(team_stats_by_team, team=team)
        recent_results = build_recent_results(schedule, team)
        upcoming_games = build_upcoming_games(schedule, team)
        as_of = standings["as_of"]
        team_record_row = standings["team_record"]
        standings_table = standings["standings_table"]
        excluded_games: list[dict[str, Any]] = []  # NHL's standings come from the league's own
        # already-computed cumulative totals, never a per-game reconstruction -- nothing to exclude.
    elif league == "pwhl":
        if scorebar_rows is None:
            raise ValueError("PWHL team record needs scorebar_rows")
        standings = parse_pwhl_standings(scorebar_rows, team=team, season_id=season)
        team_vitals = {
            "available": False,
            "unavailable_reason": (
                "No team-level rate-stat endpoint (power play %, penalty kill %, shots for/against, "
                "faceoff %) was found live on the PWHL's public feed this round -- see "
                "docs/DATA-SOURCES.md's team-data entry."
            ),
            "stats": [],
        }
        recent_results = build_pwhl_recent_results(scorebar_rows, team=team, season_id=season)
        upcoming_games = build_pwhl_upcoming_games(scorebar_rows, team=team, season_id=season)
        # `as_of` and `excluded_games` both come straight from
        # parse_pwhl_standings now (2026-12-30 points-rule fix) -- this
        # used to independently take max(every row's own Date), which
        # silently included FUTURE scheduled games and so reported an
        # "as of" date months ahead of the real last-played game; that
        # bug is gone now that the same function doing the standings
        # math also owns what "as of" means for it.
        as_of = standings["as_of"]
        excluded_games = standings["excluded_games"]
        team_record_row = standings["team_record"]
        standings_table = standings["standings_table"]
    else:
        raise ValueError(f"Unknown league {league!r}")

    document = {
        "league": league,
        "team": team,
        "season": season,
        "generated_at": generated_at,
        "data_source": data_source,
        "as_of": as_of,
        "team_record": team_record_row,
        "standings_table": standings_table,
        "team_vitals": team_vitals,
        "recent_results": recent_results,
        "upcoming_games": upcoming_games,
        "excluded_games": excluded_games,
    }
    validate_document(document, "team_record.schema.json")
    return document


def compute_and_write_team_record(**kwargs: Any) -> dict[str, Any]:
    document = compute_team_record(**kwargs)
    path = team_record_path(kwargs["league"], kwargs["team"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")
    return document
