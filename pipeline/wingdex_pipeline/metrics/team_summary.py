"""Builds data/<league>/<team>/team_summary.json: the home page's team
overview, replacing the hand-maintained data/lines.yml "projected lines"
page (owner-approved 2026-12-17 -- see docs/ROADMAP.md for the deferred
item this leaves behind, and docs/METRICS.md "Home page: team overview"
for the full writeup).

Two independent halves, both built entirely from data this pipeline
already has -- no new stat logic, no new thresholds:

- **Leaders**: top 5 (or fewer) skaters/goalies in each season-total
  category, read straight from the league-wide peer tables
  (peers.refresh_league_peers's output) that player_metrics.py already
  ranks against. Filtered to this team's current roster (every
  player_id with an already-written player doc -- see
  `_roster_player_ids`) and, for skaters, a games-played floor
  (config/leagues.json's team_summary.min_games_played_for_leaders) so a
  one-game call-up can't top a leaderboard. Goalies have NO games-played
  or shots-against floor at all (removed 2026-12-22, the early-read
  task): every goalie who has appeared shows, with his own
  `confidence_tier` badge (metrics/confidence.py) standing in for the
  floor this list used to enforce.

- **Form highlights**: heating_up/cooling_off/standout_season/down_year,
  read straight from each player doc's already-computed `headline_form`
  (metrics/player_metrics.py) -- literally the same badge already shown
  on a player's own page, just collected across the roster. No new
  tag, no new threshold: heating_up is exactly "headline_form.last10.tag
  == on_fire", cooling_off is "last10.tag == ice_cold", standout_season/
  down_year are the `season`-scope equivalents. Within a list, players
  are ordered by their headline stat's own SEASON percentile (an
  existing, already-computed number -- see `_form_sort_key`) as a simple
  stand-in for "how strong a read this is," strongest first; this is a
  deliberately simple choice, not a new statistical claim.

- **Active point streaks** (Phase A): top 5 skaters by CURRENT point
  streak length, floored at this league's `streak_form.show_streak_min_games`
  (config/leagues.json) -- a direct read of each player doc's already-
  computed `streaks.current_point_streak` (metrics/streaks.py), no new
  computation. Independent of `form.heating_up`: a player can be on a
  notable streak without it being long enough to also trip the
  streak-based "on fire" bar (`streak_form.on_fire_min_streak_games`, a
  materially higher threshold), and a streak-qualified "on fire" tag
  always implies a streak that clears BOTH bars (show is always <=
  on_fire).

- **Skater leader floor, scaled early in a season**: `config/leagues.json`'s
  `team_summary.min_games_played_for_leaders` is a floor sized for a
  roughly-full season (NHL: 10 of 82; PWHL: 4 of ~30) -- applied as-is
  early in a BRAND NEW season, it can exceed the number of games the
  team itself has played so far, so nobody at all can qualify even
  though every active player has played every game. `compute_and_write_
  team_summary` scales the floor down to `min(configured_floor,
  team_games_played)`, where `team_games_played` is this team's own
  ingested game count (`io_paths.games_dir`, the same per-game files
  `ingest_team_games` writes) -- NOT inferred from any player's own
  games-played, which can lag the team's schedule for a recent call-up
  or mid-season trade. NHL is unaffected in practice once a season is a
  few weeks old (configured floor stays the smaller number), which is
  the "NHL unchanged" the owner asked to confirm. `team_games_played` is
  also carried on the output document so the home page can show an
  honest "Based on N games" note next to the Leaders header.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wingdex_pipeline.inspect import load_all_players
from wingdex_pipeline.io_paths import games_dir, goalie_peers_path, skater_peers_path, team_summary_path
from wingdex_pipeline.league_config import (
    deployment_supported,
    line_effectiveness_supported,
    min_strength_segment_seconds,
    streak_form_config,
    team_summary_min_games_played,
)
from wingdex_pipeline.metrics.line_effectiveness import (
    STATUS_NOT_AVAILABLE_FOR_LEAGUE,
    compute_line_effectiveness,
)
from wingdex_pipeline.metrics.lines import compute_team_lines_and_deployment
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION

TOP_N = 5

# (list_key, headline_form scope, tag) -- the four form highlight lists,
# each a direct read of one (scope, tag) pair off headline_form. See
# module docstring: no new classification here, just a filter + sort
# over tags player_metrics.py already assigned.
FORM_LIST_SPECS: list[tuple[str, str, str]] = [
    ("heating_up", "last10", "on_fire"),
    ("cooling_off", "last10", "ice_cold"),
    ("standout_season", "season", "on_fire"),
    ("down_year", "season", "ice_cold"),
]


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")


def _team_games_played(league: str, team: str) -> int:
    """How many games this team has itself played (ingested) so far this
    season -- a plain count of `data/<league>/<team>/games/*.json`, the
    files `ingest_team_games` writes one per game. Deliberately counts
    the team's OWN ingested games, not any player's `games_played` (a
    recently-recalled skater or a goalie who's never started could both
    understate it): the question this answers is "how far along is the
    SEASON," not "how much has any one player played."
    """
    directory = games_dir(league, team)
    if not directory.exists():
        return 0
    return len(list(directory.glob("*.json")))


def _roster_player_ids(player_docs: list[dict[str, Any]]) -> set[int]:
    """Every player_id with an already-written player doc -- this IS the
    site's definition of "on the roster" (loadPlayers.ts reads the exact
    same directory), so filtering the league-wide peer tables down to
    this set guarantees every leader we list also has a page to link to.
    """
    return {p["player_id"] for p in player_docs}


def _skater_leaders(
    skater_rows: list[dict[str, Any]],
    *,
    roster_ids: set[int],
    value_field: str,
    min_games: int | None,
) -> list[dict[str, Any]]:
    qualifying = [
        r
        for r in skater_rows
        if r["player_id"] in roster_ids
        and r.get(value_field) is not None
        and (min_games is None or r.get("games_played", 0) >= min_games)
    ]
    qualifying.sort(key=lambda r: r[value_field], reverse=True)
    return [
        {
            "player_id": r["player_id"],
            "name": r["name"],
            "position": r["position"],
            "value": r[value_field],
            "games_played": r["games_played"],
        }
        for r in qualifying[:TOP_N]
    ]


def _ice_time_leaders(
    skater_rows: list[dict[str, Any]], *, roster_ids: set[int], min_games: int | None
) -> list[dict[str, Any]]:
    qualifying = [
        r
        for r in skater_rows
        if r["player_id"] in roster_ids
        and r.get("games_played", 0) > 0
        and (min_games is None or r.get("games_played", 0) >= min_games)
    ]
    entries = [
        {
            "player_id": r["player_id"],
            "name": r["name"],
            "position": r["position"],
            # Rounded to the nearest whole second -- the site formats
            # this as MM:SS, which has no use for sub-second precision.
            "value": round(r["toi_seconds"] / r["games_played"]),
            "games_played": r["games_played"],
        }
        for r in qualifying
    ]
    entries.sort(key=lambda e: e["value"], reverse=True)
    return entries[:TOP_N]


def _hits_leaders(
    skater_rows: list[dict[str, Any]], *, roster_ids: set[int], min_games: int | None
) -> list[dict[str, Any]]:
    qualifying = [
        r
        for r in skater_rows
        if r["player_id"] in roster_ids
        and r.get("hits") is not None
        and (min_games is None or r.get("games_played", 0) >= min_games)
    ]
    qualifying.sort(key=lambda r: r["hits"], reverse=True)
    return [
        {
            "player_id": r["player_id"],
            "name": r["name"],
            "position": r["position"],
            "value": r["hits"],
            "games_played": r["games_played"],
            "per_game": round(r["hits"] / r["games_played"], 2) if r["games_played"] > 0 else None,
        }
        for r in qualifying[:TOP_N]
    ]


def _save_pct_leaders(
    goalie_rows: list[dict[str, Any]],
    *,
    roster_ids: set[int],
    confidence_tier_by_player_id: dict[int, str],
) -> list[dict[str, Any]]:
    """Every goalie on the roster who has appeared (games_played >= 1)
    and has a save_pct value -- the old min_shots_against floor was
    REMOVED here (owner's early-read task, 2026-12-22): a one-relief-
    appearance goalie is now shown, not hidden, with his own
    `confidence_tier` (echoed from his already-computed player doc, see
    `build_player_document`'s `confidence.season.tier`) standing in for
    the floor this list used to enforce. Not capped at TOP_N -- an
    NHL/PWHL roster only ever carries 2-3 goalies, so there's nothing
    real to truncate. `confidence_tier_by_player_id` only has entries
    for goalies (not skaters) -- a goalie missing from it (shouldn't
    happen for anyone with a player doc) falls back to "insufficient",
    the conservative default.
    """
    qualifying = [
        r
        for r in goalie_rows
        if r["player_id"] in roster_ids
        and r.get("save_pct") is not None
        and r.get("games_played", 0) >= 1
    ]
    qualifying.sort(key=lambda r: r["save_pct"], reverse=True)
    return [
        {
            "player_id": r["player_id"],
            "name": r["name"],
            "position": "G",
            "value": r["save_pct"],
            "games_played": r["games_played"],
            "shots_against": r["shots_against"],
            "gaa": r.get("gaa"),
            "confidence_tier": confidence_tier_by_player_id.get(r["player_id"], "insufficient"),
        }
        for r in qualifying
    ]


def _headline_stat(player_doc: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in player_doc["stats"] if s["headline"]), None)


def _form_sort_key(player_doc: dict[str, Any]) -> float:
    """This player's headline stat's own SEASON percentile -- see module
    docstring for why this (an existing number) is used as a simple
    "how strong a read is this" ordering for a form list, rather than
    inventing a new composite score. Missing/None sorts last (treated as
    the weakest possible read) rather than raising, since a player can
    in principle have a last10 tag while his headline stat's season
    percentile is unranked (e.g. a goalie's headline is save_pct, always
    present when ranked, but defensive coding here costs nothing).
    """
    headline_stat = _headline_stat(player_doc)
    percentile = headline_stat.get("percentile") if headline_stat else None
    return percentile if percentile is not None else -1.0


def _form_entries(player_docs: list[dict[str, Any]], *, scope: str, tag: str) -> list[dict[str, Any]]:
    matching = []
    for doc in player_docs:
        headline_form = doc.get("headline_form")
        if headline_form is None:
            continue
        scoped = headline_form[scope]
        if scoped["tag"] != tag:
            continue
        matching.append(doc)
    # Strongest read first: "on_fire" lists want the highest season
    # percentile first, "ice_cold" lists want the lowest first -- same
    # _form_sort_key either way, just reversed for the hot tag.
    matching.sort(key=_form_sort_key, reverse=(tag == "on_fire"))
    return [
        {
            "player_id": doc["player_id"],
            "name": doc["name"],
            "position": doc["position"],
            "role": doc["role"],
            "scope": scope,
            "tag": tag,
            "stat_key": doc["headline_form"]["stat_key"],
            "stat_label": doc["headline_form"]["stat_label"],
            "basis": doc["headline_form"][scope].get("basis"),
            "streak_games": _streak_games_if_basis_includes_streak(doc, scope=scope, tag=tag),
        }
        for doc in matching
    ]


def _streak_games_if_basis_includes_streak(
    doc: dict[str, Any], *, scope: str, tag: str
) -> int | None:
    """Phase A, point streaks: the current point streak's length, ONLY
    for a last10/on_fire entry whose basis is 'streak' or 'both' (see
    metrics/form.py/streaks.py) -- None for every other scope/tag
    combination, since streaks are a last10-only, on_fire-only concept
    (basis is always None at season scope or for ice_cold). Lets the
    home page's heating_up list say why, the same way the player page's
    own "why" text does.
    """
    if scope != "last10" or tag != "on_fire":
        return None
    last10_basis = doc["headline_form"]["last10"].get("basis")
    if last10_basis not in ("streak", "both"):
        return None
    streaks = doc.get("streaks") or {}
    if streaks.get("status") != "ok":
        return None
    return streaks["current_point_streak"]["games"]


def _active_point_streaks(
    player_docs: list[dict[str, Any]], *, show_streak_min_games: int
) -> list[dict[str, Any]]:
    """Top 5 (or fewer) skaters by CURRENT point streak length, floored at
    `show_streak_min_games` (config/leagues.json's `streak_form` -- see
    metrics/streaks.py). A goalie's `streaks.status` is always
    `not_applicable` so he's filtered out here the same way a goalie is
    filtered out of every other skater-only leader list. Ties broken by
    name for a stable, deterministic order (no secondary ranking signal
    is implied by the tie-break).
    """
    qualifying = [
        doc
        for doc in player_docs
        if doc.get("streaks", {}).get("status") == "ok"
        and doc["streaks"]["current_point_streak"]["games"] >= show_streak_min_games
    ]
    qualifying.sort(
        key=lambda doc: (-doc["streaks"]["current_point_streak"]["games"], doc["name"])
    )
    return [
        {
            "player_id": doc["player_id"],
            "name": doc["name"],
            "position": doc["position"],
            "games": doc["streaks"]["current_point_streak"]["games"],
            "goals": doc["streaks"]["current_point_streak"]["goals"],
            "assists": doc["streaks"]["current_point_streak"]["assists"],
            "points": doc["streaks"]["current_point_streak"]["points"],
            "start_date": doc["streaks"]["current_point_streak"]["start_date"],
        }
        for doc in qualifying[:TOP_N]
    ]


def _lines_field(league: str, team: str) -> dict[str, Any]:
    """Phase 3 (linemates/lines): the home page's 'Lines' card -- see
    metrics/lines.py's module docstring for the underlying honesty
    contract (never every game played, never 'tonight's lines'
    unless the data really is that current). 'not_available_for_league'
    when this league's capabilities.deployment is false;
    'no_games_with_shift_data' when it's true but this team has zero
    games with shift data on disk yet (a brand-new season, or every
    game so far fell in a coverage gap); otherwise 'ok'.
    """
    if not deployment_supported(league):
        return {
            "status": "not_available_for_league",
            "season": None,
            "last_n": None,
            "window_games": 0,
            "latest_game_date": None,
        }
    result = compute_team_lines_and_deployment(
        league, team, min_strength_segment_seconds=min_strength_segment_seconds(league)
    )
    doc = result.team_lines_document
    if doc["season"]["games_with_shift_data"] == 0:
        return {
            "status": "no_games_with_shift_data",
            "season": doc["season"],
            "last_n": doc["last_n"],
            "window_games": doc["window_games"],
            "latest_game_date": doc["latest_game_date"],
        }
    return {
        "status": "ok",
        "season": doc["season"],
        "last_n": doc["last_n"],
        "window_games": doc["window_games"],
        "latest_game_date": doc["latest_game_date"],
    }


def _line_effectiveness_field(league: str, team: str) -> dict[str, Any]:
    """The home page's 'most/least effective line of the season' cards
    -- see metrics/line_effectiveness.py's module docstring for the
    full shot-attempt-share/shrinkage/style reasoning.
    `not_available_for_league` when capabilities.line_effectiveness is
    false (PWHL -- no shot-event data on disk at all); otherwise the
    function's own `status` (`ok` or `insufficient_shared_ice_time`)
    is returned as-is.
    """
    if not line_effectiveness_supported(league):
        return {
            "status": STATUS_NOT_AVAILABLE_FOR_LEAGUE,
            "games_with_shift_and_shot_data": 0,
            "games_played": 0,
            "since_date": None,
            "through_date": None,
            "min_shared_toi_minutes": 0,
            "baseline_attempts_for_per_60": None,
            "baseline_attempts_against_per_60": None,
            "baseline_attempt_share": None,
            "most_effective": None,
            "least_effective": None,
        }
    return compute_line_effectiveness(
        league, team, min_strength_segment_seconds=min_strength_segment_seconds(league)
    )


def build_team_summary_document(
    *,
    league: str,
    team: str,
    season: str,
    player_docs: list[dict[str, Any]],
    skater_peer_doc: dict[str, Any],
    goalie_peer_doc: dict[str, Any],
    min_games_played_for_leaders: int | None,
    show_streak_min_games: int,
    generated_at: str,
    data_source: str,
    team_games_played: int = 0,
    lines_field: dict[str, Any] | None = None,
    line_effectiveness_field: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if lines_field is None:
        lines_field = {
            "status": "not_available_for_league",
            "season": None,
            "last_n": None,
            "window_games": 0,
            "latest_game_date": None,
        }
    if line_effectiveness_field is None:
        line_effectiveness_field = {
            "status": STATUS_NOT_AVAILABLE_FOR_LEAGUE,
            "games_with_shift_and_shot_data": 0,
            "games_played": 0,
            "since_date": None,
            "through_date": None,
            "min_shared_toi_minutes": 0,
            "baseline_attempts_for_per_60": None,
            "baseline_attempts_against_per_60": None,
            "baseline_attempt_share": None,
            "most_effective": None,
            "least_effective": None,
        }
    roster_ids = _roster_player_ids(player_docs)
    skater_rows = skater_peer_doc["players"]
    goalie_rows = goalie_peer_doc["players"]
    confidence_tier_by_player_id = {
        doc["player_id"]: doc["confidence"]["season"]["tier"]
        for doc in player_docs
        if doc["role"] == "goalie"
    }

    leaders = {
        "points": _skater_leaders(
            skater_rows, roster_ids=roster_ids, value_field="points", min_games=min_games_played_for_leaders
        ),
        "goals": _skater_leaders(
            skater_rows, roster_ids=roster_ids, value_field="goals", min_games=min_games_played_for_leaders
        ),
        "assists": _skater_leaders(
            skater_rows, roster_ids=roster_ids, value_field="assists", min_games=min_games_played_for_leaders
        ),
        "ice_time": _ice_time_leaders(
            skater_rows, roster_ids=roster_ids, min_games=min_games_played_for_leaders
        ),
        "hits": _hits_leaders(
            skater_rows, roster_ids=roster_ids, min_games=min_games_played_for_leaders
        ),
        "save_pct": _save_pct_leaders(
            goalie_rows, roster_ids=roster_ids, confidence_tier_by_player_id=confidence_tier_by_player_id
        ),
    }

    form = {
        list_key: _form_entries(player_docs, scope=scope, tag=tag)
        for list_key, scope, tag in FORM_LIST_SPECS
    }

    active_point_streaks = _active_point_streaks(
        player_docs, show_streak_min_games=show_streak_min_games
    )

    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "team": team,
        "season": season,
        "data_source": data_source,
        "generated_at": generated_at,
        "min_games_played_for_leaders": min_games_played_for_leaders,
        "team_games_played": team_games_played,
        "leaders": leaders,
        "form": form,
        "active_point_streaks": active_point_streaks,
        "lines": lines_field,
        "line_effectiveness": line_effectiveness_field,
    }


def compute_and_write_team_summary(
    *, league: str = "nhl", team: str, season: str, generated_at: str, data_source: str
) -> dict[str, Any]:
    """`data_source` ("live" or "fixtures") is written verbatim, same
    convention as player_metrics.py's own `data_source` field -- see
    team_summary.schema.json. Not inferred from the player docs this
    reads back (even though they'd normally agree, having been written
    in the same run): an empty roster (no games ingested yet) would have
    no player doc to infer it from, and this stays simplest if every
    writer in a run is told explicitly, the same way cli.py already
    knows its own --source flag.

    Reads back the player docs and peer tables compute_and_write_player_metrics
    + refresh_league_peers already wrote this run, builds+validates the
    team summary document, and writes it. Deliberately a separate,
    cheap, read-from-disk step rather than threading extra return values
    through the earlier steps -- this is a small, free-tier pipeline, and
    keeping this step decoupled means it can be re-run or tested on its
    own against whatever's already on disk.

    The skater-leader games-played floor is scaled to
    `min(configured_floor, team_games_played)` -- see module docstring's
    "Skater leader floor, scaled early in a season" -- so a brand-new
    season's floor (sized for a roughly-full season) can't exceed the
    number of games the team has even played yet.
    """
    player_docs = load_all_players(league)
    skater_peer_doc = _read_json(skater_peers_path(league, season))
    goalie_peer_doc = _read_json(goalie_peers_path(league, season))
    team_games_played = _team_games_played(league, team)
    configured_floor = team_summary_min_games_played(league)
    effective_floor = min(configured_floor, team_games_played) if configured_floor is not None else None
    lines_field = _lines_field(league, team)
    line_effectiveness_field = _line_effectiveness_field(league, team)

    document = build_team_summary_document(
        league=league,
        team=team,
        season=season,
        player_docs=player_docs,
        skater_peer_doc=skater_peer_doc,
        goalie_peer_doc=goalie_peer_doc,
        min_games_played_for_leaders=effective_floor,
        show_streak_min_games=streak_form_config(league)["show_streak_min_games"],
        generated_at=generated_at,
        data_source=data_source,
        team_games_played=team_games_played,
        lines_field=lines_field,
        line_effectiveness_field=line_effectiveness_field,
    )
    validate_document(document, "team_summary.schema.json")
    _write_json(team_summary_path(league, team), document)
    return document
