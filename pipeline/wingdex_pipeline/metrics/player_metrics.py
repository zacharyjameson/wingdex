"""Builds one validated JSON document per player: season value, percentile
within his position pool (or an honest "limited sample"/"unranked"
status instead of a rank), and a rolling-10-games-vs-season trend.

Two different "season" numbers are used on purpose, for two different
jobs -- see docs/METRICS.md's "Two different seasons" bullet for the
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

from wingdex_pipeline.completeness import (
    check_player_games_reconciliation,
    check_toi_reconciliation,
)
from wingdex_pipeline.io_paths import (
    games_dir,
    goalie_peers_path,
    player_doc_path,
    skater_peers_path,
)
from wingdex_pipeline.labels_config import form_label, headline_label, load_labels_config
from wingdex_pipeline.league_config import (
    capabilities,
    career_supported,
    min_sample,
    rate_form_supported,
    stat_definitions,
    streak_form_config,
    style_supported,
)
from wingdex_pipeline.league_config import window_games as league_window_games
from wingdex_pipeline.metrics.career import (
    CareerResult,
    classify_career_direction,
    ensure_career_baselines,
)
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
    raw_sum,
)
from wingdex_pipeline.metrics.streaks import (
    compute_point_streaks,
    not_applicable_streaks,
    streak_on_fire_qualifies,
)
from wingdex_pipeline.metrics.style import (
    build_skater_style,
    not_applicable_style,
    not_available_for_league_style,
)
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
    # Per-game counterparts (owner-approved 2026-12-17): the peer field
    # names on the right only exist because _with_derived_peer_fields
    # augments every peer row with them below -- they are never written
    # to the committed peer table file/schema, same pattern already used
    # for toi_per_game (a derived, in-memory-only field style.py needs).
    "points_per_game": "points_per_game",
    "shots_per_game": "shots_per_game",
    "hits_per_game": "hits_per_game",
    "blocked_shots_per_game": "blocked_shots_per_game",
    # PWHL-only (Phase B): goals/assists per game are their own
    # separately-ranked stats there (NHL only breaks out points/shots/
    # hits/blocks per game) -- see config/leagues.json's pwhl entry.
    "goals_per_game": "goals_per_game",
    "assists_per_game": "assists_per_game",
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
    # Soft TOI-reconciliation warnings (Phase C, completeness.py item 4)
    # -- non-empty does NOT mean this run failed (a hard mismatch raises
    # CompletenessError instead, same as the games-played reconciliation
    # above it); these are "worth a human's attention," surfaced by the
    # CLI as a warning, not an error. Always empty when check_completeness
    # is False (fixtures runs never satisfy this invariant by design --
    # see this function's own docstring).
    toi_reconciliation_warnings: list[str]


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
    the original per-game stat dict plus `game_id`/`game_date`/
    `opponent`/`home_away` (the last two added 2026-12-18 so the
    last-10-games game-by-game table can say who each game was against
    and whether it was home or away, without a second lookup back into
    the game doc), and rows for a given player are in chronological
    order because `game_docs` already is (see `load_team_game_documents`).
    """
    skater_rows: dict[int, list[dict[str, Any]]] = {}
    goalie_rows: dict[int, list[dict[str, Any]]] = {}
    for doc in game_docs:
        for row in doc["skaters"]:
            # game_count: 1 is not part of the raw per-game schema -- it's
            # added here so rates.py's per-game RatioStatSpecs
            # (points_per_game etc.) can sum it like any other denominator
            # field (sum of 1s over N games = N games), the exact same
            # ratio-of-sums machinery toi_seconds already uses for the
            # per-60 stats. See metrics/rates.py's SKATER_RATE_SPECS
            # comment.
            annotated = {
                **row,
                "game_id": doc["game_id"],
                "game_date": doc["game_date"],
                "opponent": doc["opponent"],
                "home_away": doc["home_away"],
                "game_count": 1,
            }
            skater_rows.setdefault(row["player_id"], []).append(annotated)
        for row in doc["goalies"]:
            annotated = {
                **row,
                "game_id": doc["game_id"],
                "game_date": doc["game_date"],
                "opponent": doc["opponent"],
                "home_away": doc["home_away"],
            }
            goalie_rows.setdefault(row["player_id"], []).append(annotated)
    return skater_rows, goalie_rows


