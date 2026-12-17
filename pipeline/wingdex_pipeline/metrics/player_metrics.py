"""Builds one validated JSON document per player: season value, percentile
within his position pool (or an honest "limited sample"/"unranked"
status instead of a rank), and a rolling-10-games-vs-season trend.

Two different "season" numbers are used on purpose, for two different
jobs -- see the Phase 1 README section on mid-season trades for the
real Kirby Dach case this is built around:

- **Ranking** uses the league-wide peer table's season value, which is
  a **full-season, all-teams** total (that's what the NHL's own stats
  API reports, and what Phase 1's peers.py already preserves as-is in
  `teamAbbrevs`/season totals). A traded player is ranked on his whole
  season, matching how the league itself aggregates him.
- **Trend** uses only this team's own per-game files, which are
  DET-only by construction (ingest_team_games only ever fetches one
  team's schedule/boxscores -- see ingest.py). So the rolling window and
  its "season" baseline are both **season-with-this-team**, not
  season-with-every-team, and are labeled accordingly
  (`multi_team_season` flag) so the site can show a "with Detroit" note
  rather than silently mixing two different scopes into one chart.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from wingdex_pipeline.io_paths import (
    games_dir,
    goalie_peers_path,
    player_doc_path,
    skater_peers_path,
)
from wingdex_pipeline.labels_config import form_label, headline_label, load_labels_config
from wingdex_pipeline.league_config import min_sample, stat_definitions
from wingdex_pipeline.metrics.career import classify_career_direction, ensure_career_baselines
from wingdex_pipeline.metrics.form import (
    SCOPE_LAST10,
    SCOPE_SEASON,
    FormResult,
    classify_last10_form,
    classify_season_form,
)
from wingdex_pipeline.metrics.percentiles import percentile_rank
from wingdex_pipeline.metrics.rates import (
    GOALIE_RATE_SPECS,
    SKATER_RATE_SPECS,
    RatioStatSpec,
    giveaway_takeaway_diff_sum,
    ratio_of_sums,
)
from wingdex_pipeline.metrics.style import build_skater_style, not_applicable_style
from wingdex_pipeline.metrics.trend import (
    ROLLING_WINDOW_GAMES,
    NoiseEstimate,
    classify_direction,
    rolling_window_noise_estimate,
)
from wingdex_pipeline.peers import now_iso
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION
from wingdex_pipeline.sources.nhl import NHLSource

# Phase 1's SkaterSeasonPeer model field is named `takeaway_giveaway_diff`
# (takeaways minus giveaways); config/leagues.json's stat key is
# `giveaway_takeaway_diff`. Rather than rename either (and risk churn in
# already-shipped Phase 1 code/schema), this mapping is the single place
# that reconciles the two names.
SKATER_STAT_KEY_TO_PEER_FIELD: dict[str, str] = {
    "points_per_60": "points_per_60",
    "shots_per_60": "shots_per_60",
    "hits_per_60": "hits_per_60",
    "blocked_shots_per_60": "blocked_shots_per_60",
    "giveaway_takeaway_diff": "takeaway_giveaway_diff",
}

MIN_SAMPLE_KEY_TO_PEER_FIELD: dict[str, str] = {
    "skater_toi_seconds": "toi_seconds",
    "goalie_shots_against": "shots_against",
}


@dataclass(frozen=True)
class PlayerMetricsResult:
    season: str
    skater_count: int
    goalie_count: int
    # Players whose career baseline fetch failed this run AND who have
    # no existing on-disk baseline to fall back on (see
    # metrics.career.ensure_career_baselines) -- non-empty does NOT mean
    # this run failed; every player doc below still got written. The CLI
    # surfaces this as a warning, not an error.
    career_fetch_failed_player_ids: list[int]


def load_team_game_documents(league: str, team: str) -> list[dict[str, Any]]:
    """Every ingested game document for this team, oldest first."""
    directory = games_dir(league, team)
    if not directory.exists():
        return []
    docs = []
    for path in sorted(directory.glob("*.json")):
        with path.open("r", encoding="utf-8") as f:
            docs.append(json.load(f))
    docs.sort(key=lambda d: (d["game_date"], d["game_id"]))
    return docs


def collect_player_game_rows(
    game_docs: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, list[dict[str, Any]]]]:
    """(skater_rows_by_player_id, goalie_rows_by_player_id). Each row is
    the original per-game stat dict plus `game_id`/`game_date`, and rows
    for a given player are in chronological order because `game_docs`
    already is (see `load_team_game_documents`).
    """
    skater_rows: dict[int, list[dict[str, Any]]] = {}
    goalie_rows: dict[int, list[dict[str, Any]]] = {}
    for doc in game_docs:
        for row in doc["skaters"]:
            annotated = {**row, "game_id": doc["game_id"], "game_date": doc["game_date"]}
            skater_rows.setdefault(row["player_id"], []).append(annotated)
        for row in doc["goalies"]:
            annotated = {**row, "game_id": doc["game_id"], "game_date": doc["game_date"]}
            goalie_rows.setdefault(row["player_id"], []).append(annotated)
    return skater_rows, goalie_rows


def _min_sample_key_for(stat_defs: list[dict[str, Any]]) -> str:
    keys = {sd["min_sample_key"] for sd in stat_defs}
    if len(keys) != 1:
        raise ValueError(
            f"expected exactly one min_sample_key across these stat definitions, got {keys}"
        )
    return keys.pop()


def build_pool(
    peer_players: list[dict[str, Any]],
    *,
    stat_field: str,
    min_sample_field: str | None,
    min_sample_value: int | None,
    position_group: str | None = None,
) -> list[float]:
    """Values of `stat_field` across `peer_players`, filtered to players
    who meet the minimum-sample threshold (and, for skaters, the right
    position_group). Players missing a value for this stat (e.g. not in
    the realtime report) are excluded -- you can't rank against an
    undefined number.
    """
    pool: list[float] = []
    for player in peer_players:
        if position_group is not None and player.get("position_group") != position_group:
            continue
        if min_sample_value is not None and min_sample_field is not None:
            if player.get(min_sample_field, 0) < min_sample_value:
                continue
        value = player.get(stat_field)
        if value is None:
            continue
        pool.append(value)
    return pool


def _with_toi_per_game(peer_players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Season-long peer rows, augmented with a derived `toi_per_game`
    field (`toi_seconds / games_played`) that style.py's "regular ice
    time" check needs but that isn't itself a ranked stat (no
    stat_definitions entry, no trend/career tracking) -- computed once
    here so `build_pool` (already generic) can build a real pool for it
    the same way it does for every ranked stat's pool.
    """
    augmented = []
    for p in peer_players:
        row = dict(p)
        games_played = p.get("games_played") or 0
        row["toi_per_game"] = p["toi_seconds"] / games_played if games_played > 0 else None
        augmented.append(row)
    return augmented


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")