def _skater_totals_block(games: list[dict[str, Any]]) -> dict[str, Any]:
    """Plain, unranked box-score sums over `games` -- the same numbers a
    box score shows, not a rate -- used for both `last10_totals`
    (rolling_games) and `season_totals_with_team` (own_games), see
    `build_player_document`. Reuses `rates.raw_sum` so "plain sum
    across games" is implemented exactly once in this codebase.

    Goalie-only fields are always null on a skater's block: one flat
    shape for both roles (never two different shapes the schema would
    need a conditional for), same convention already established by
    `style_entry`/`not_applicable_style` for the goalie-has-no-style
    case.

    `avg_toi_seconds` is the plain mean of each game's own toi_seconds
    (sum / games played), NOT a ratio-of-sums rate stat -- there's no
    per-60 framing here, just "how many minutes a game, on average, did
    he play."
    """
    games_count = len(games)
    toi_sum = raw_sum(games, "toi_seconds")
    avg_toi_seconds = round(toi_sum / games_count, 1) if toi_sum is not None and games_count > 0 else None
    return {
        "games": games_count,
        "goals": raw_sum(games, "goals"),
        "assists": raw_sum(games, "assists"),
        "points": raw_sum(games, "points"),
        "shots": raw_sum(games, "shots_on_goal"),
        "hits": raw_sum(games, "hits"),
        "blocked_shots": raw_sum(games, "blocked_shots"),
        "plus_minus": raw_sum(games, "plus_minus"),
        "pim": raw_sum(games, "pim"),
        "avg_toi_seconds": avg_toi_seconds,
        "shots_against": None,
        "saves": None,
        "goals_against": None,
        "save_pct": None,
    }


def _goalie_totals_block(games: list[dict[str, Any]]) -> dict[str, Any]:
    """Goalie counterpart of `_skater_totals_block` -- see that
    function's docstring for the flat-shape/null-the-other-role
    convention. `save_pct` here IS a ratio-of-sums rate (saves / shots
    against over the window), reusing the exact same GOALIE_RATE_SPECS
    spec every other save-percentage number in this document uses, so
    this total agrees with how save_pct is computed everywhere else.
    """
    games_count = len(games)
    toi_sum = raw_sum(games, "toi_seconds")
    avg_toi_seconds = round(toi_sum / games_count, 1) if toi_sum is not None and games_count > 0 else None
    return {
        "games": games_count,
        "goals": None,
        "assists": None,
        "points": None,
        "shots": None,
        "hits": None,
        "blocked_shots": None,
        "plus_minus": None,
        "pim": None,
        "avg_toi_seconds": avg_toi_seconds,
        "shots_against": raw_sum(games, "shots_against"),
        "saves": raw_sum(games, "saves"),
        "goals_against": raw_sum(games, "goals_against"),
        "save_pct": ratio_of_sums(games, GOALIE_RATE_SPECS["save_pct"]),
    }


def _skater_game_entry(row: dict[str, Any]) -> dict[str, Any]:
    """One row of the last-10-games game-by-game table: no aggregation,
    just `row` (already annotated with game_id/game_date/opponent/
    home_away by `collect_player_game_rows`) renamed/selected to match
    `_skater_totals_block`'s field names (`shots`, not the raw
    schema's `shots_on_goal`), with the goalie-only fields nulled --
    same flat-shape convention as the totals blocks above.
    """
    return {
        "game_id": row.get("game_id"),
        "game_date": row.get("game_date"),
        "opponent": row.get("opponent"),
        "home_away": row.get("home_away"),
        "goals": row.get("goals"),
        "assists": row.get("assists"),
        "points": row.get("points"),
        "shots": row.get("shots_on_goal"),
        "hits": row.get("hits"),
        "blocked_shots": row.get("blocked_shots"),
        "plus_minus": row.get("plus_minus"),
        "pim": row.get("pim"),
        "toi_seconds": row.get("toi_seconds"),
        "shots_against": None,
        "saves": None,
        "goals_against": None,
        "save_pct": None,
    }