def _build_stat_entry(
    stat_def: dict[str, Any],
    *,
    season_value: float | None,
    rolling_value: float | None,
    season_with_team_value: float | None,
    rolling_games_count: int,
    window_toi_seconds: int,
    meets_min_sample: bool,
    pool: list[float],
    rolling_noise: NoiseEstimate | None,
    season_noise: NoiseEstimate | None,
    spec: RatioStatSpec | None,
    career_doc: dict[str, Any] | None,
    career_fetch_failed: bool,
    labels_config: dict[str, Any],
) -> dict[str, Any]:
    key = stat_def["key"]
    rankable = stat_def["rankable"]
    # Every stat has a direction, even an unranked one (it's a property
    # of the stat itself, not of whether it's currently being ranked) --
    # config/leagues.json sets this explicitly for every stat_definition,
    # the fallback here is just defense in depth.
    higher_is_better = bool(stat_def.get("higher_is_better", True))

    percentile: float | None = None
    if not rankable:
        status = "unranked"
    elif not meets_min_sample:
        status = "limited_sample"
    elif season_value is None or not pool:
        status = "no_data"
    else:
        status = "ranked"
        raw_percentile = percentile_rank(season_value, pool)
        # percentile_rank always answers "what share of the pool is at or
        # below this value" -- correct as-is for a higher-is-better stat
        # (more points/60 = better = higher percentile), but backwards
        # for a lower-is-better one like GAA (fewer goals against =
        # better, so the LOWEST value should get the HIGHEST percentile).
        # Flipping is exact, not approximate: for a pool of size n,
        # "share with a strictly worse (higher) value, plus half of any
        # tied" is identically 100 - percentile_rank(value, pool) -- see
        # metrics/percentiles.py's mean-rank formula, where this falls
        # out of count(x>v) = n - count(x<v) - count(x==v).
        percentile = raw_percentile if higher_is_better else round(100.0 - raw_percentile, 1)

    trend_result = classify_direction(
        rolling_value,
        season_with_team_value,
        noise=rolling_noise,
        category=stat_def["category"],
        rolling_games_count=rolling_games_count,
    )

    last10_form: FormResult = classify_last10_form(
        category=stat_def["category"],
        stat_status=status,
        rolling_value=rolling_value,
        pool=pool,
        higher_is_better=higher_is_better,
        trend_result=trend_result,
        window_toi_seconds=window_toi_seconds,
    )

    career_result = classify_career_direction(
        category=stat_def["category"],
        stat_key=key,
        spec=spec,
        season_value=season_with_team_value,
        season_noise=season_noise,
        career_doc=career_doc,
        fetch_failed=career_fetch_failed,
    )
    career_baseline = (career_doc or {}).get("baselines", {}).get(key)

    season_form: FormResult = classify_season_form(
        category=stat_def["category"],
        stat_status=status,
        meets_min_sample=meets_min_sample,
        season_percentile=percentile,
        career_result=career_result,
    )

    return {
        "key": key,
        "label": stat_def["label"],
        "category": stat_def["category"],
        "headline": bool(stat_def.get("headline", False)),
        "caveat": stat_def.get("caveat"),
        "comparability": stat_def.get("comparability"),
        "higher_is_better": higher_is_better,
        "season_value": season_value,
        "status": status,
        "percentile": percentile,
        "trend": {
            "rolling_value": rolling_value,
            "season_with_team_value": season_with_team_value,
            "rolling_games_count": rolling_games_count,
            "status": trend_result.status,
            "direction": trend_result.direction,
            "direction_label": trend_result.direction_label,
        },
        "form": {
            "last10": {
                "status": last10_form.status,
                "tag": last10_form.tag,
                "label": form_label(last10_form.tag, labels_config, SCOPE_LAST10),
            },
            "season": {
                "status": season_form.status,
                "tag": season_form.tag,
                "label": form_label(season_form.tag, labels_config, SCOPE_SEASON),
            },
        },
        "career": {
            "status": career_result.status,
            "direction": career_result.direction,
            "direction_label": career_result.direction_label,
            "reason": career_result.reason,
            "career_value": career_baseline["value"] if career_baseline else None,
            "season_value_for_comparison": season_with_team_value,
            "prior_seasons_count": len(career_doc["prior_seasons_included"]) if career_doc else 0,
            "prior_games": career_doc.get("prior_games", 0) if career_doc else 0,
        },
    }


def _skater_stat_entry(
    stat_def: dict[str, Any],
    peer_row: dict[str, Any],
    rolling_games: list[dict[str, Any]],
    season_games: list[dict[str, Any]],
    *,
    window_toi_seconds: int,
    meets_min_sample: bool,
    pool: list[float],
    career_doc: dict[str, Any] | None,
    career_fetch_failed: bool,
    labels_config: dict[str, Any],
) -> dict[str, Any]:
    key = stat_def["key"]
    peer_field = SKATER_STAT_KEY_TO_PEER_FIELD[key]
    season_value = peer_row.get(peer_field)

    if key == "giveaway_takeaway_diff":
        rolling_value = giveaway_takeaway_diff_sum(rolling_games)
        season_with_team_value = giveaway_takeaway_diff_sum(season_games)
        # Never evaluated (category=puck_management is never in
        # DIRECTION_LABELS or CAREER_DIRECTION_LABELS), so no noise
        # estimate is needed -- there's no RatioStatSpec for a raw
        # differential anyway.
        spec = None
        rolling_noise = None
        season_noise = None
    else:
        spec = SKATER_RATE_SPECS[key]
        rolling_value = ratio_of_sums(rolling_games, spec)
        season_with_team_value = ratio_of_sums(season_games, spec)
        rolling_noise = rolling_window_noise_estimate(rolling_games, spec)
        season_noise = rolling_window_noise_estimate(season_games, spec)

    return _build_stat_entry(
        stat_def,
        season_value=season_value,
        rolling_value=rolling_value,
        season_with_team_value=season_with_team_value,
        rolling_games_count=len(rolling_games),
        window_toi_seconds=window_toi_seconds,
        meets_min_sample=meets_min_sample,
        pool=pool,
        rolling_noise=rolling_noise,
        season_noise=season_noise,
        spec=spec,
        career_doc=career_doc,
        career_fetch_failed=career_fetch_failed,
        labels_config=labels_config,
    )