def _goalie_game_entry(row: dict[str, Any]) -> dict[str, Any]:
    """Goalie counterpart of `_skater_game_entry` -- see its docstring."""
    return {
        "game_id": row.get("game_id"),
        "game_date": row.get("game_date"),
        "opponent": row.get("opponent"),
        "home_away": row.get("home_away"),
        "goals": None,
        "assists": None,
        "points": None,
        "shots": None,
        "hits": None,
        "blocked_shots": None,
        "plus_minus": None,
        "pim": None,
        "toi_seconds": row.get("toi_seconds"),
        "shots_against": row.get("shots_against"),
        "saves": row.get("saves"),
        "goals_against": row.get("goals_against"),
        "save_pct": row.get("save_pct"),
    }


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


PER_GAME_RAW_FIELD: dict[str, str] = {
    "points_per_game": "points",
    "shots_per_game": "shots",
    "hits_per_game": "hits",
    "blocked_shots_per_game": "blocked_shots",
    # PWHL-only (Phase B) -- see SKATER_STAT_KEY_TO_PEER_FIELD above.
    "goals_per_game": "goals",
    "assists_per_game": "assists",
}


def _with_derived_peer_fields(peer_players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Season-long peer rows, augmented with derived fields that are
    ratios of two fields the committed peer table already has, but
    aren't themselves written to that file/schema:

    - `toi_per_game` (`toi_seconds / games_played`) -- style.py's
      "regular ice time" check needs this but it isn't itself a ranked
      stat (no stat_definitions entry, no trend/career tracking).
    - `points_per_game`/`shots_per_game`/`hits_per_game`/
      `blocked_shots_per_game` (owner-approved 2026-12-17) -- the
      per-game counterparts of the four per-60 skater rate stats, added
      as real stat_definitions entries in config/leagues.json. These
      ARE ranked stats, but their season value is still just
      `raw_total / games_played` on numbers the peer table already
      carries (points, shots, hits, blocked_shots, games_played) --
      adding a precomputed field to the committed peer table/schema for
      this would be pure duplication, so it's derived here instead, the
      same pattern toi_per_game already established.

    Computed once here so `build_pool` (already generic) can build a
    real pool for each of these the same way it does for every other
    ranked stat's pool, and so `season_value` lookups
    (SKATER_STAT_KEY_TO_PEER_FIELD) find these fields on the peer row
    exactly like a stat whose field really does live in the file.
    """
    augmented = []
    for p in peer_players:
        row = dict(p)
        games_played = p.get("games_played") or 0
        row["toi_per_game"] = p["toi_seconds"] / games_played if games_played > 0 else None
        for stat_key, raw_field in PER_GAME_RAW_FIELD.items():
            raw_value = p.get(raw_field)
            row[stat_key] = (
                round(raw_value / games_played, 3)
                if games_played > 0 and raw_value is not None
                else None
            )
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
    streak_qualifies: bool = False,
    rate_form_ok: bool = True,
    career_ok: bool = True,
    window_games_value: int = ROLLING_WINDOW_GAMES,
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
        min_rolling_games=window_games_value,
    )

    last10_form: FormResult = classify_last10_form(
        category=stat_def["category"],
        stat_status=status,
        rolling_value=rolling_value,
        pool=pool,
        higher_is_better=higher_is_better,
        trend_result=trend_result,
        window_toi_seconds=window_toi_seconds,
        streak_qualifies=streak_qualifies,
        rate_form_supported=rate_form_ok,
    )

    # Career comparison (Phase B: entirely skipped for a league whose
    # capabilities.career is False -- see metrics/career.py's module
    # docstring and league_config.career_supported). classify_career_
    # direction is never even called in that case -- there is no
    # baseline to compare against, not just one that failed to load --
    # so the "career" field gets an explicit, honest
    # not_available_for_league status instead of one of career.py's own
    # no_data/insufficient_power statuses, which would wrongly imply
    # this could resolve itself with more data. Independent of
    # rate_form_ok/style_ok (Phase C split them apart -- PWHL now has
    # rate_form=True/style=True but career=False, see
    # config/leagues.json).
    if not career_ok:
        career_result = CareerResult(
            "not_available_for_league",
            None,
            "career comparison not available for this league yet",
        )
        career_baseline = None
    else:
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
        career_result=career_result if career_ok else None,
        career_supported=career_ok,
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
                "basis": last10_form.basis,
            },
            "season": {
                "status": season_form.status,
                "tag": season_form.tag,
                "label": form_label(season_form.tag, labels_config, SCOPE_SEASON),
                "basis": season_form.basis,
            },
        },
        "career": {
            "status": career_result.status,
            "direction": career_result.direction,
            "direction_label": career_result.direction_label,
            "reason": career_result.reason,
            "career_value": career_baseline["value"] if career_baseline else None,
            "season_value_for_comparison": season_with_team_value,
            # NOT "prior_seasons_count" (removed 2026-12-18): schema_version
            # 7's isAggregate=true career fetch (docs/DATA-SOURCES.md 1.9.3)
            # collapses every prior season into one row server-side, so the
            # actual number of seasons played is no longer visible -- a
            # count derived from len(prior_seasons_included) would always
            # read 2 (the [season_lo, season_hi] query bound's length), a
            # silently wrong number dressed up as real data. prior_games is
            # still a true, directly-summed count and is the honest sample
            # size to show instead.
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
    streak_qualifies: bool = False,
    rate_form_ok: bool = True,
    career_ok: bool = True,
    window_games_value: int = ROLLING_WINDOW_GAMES,
    streak_qualifying_stat_key: str = "points_per_60",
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
        # Only this league's one streak_form.qualifying_stat_key (NHL:
        # points_per_60; PWHL: points_per_game -- see
        # config/leagues.json) is a points stat a point streak is
        # about; every other skater stat_definition never gets a
        # streak-qualified on_fire.
        streak_qualifies=streak_qualifies if key == streak_qualifying_stat_key else False,
        rate_form_ok=rate_form_ok,
        career_ok=career_ok,
        window_games_value=window_games_value,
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
    rate_form_ok: bool = True,
    career_ok: bool = True,
    window_games_value: int = ROLLING_WINDOW_GAMES,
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
        rate_form_ok=rate_form_ok,
        career_ok=career_ok,
        window_games_value=window_games_value,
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
    data_source: str,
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
    window_size = league_window_games(league)
    rate_form_ok = rate_form_supported(league)
    style_ok = style_supported(league)
    career_ok = career_supported(league)
    rolling_games = own_games[-window_size:]
    window_toi_seconds = sum(g.get("toi_seconds") or 0 for g in rolling_games)
    multi_team_season = "," in peer_row["team"]

    # The rolling window's own date range (owner-approved 2026-12-17,
    # Raymond last-10 investigation): "last 10 games" always means THIS
    # PLAYER's own last `window_size` games with this team -- own_games
    # is already built that way (collect_player_game_rows, sorted
    # chronologically by load_team_game_documents) -- never the team's
    # last N calendar games, which could include games this player
    # missed (healthy scratch, injury, call-up). A short season (new
    # call-up, early-season team, or -- the real case found during the
    # investigation this was built for -- a dev/test dataset with only
    # one ingested game) simply has fewer than `window_size` games in
    # the window; games_count below says exactly how many, and the site
    # shows it explicitly rather than silently implying a full window.
    # `window_size` itself is this league's own config/leagues.json
    # window_games (NHL 10, PWHL 3 -- Phase B) -- never hardcoded here.
    last10_window = {
        "games_count": len(rolling_games),
        "start_date": rolling_games[0]["game_date"] if rolling_games else None,
        "end_date": rolling_games[-1]["game_date"] if rolling_games else None,
        "is_full_window": len(rolling_games) >= window_size,
    }

    if role == "skater":
        # Point streaks (Phase A): computed over EVERY game with this
        # team this season (own_games), not just the rolling window --
        # see metrics/streaks.py's module docstring. streak_qualifies_points
        # feeds the ONE stat a point streak is about (this league's
        # streak_form.qualifying_stat_key -- points_per_60 for NHL,
        # points_per_game for PWHL, Phase B) as a second, independent
        # path to a last10 "on fire" tag, per this league's
        # config/leagues.json streak_form thresholds.
        streaks_result = compute_point_streaks(own_games)
        streak_cfg = streak_form_config(league)
        streak_qualifying_stat_key = streak_cfg["qualifying_stat_key"]
        streak_qualifies_points = streak_on_fire_qualifies(
            streaks_result.current_point_streak,
            on_fire_min_streak_games=streak_cfg["on_fire_min_streak_games"],
            require_multipoint_game_in_streak=streak_cfg["require_multipoint_game_in_streak"],
        )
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
                streak_qualifies=streak_qualifies_points,
                rate_form_ok=rate_form_ok,
                career_ok=career_ok,
                window_games_value=window_size,
                streak_qualifying_stat_key=streak_qualifying_stat_key,
            )
            for sd in stat_defs
        ]
        position = peer_row["position"]
        position_group = peer_row["position_group"]
        # Style archetypes are v1-disabled for a league without
        # capabilities.style (see metrics/style.py's
        # not_available_for_league_style) -- independent of rate_form_ok/
        # career_ok (Phase C split these apart; PWHL now has style=True).
        style = (
            build_skater_style(
                peer_row=peer_row,
                pools=pools,
                rolling_games=rolling_games,
                meets_min_sample=meets_min_sample,
                player_id=player_id,
                game_docs_by_id=game_docs_by_id or {},
                labels_config=labels_config,
            )
            if style_ok
            else not_available_for_league_style(labels_config)
        )
        last10_totals = _skater_totals_block(rolling_games)
        season_totals_with_team = _skater_totals_block(own_games)
        last10_games = [_skater_game_entry(g) for g in rolling_games]
    else:
        streaks_result = not_applicable_streaks()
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
                rate_form_ok=rate_form_ok,
                career_ok=career_ok,
                window_games_value=window_size,
            )
            for sd in stat_defs
        ]
        position = "G"
        position_group = "goalie"
        style = not_applicable_style(labels_config)
        last10_totals = _goalie_totals_block(rolling_games)
        season_totals_with_team = _goalie_totals_block(own_games)
        last10_games = [_goalie_game_entry(g) for g in rolling_games]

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
        "last10_window": last10_window,
        "last10_totals": last10_totals,
        "season_totals_with_team": season_totals_with_team,
        "last10_games": last10_games,
        "data_source": data_source,
        "generated_at": generated_at,
        "stats": stats,
        "style": style,
        "headline_form": headline_form,
        "streaks": streaks_result.to_dict(),
    }


def compute_and_write_player_metrics(
    *,
    source: NHLSource,
    league: str = "nhl",
    team: str,
    season: str,
    data_source: str,
    check_completeness: bool = True,
) -> PlayerMetricsResult:
    """`data_source` is written verbatim into every player doc (`"live"`
    or `"fixtures"`, matching `wingdex_pipeline.cli`'s own `--source`
    flag) -- see player_metrics.schema.json's `data_source` field and
    docs/ARCHITECTURE.md "Site data directory: real vs. sample". Required,
    no default: every caller must say explicitly which kind of data this
    run produced, the same way `check_completeness` is never silently
    guessed either.

    `check_completeness=True` (the default) runs
    `completeness.check_player_games_reconciliation` before doing any
    further work -- see completeness.py's module docstring. Pass `False`
    only against a dataset that's known, by design, not to satisfy that
    invariant: the committed dev/test fixtures in
    pipeline/tests/fixtures/nhl/ deliberately pair a trimmed, one-game
    `games/` directory with REAL, full-season league peer totals for the
    same players (see pipeline/tests/fixtures/nhl/README.md) specifically
    so trend/percentile tests have meaningful, realistic season-scale
    numbers to rank against -- that pairing is a deliberate test-fixture
    design choice, not something a real `--source live` run should ever
    produce. `wingdex_pipeline.cli.run` passes `check_completeness=
    (source_name == "live")` for exactly this reason.
    """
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
    # Augmented once, with derived fields (toi_per_game, and the four
    # per-game rate stats) that are ratios of fields the real peer row
    # already has -- see _with_derived_peer_fields. Used everywhere a
    # skater peer row is read from here down (both pool-building AND the
    # per-player `peer_row` lookup below), so a per-game stat's
    # season_value lookup finds its field exactly like a stat whose
    # field really does live in the committed peer file.
    skater_peers_augmented = _with_derived_peer_fields(skater_peer_doc["players"])
    skater_peers_by_id = {p["player_id"]: p for p in skater_peers_augmented}
    goalie_peers_by_id = {p["player_id"]: p for p in goalie_peer_doc["players"]}

    # Fail-closed completeness check (owner-approved 2026-12-18, added
    # before the first real --source live run): reconcile our own
    # per-game files against the league-wide peer table BEFORE spending
    # any further work (career fetches, pool-building) on data that might
    # be wrong -- see completeness.py's module docstring for what this
    # does and doesn't catch.
    toi_reconciliation_warnings: list[str] = []
    if check_completeness:
        check_player_games_reconciliation(
            skater_rows_by_player=skater_rows,
            goalie_rows_by_player=goalie_rows,
            skater_peers_by_id=skater_peers_by_id,
            goalie_peers_by_id=goalie_peers_by_id,
            skater_requires_toi=capabilities(league)["skater_game_level_toi"],
        )
        # Phase C (completeness.py item 4): a SEPARATE invariant on the
        # actual seconds, not just games-played counts -- see that
        # module's docstring for the tolerance/hard-threshold split.
        # Soft mismatches are returned (and printed) as warnings, not
        # raised, unlike the games-played check above.
        toi_reconciliation_warnings = check_toi_reconciliation(
            skater_rows_by_player=skater_rows,
            skater_peers_by_id=skater_peers_by_id,
            goalie_rows_by_player=goalie_rows,
            goalie_peers_by_id=goalie_peers_by_id,
            skater_toi_tracked=capabilities(league)["skater_game_level_toi"],
        )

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

    forward_pools = {
        sd["key"]: build_pool(
            skater_peers_augmented,
            stat_field=SKATER_STAT_KEY_TO_PEER_FIELD[sd["key"]],
            min_sample_field=skater_min_field,
            min_sample_value=skater_min_value,
            position_group="forward",
        )
        for sd in skater_stat_defs
    }
    forward_pools["toi_per_game"] = build_pool(
        skater_peers_augmented,
        stat_field="toi_per_game",
        min_sample_field=skater_min_field,
        min_sample_value=skater_min_value,
        position_group="forward",
    )
    defense_pools = {
        sd["key"]: build_pool(
            skater_peers_augmented,
            stat_field=SKATER_STAT_KEY_TO_PEER_FIELD[sd["key"]],
            min_sample_field=skater_min_field,
            min_sample_value=skater_min_value,
            position_group="defense",
        )
        for sd in skater_stat_defs
    }
    defense_pools["toi_per_game"] = build_pool(
        skater_peers_augmented,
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
    # The career fetch is now NAME-filtered, not playerId-filtered (see
    # docs/DATA-SOURCES.md 1.9.3) -- it needs each player's real full
    # name, which must come from the league peer table's own `name`
    # field (copied verbatim from the API's `skaterFullName`/
    # `goalieFullName` -- see peers.py), NOT from a per-game boxscore
    # row. A per-game row's `name` is an ABBREVIATED "F. Last" form
    # (e.g. "K. Dach") -- confirmed the wrong thing to filter by during
    # the 2026-12-18 investigation; using it here would silently break
    # the name-filtered fetch for every player.
    name_by_player_id = {
        **{pid: p["name"] for pid, p in skater_peers_by_id.items()},
        **{pid: p["name"] for pid, p in goalie_peers_by_id.items()},
    }
    # Career baselines are entirely skipped for a league without
    # capabilities.career (PWHL, still false as of Phase C -- see
    # config/leagues.json and league_config.career_supported) -- not
    # just unused: `source` for that league is a PWHLSource, which has
    # no get_*_rows_for_player methods at all (no per-player career
    # endpoint is WIRED UP in the PWHL feed yet, even though one exists
    # -- see docs/DATA-SOURCES.md 2.11.3/2.11.4), so calling
    # ensure_career_baselines would be a TypeError, not a graceful no-op.
    if career_supported(league):
        career_result = ensure_career_baselines(
            source,
            skater_player_ids=list(skater_rows),
            goalie_player_ids=list(goalie_rows),
            name_by_player_id=name_by_player_id,
            league=league,
            current_season=season,
            fetched_at=generated_at,
        )
        career_docs = career_result.docs
        career_failed_ids = set(career_result.failed_player_ids)
    else:
        career_docs = {}
        career_failed_ids = set()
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
            data_source=data_source,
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
            data_source=data_source,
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
        toi_reconciliation_warnings=toi_reconciliation_warnings,
    )