def _goalie_stat_entry(
    stat_def: dict[str, Any],
    peer_row: dict[str, Any],
    rolling_games: list[dict[str, Any]],
    season_games: list[dict[str, Any]],
    *,
    window_toi_seconds: int,
    meets_min_sample: bool,
    pool: list[float],
    career_doc: dict[str, Any] | None,
    career_fetch_failed: bool,
    labels_config: dict[str, Any],
) -> dict[str, Any]:
    key = stat_def["key"]
    season_value = peer_row.get(key)
    spec = GOALIE_RATE_SPECS[key]
    rolling_value = ratio_of_sums(rolling_games, spec)
    season_with_team_value = ratio_of_sums(season_games, spec)
    rolling_noise = rolling_window_noise_estimate(rolling_games, spec)
    season_noise = rolling_window_noise_estimate(season_games, spec)

    return _build_stat_entry(
        stat_def,
        season_value=season_value,
        rolling_value=rolling_value,
        season_with_team_value=season_with_team_value,
        rolling_games_count=len(rolling_games),
        window_toi_seconds=window_toi_seconds,
        meets_min_sample=meets_min_sample,
        pool=pool,
        rolling_noise=rolling_noise,
        season_noise=season_noise,
        spec=spec,
        career_doc=career_doc,
        career_fetch_failed=career_fetch_failed,
        labels_config=labels_config,
    )


def build_player_document(
    *,
    league: str,
    season: str,
    role: str,
    player_id: int,
    peer_row: dict[str, Any],
    own_games: list[dict[str, Any]],
    stat_defs: list[dict[str, Any]],
    pools: dict[str, list[float]],
    min_sample_value: int | None,
    min_sample_field: str,
    generated_at: str,
    career_doc: dict[str, Any] | None = None,
    career_fetch_failed: bool = False,
    labels_config: dict[str, Any] | None = None,
    game_docs_by_id: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # Loaded from the real, committed config/labels.json by default --
    # same convention as stat_definitions(league) reading the real
    # config/leagues.json, so existing callers/tests don't need to pass
    # this explicitly. Only tests that want to assert on specific label
    # text (or avoid touching the filesystem) pass a fixture dict.
    labels_config = labels_config if labels_config is not None else load_labels_config()

    actual_sample = peer_row.get(min_sample_field, 0)
    meets_min_sample = min_sample_value is not None and actual_sample >= min_sample_value
    rolling_games = own_games[-ROLLING_WINDOW_GAMES:]
    window_toi_seconds = sum(g.get("toi_seconds") or 0 for g in rolling_games)
    multi_team_season = "," in peer_row["team"]

    if role == "skater":
        stats = [
            _skater_stat_entry(
                sd,
                peer_row,
                rolling_games,
                own_games,
                window_toi_seconds=window_toi_seconds,
                meets_min_sample=meets_min_sample,
                pool=pools.get(sd["key"], []),
                career_doc=career_doc,
                career_fetch_failed=career_fetch_failed,
                labels_config=labels_config,
            )
            for sd in stat_defs
        ]
        position = peer_row["position"]
        position_group = peer_row["position_group"]
        style = build_skater_style(
            peer_row=peer_row,
            pools=pools,
            rolling_games=rolling_games,
            meets_min_sample=meets_min_sample,
            player_id=player_id,
            game_docs_by_id=game_docs_by_id or {},
            labels_config=labels_config,
        )
    else:
        stats = [
            _goalie_stat_entry(
                sd,
                peer_row,
                rolling_games,
                own_games,
                window_toi_seconds=window_toi_seconds,
                meets_min_sample=meets_min_sample,
                pool=pools.get(sd["key"], []),
                career_doc=career_doc,
                career_fetch_failed=career_fetch_failed,
                labels_config=labels_config,
            )
            for sd in stat_defs
        ]
        position = "G"
        position_group = "goalie"
        style = not_applicable_style(labels_config)

    min_sample_key = _min_sample_key_for(stat_defs)

    # A single player-level tag per scope, not just a per-stat one --
    # proposed derivation (owner asked to see the choice before locking
    # it in): literally the `form` of whichever stat_def is this role's
    # designated headline stat (points_per_60 for skaters, save_pct for
    # goalies -- both now flagged `"headline": true` in
    # config/leagues.json), copied up to the top level for convenience
    # (e.g. a home-page badge), not recomputed. Every role in this
    # league config has exactly one headline stat, so this is never
    # ambiguous; stat_defs with no headline stat at all would leave this
    # None (defensive only -- doesn't happen for nhl today).
    headline_stat = next((s for s in stats if s["headline"]), None)
    headline_form = (
        {
            "stat_key": headline_stat["key"],
            "stat_label": headline_label(headline_stat["key"], labels_config),
            "last10": headline_stat["form"]["last10"],
            "season": headline_stat["form"]["season"],
        }
        if headline_stat is not None
        else None
    )

    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "season": season,
        "player_id": player_id,
        "name": peer_row["name"],
        "team": peer_row["team"],
        "position": position,
        "position_group": position_group,
        "role": role,
        "multi_team_season": multi_team_season,
        "games_played_season_all_teams": peer_row["games_played"],
        "games_played_with_team": len(own_games),
        "meets_min_sample": meets_min_sample,
        "min_sample": {
            "metric": min_sample_key,
            "threshold": min_sample_value,
            "actual": actual_sample,
        },
        "generated_at": generated_at,
        "stats": stats,
        "style": style,
        "headline_form": headline_form,
    }


def compute_and_write_player_metrics(
    *, source: NHLSource, league: str = "nhl", team: str, season: str
) -> PlayerMetricsResult:
    all_stat_defs = stat_definitions(league)
    skater_stat_defs = [
        sd for sd in all_stat_defs if sd["applies_to"] in ("forward_defense", "forward", "defense")
    ]
    goalie_stat_defs = [sd for sd in all_stat_defs if sd["applies_to"] == "goalie"]

    samples = min_sample(league)

    game_docs = load_team_game_documents(league, team)
    skater_rows, goalie_rows = collect_player_game_rows(game_docs)
    # Keyed by game_id so style.py can pull "every OTHER DET skater's
    # row in this exact game" for the relative plus/minus check, for
    # whatever set of game_ids happen to fall in a given player's own
    # rolling window (which can differ player to player -- a healthy
    # scratch or an injury means his own last-10 isn't the same 10
    # calendar games as a teammate's).
    game_docs_by_id = {doc["game_id"]: doc for doc in game_docs}

    skater_peer_doc = _read_json(skater_peers_path(league, season))
    goalie_peer_doc = _read_json(goalie_peers_path(league, season))
    skater_peers_by_id = {p["player_id"]: p for p in skater_peer_doc["players"]}
    goalie_peers_by_id = {p["player_id"]: p for p in goalie_peer_doc["players"]}

    skater_min_key = _min_sample_key_for(skater_stat_defs) if skater_stat_defs else None
    goalie_min_key = _min_sample_key_for(goalie_stat_defs) if goalie_stat_defs else None
    skater_min_value = samples.get(skater_min_key) if skater_min_key else None
    goalie_min_value = samples.get(goalie_min_key) if goalie_min_key else None
    skater_min_field = (
        MIN_SAMPLE_KEY_TO_PEER_FIELD[skater_min_key] if skater_min_key else "toi_seconds"
    )
    goalie_min_field = (
        MIN_SAMPLE_KEY_TO_PEER_FIELD[goalie_min_key] if goalie_min_key else "shots_against"
    )

    # Augmented once, with a derived toi_per_game field style.py's
    # "regular ice time" check needs (see _with_toi_per_game) -- every
    # other field stays exactly as the real peer row has it.
    skater_peers_with_toi_per_game = _with_toi_per_game(skater_peer_doc["players"])

    forward_pools = {
        sd["key"]: build_pool(
            skater_peer_doc["players"],
            stat_field=SKATER_STAT_KEY_TO_PEER_FIELD[sd["key"]],
            min_sample_field=skater_min_field,
            min_sample_value=skater_min_value,
            position_group="forward",
        )
        for sd in skater_stat_defs
    }
    forward_pools["toi_per_game"] = build_pool(
        skater_peers_with_toi_per_game,
        stat_field="toi_per_game",
        min_sample_field=skater_min_field,
        min_sample_value=skater_min_value,
        position_group="forward",
    )
    defense_pools = {
        sd["key"]: build_pool(
            skater_peer_doc["players"],
            stat_field=SKATER_STAT_KEY_TO_PEER_FIELD[sd["key"]],
            min_sample_field=skater_min_field,
            min_sample_value=skater_min_value,
            position_group="defense",
        )
        for sd in skater_stat_defs
    }
    defense_pools["toi_per_game"] = build_pool(
        skater_peers_with_toi_per_game,
        stat_field="toi_per_game",
        min_sample_field=skater_min_field,
        min_sample_value=skater_min_value,
        position_group="defense",
    )
    goalie_pools = {
        sd["key"]: build_pool(
            goalie_peer_doc["players"],
            stat_field=sd["key"],
            min_sample_field=goalie_min_field,
            min_sample_value=goalie_min_value,
        )
        for sd in goalie_stat_defs
    }

    generated_at = now_iso()
    labels_config = load_labels_config()
    career_result = ensure_career_baselines(
        source,
        skater_player_ids=list(skater_rows),
        goalie_player_ids=list(goalie_rows),
        league=league,
        current_season=season,
        fetched_at=generated_at,
    )
    career_docs = career_result.docs
    career_failed_ids = set(career_result.failed_player_ids)
    skater_count = 0
    goalie_count = 0

    for player_id, own_games in skater_rows.items():
        peer_row = skater_peers_by_id.get(player_id)
        if peer_row is None:
            raise ValueError(
                f"player {player_id} appears in {team} game logs but not in the "
                f"{season} skater peer table -- peer table may be stale, refresh it first"
            )
        pools = forward_pools if peer_row["position_group"] == "forward" else defense_pools
        doc = build_player_document(
            league=league,
            season=season,
            role="skater",
            player_id=player_id,
            peer_row=peer_row,
            own_games=own_games,
            stat_defs=skater_stat_defs,
            pools=pools,
            min_sample_value=skater_min_value,
            min_sample_field=skater_min_field,
            generated_at=generated_at,
            career_doc=career_docs.get(player_id),
            career_fetch_failed=player_id in career_failed_ids,
            labels_config=labels_config,
            game_docs_by_id=game_docs_by_id,
        )
        validate_document(doc, "player_metrics.schema.json")
        _write_json(player_doc_path(league, player_id), doc)
        skater_count += 1

    for player_id, own_games in goalie_rows.items():
        peer_row = goalie_peers_by_id.get(player_id)
        if peer_row is None:
            raise ValueError(
                f"goalie {player_id} appears in {team} game logs but not in the "
                f"{season} goalie peer table -- peer table may be stale, refresh it first"
            )
        doc = build_player_document(
            league=league,
            season=season,
            role="goalie",
            player_id=player_id,
            peer_row=peer_row,
            own_games=own_games,
            stat_defs=goalie_stat_defs,
            pools=goalie_pools,
            min_sample_value=goalie_min_value,
            min_sample_field=goalie_min_field,
            generated_at=generated_at,
            career_doc=career_docs.get(player_id),
            career_fetch_failed=player_id in career_failed_ids,
            labels_config=labels_config,
        )
        validate_document(doc, "player_metrics.schema.json")
        _write_json(player_doc_path(league, player_id), doc)
        goalie_count += 1

    return PlayerMetricsResult(
        season=season,
        skater_count=skater_count,
        goalie_count=goalie_count,
        career_fetch_failed_player_ids=sorted(career_failed_ids),
    )
