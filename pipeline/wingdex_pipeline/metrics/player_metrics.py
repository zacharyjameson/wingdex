"""Builds one validated JSON document per player: season value and
percentile within his position pool (either an established, full-
sample rank, or an honest, explicitly-labeled early-read/settling rank
built from shrinkage -- see metrics/shrinkage.py/confidence.py -- below
even that, an honest "limited sample" with no percentile at all), plus
a rolling-last-10-games-vs-season trend.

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

**Early-read percentiles (shrinkage), added for "after game 1-3 of a
season."** Below the role's existing full-sample `min_sample` bar, a
rankable stat no longer goes straight to a bare "limited sample" with
no number at all -- it shows a percentile computed from a SHRUNK
estimate (`metrics/shrinkage.py`) once the player clears a much smaller
exposure floor (`config/leagues.json`'s `early_read` block), tagged
with a `confidence_tier` ("early_read" | "settling" | "established")
so a reader always knows how much to trust the number. The established
tier's own computation is **completely unchanged** from before this
feature existed -- same raw value, same raw pool, same `"ranked"`
status -- see `metrics/confidence.py`'s `tiered_percentile`, the one
function both this tier split and the pre-existing logic now share.
PROVISIONAL, not owner-locked: see `metrics/shrinkage.py`'s and
`config/leagues.json`'s own notes on the chosen `k` values and floor.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from wingdex_pipeline.completeness import (
    FlaggedAppearance,
    check_player_games_reconciliation,
    check_toi_reconciliation,
)
from wingdex_pipeline.io_paths import (
    games_dir,
    goalie_peers_path,
    player_doc_path,
    shots_dir,
    skater_peers_path,
)
from wingdex_pipeline.labels_config import form_label, headline_label, load_labels_config
from wingdex_pipeline.league_config import (
    capabilities,
    career_supported,
    deployment_supported,
    early_read_config,
    line_effectiveness_config,
    line_effectiveness_supported,
    min_sample,
    min_strength_segment_seconds,
    on_ice_impact_config,
    rate_form_supported,
    shot_zones_config,
    stat_definitions,
    streak_form_config,
    style_supported,
)
from wingdex_pipeline.league_config import window_games as league_window_games
from wingdex_pipeline.metrics.bio import ensure_nhl_bio, ensure_pwhl_bio
from wingdex_pipeline.metrics.career import (
    CareerResult,
    classify_career_direction,
    ensure_career_baselines,
)
from wingdex_pipeline.metrics.confidence import (
    TIER_ESTABLISHED,
    TIER_INSUFFICIENT,
    ConfidenceTier,
    classify_confidence_tier,
    tiered_percentile,
)
from wingdex_pipeline.metrics.form import (
    SCOPE_LAST10,
    SCOPE_SEASON,
    FormResult,
    classify_last10_form,
    classify_season_form,
)
from wingdex_pipeline.metrics.impact import compute_player_impact
from wingdex_pipeline.metrics.lines import TeamLinesAndDeployment, compute_team_lines_and_deployment
from wingdex_pipeline.metrics.rates import (
    GOALIE_PEER_RATE_SPECS,
    GOALIE_RATE_SPECS,
    PEER_RATE_SPECS,
    SKATER_RATE_SPECS,
    RatioStatSpec,
    giveaway_takeaway_diff_sum,
    ratio_of_sums,
    raw_sum,
    sum_components,
)
from wingdex_pipeline.metrics.shots import (
    SHOT_ON_GOAL_OUTCOMES,
    goalie_shot_summary_by_strength,
    goalie_zone_insight,
    goalie_zone_summary,
    shot_type_split,
    skater_shot_summary_by_strength,
    skater_zone_summary,
)
from wingdex_pipeline.metrics.shrinkage import k_in_denominator_units, pool_mean, shrink_peer_row
from wingdex_pipeline.metrics.streaks import (
    compute_point_streaks,
    not_applicable_streaks,
    streak_on_fire_qualifies,
)
from wingdex_pipeline.metrics.style import (
    MIN_STYLE_WINDOW_TOI_SECONDS,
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
from wingdex_pipeline.models import BioFields, ShotEvent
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
    # Every (player, game) check_player_games_reconciliation counted via
    # its "appearance with unknown TOI" exception (completeness.py's
    # FlaggedAppearance, module docstring item 2) -- non-empty does NOT
    # mean this run failed; the CLI surfaces this as a warning and it is
    # written into data/last-refresh.json so it's never silent. Always
    # empty when check_completeness is False, same reason as above.
    appearance_unknown_toi: list[FlaggedAppearance]


@dataclass(frozen=True)
class ShrinkagePools:
    """Everything `build_player_document`/the per-stat builders need to
    compute an early-read percentile for ONE position group (forward,
    defense, or goalie) -- built once in `compute_and_write_player_metrics`
    (mirroring how `forward_pools`/`defense_pools`/`goalie_pools` are
    already built once), then sliced per player by position group at
    the call site, the same pattern `pools` already uses.

    - `prior_rates[stat_key]`: the shrinkage PRIOR for this stat --
      `None` only if there is truly no peer data at all for this stat/
      position group (an empty league/position group; never happens for
      NHL/PWHL's own current rosters).
    - `early_pools[stat_key]`: every qualifying peer's OWN shrunk value
      for this stat -- the pool an early-read/settling player's shrunk
      value is percentile-ranked against (see `metrics/confidence.py`'s
      `tiered_percentile`).
    - `k_denominator_units[stat_key]`: this stat's `shrinkage_k`
      (`config/leagues.json`), already converted into the same unit as
      its `RatioStatSpec.denominator_field` (seconds for a per-60/GAA
      stat, games or shots passed through unchanged) -- see
      `metrics/shrinkage.py`'s `k_in_denominator_units`.
    """

    prior_rates: dict[str, float | None]
    early_pools: dict[str, list[float]]
    k_denominator_units: dict[str, float]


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


def load_team_shots_documents(league: str, team: str) -> list[ShotEvent]:
    """Every shot event recorded across every finished game this team has
    an ingested `shots/<game_id>.json` for -- flattened across games into
    one list, oldest game first, reconstructed as `ShotEvent`s (the raw
    JSON on disk is just that dataclass's `to_dict()` output -- see
    models.GameShotsDocument). Returns `[]` when shots haven't been
    ingested for this league/team at all (e.g. PWHL, not wired up this
    round -- see docs/DATA-SOURCES.md), which `build_player_document`
    below treats as an honest "no shot data" rather than a crash.
    """
    directory = shots_dir(league, team)
    if not directory.exists():
        return []
    events: list[ShotEvent] = []
    for path in sorted(directory.glob("*.json")):
        with path.open("r", encoding="utf-8") as f:
            doc = json.load(f)
        events.extend(ShotEvent(**s) for s in doc["shots"])
    return events


# Real-rink-graphic task (2026-12-23): the rink SVG only ever draws the
# offensive zone in real feet (x 25-100) -- a shot filed under the
# "long range / other" catch-all has x < 25 and would plot outside the
# drawn rink, so it stays a real row in the zone table (never dropped)
# but is excluded from the rink-dot scatter specifically. This is the
# ONLY zone excluded from the dot list -- "other_offensive_zone" is
# still inside the drawn half-rink, so a shot there (should be rare to
# never, given the zone map is a full partition) still plots fine.
NOT_ON_RINK_DIAGRAM_ZONE_KEYS = {"long_range_other"}


def _skater_shot_zones(
    player_id: int, all_team_shots: list[ShotEvent], *, shot_location_ok: bool
) -> dict[str, Any]:
    """Shot-location summary for one skater's page (Phase 2, shot-zone
    task) -- zone/shot-type breakdown of every shot this player has taken
    for this team this season, PLUS the raw per-shot (x_norm, y_norm,
    outcome) triples the site's rink SVG plots as individual dots (the
    zone aggregates alone can't draw a scatter -- see
    components/ShotRink.astro). No ranking/percentile/shrinkage here
    (see metrics/shots.py's module docstring): a zone share or a
    shooting percentage is a descriptive count, not a stat compared
    against position peers.
    """
    not_available: dict[str, Any] = {
        "status": "not_available_for_league",
        "total_shots": 0,
        "shots_placed": 0,
        "shots_unoriented": 0,
        "zones": [],
        "shot_type_split": [],
        "shots": [],
    }
    if not shot_location_ok:
        return not_available

    own_shots = [s for s in all_team_shots if s.shooter_id == player_id]
    if not own_shots:
        return {**not_available, "status": "no_shots_recorded"}

    # Orientation-derivation task (2026-12-23): a shot whose (game,
    # period) couldn't be confidently oriented (sources/pwhl.py's
    # derive_period_orientations) keeps zone=None -- excluded from
    # zone aggregates and the rink-dot scatter below, but still counted
    # in total_shots/shot_type_split (which don't need a location) and
    # reported explicitly via shots_placed/shots_unoriented, so partial
    # PWHL coverage is visible, never silently dropped. Always a no-op
    # for NHL, where zone is never null.
    oriented_shots = [s for s in own_shots if s.zone is not None]
    # CSS-only shot-filters task (2026-12-23): only the shots that can
    # actually be drawn on the fixed real-feet rink diagram go into the
    # dot list -- see NOT_ON_RINK_DIAGRAM_ZONE_KEYS.
    plottable_shots = [s for s in oriented_shots if s.zone not in NOT_ON_RINK_DIAGRAM_ZONE_KEYS]

    zone_rows = skater_zone_summary(oriented_shots)
    return {
        "status": "ok",
        "total_shots": len(own_shots),
        "shots_placed": len(oriented_shots),
        "shots_unoriented": len(own_shots) - len(oriented_shots),
        "zones": [
            {
                "zone": r.zone,
                "shots": r.shots,
                "goals": r.goals,
                "shooting_pct": r.shooting_pct,
                "share_of_shots": round(r.shots / len(oriented_shots), 4),
            }
            for r in zone_rows
        ],
        "shot_type_split": shot_type_split(own_shots),
        "shots": [
            {
                "x_norm": s.x_norm,
                "y_norm": s.y_norm,
                "outcome": s.outcome,
                "strength_state": s.strength_state,
            }
            for s in plottable_shots
        ],
    }


def _goalie_shot_zones(
    player_id: int,
    all_team_shots: list[ShotEvent],
    *,
    shot_location_ok: bool,
    goalie_insight_config: dict[str, Any],
) -> dict[str, Any]:
    """Shot-location summary for one goalie's page: shots faced, goals
    allowed, and save % by zone, plus the one-line "most goals allowed
    from X" insight -- see metrics/shots.py's goalie_zone_insight for the
    full noise-gate reasoning (within-team-only comparison, never
    league-wide). The insight is structured data (a zone key and the
    numbers behind it), not pre-written prose -- the site composes the
    actual sentence from config/labels.json plus the zone's own `label`
    (data/league_capabilities.json's shot_zones.zones), matching how
    every other computed tag in this pipeline works.
    """
    not_available = {
        "status": "not_available_for_league",
        "total_shots_faced": 0,
        "shots_placed": 0,
        "shots_unoriented": 0,
        "zones": [],
        "shots": [],
        "insight": {"status": "not_available_for_league", "zone": None},
    }
    if not shot_location_ok:
        return not_available

    shots_faced = [
        s for s in all_team_shots if s.goalie_id == player_id and s.outcome in SHOT_ON_GOAL_OUTCOMES
    ]
    if not shots_faced:
        return {
            "status": "no_shots_recorded",
            "total_shots_faced": 0,
            "shots_placed": 0,
            "shots_unoriented": 0,
            "zones": [],
            "shots": [],
            "insight": {"status": "too_few_shots_to_call", "zone": None},
        }

    # Same oriented-only filtering as _skater_shot_zones above -- see
    # its comment. `oriented_team_shots` (not just this goalie's own)
    # feeds goalie_zone_insight, which needs the WHOLE team's shots to
    # build its "other goalies" baseline; filtering it here, once,
    # keeps metrics/shots.py itself unaware of orientation (its input
    # contract stays "every shot already has a real zone").
    oriented_shots_faced = [s for s in shots_faced if s.zone is not None]
    oriented_team_shots = [s for s in all_team_shots if s.zone is not None]
    # Real-rink-graphic task (2026-12-23): the goalie page now plots his
    # own shots-faced as real dots on the SAME rink diagram a skater's
    # shots use (see NOT_ON_RINK_DIAGRAM_ZONE_KEYS/ShotDotRink.astro) --
    # a shot FACED by this goalie is already normalized so the
    # SHOOTER's attack direction (toward this goalie's own net) is
    # positive x, which is exactly the frame this rink diagram draws
    # in, so no per-role flip is needed here.
    plottable_shots_faced = [s for s in oriented_shots_faced if s.zone not in NOT_ON_RINK_DIAGRAM_ZONE_KEYS]

    zone_rows = goalie_zone_summary(oriented_shots_faced)
    insight = goalie_zone_insight(
        this_goalie_id=player_id,
        all_team_shots=oriented_team_shots,
        goalie_insight_config=goalie_insight_config,
    )
    return {
        "status": "ok",
        "total_shots_faced": len(shots_faced),
        "shots_placed": len(oriented_shots_faced),
        "shots_unoriented": len(shots_faced) - len(oriented_shots_faced),
        "zones": [
            {
                "zone": r.zone,
                "shots_faced": r.shots_faced,
                "goals_against": r.goals_against,
                "save_pct": r.save_pct,
            }
            for r in zone_rows
        ],
        "shots": [
            {
                "x_norm": s.x_norm,
                "y_norm": s.y_norm,
                "outcome": s.outcome,
                "strength_state": s.strength_state,
            }
            for s in plottable_shots_faced
        ],
        "insight": {
            "status": insight.status,
            "zone": insight.zone,
            "goals_against": insight.goals_against,
            "shots_faced": insight.shots_faced,
            "team_other_goalies_rate": insight.team_other_goalies_rate,
        },
    }


def _skater_shot_summary(
    player_id: int, all_team_shots: list[ShotEvent], *, shot_events_ok: bool
) -> dict[str, Any]:
    """Orientation-free shot summary (PWHL Phase 1, 2026-12-23): attempts/
    on-goal/goals/shooting% by strength state (ev/pp/pk/other), no
    zone/location needed -- see metrics/shots.py's
    `skater_shot_summary_by_strength`. Computed whenever
    `capabilities.shot_events` is true (both leagues, once a team has
    shots ingested); the site only RENDERS this for a league whose
    `capabilities.shot_location` is false (PWHL this round) -- NHL
    pages keep using the richer, already-shipped zone view instead, so
    this field's presence here is pure bookkeeping for NHL, not a
    behavior change.
    """
    not_available: dict[str, Any] = {
        "status": "not_available_for_league",
        "total_shots": 0,
        "by_strength": [],
    }
    if not shot_events_ok:
        return not_available

    own_shots = [s for s in all_team_shots if s.shooter_id == player_id]
    if not own_shots:
        return {**not_available, "status": "no_shots_recorded"}

    rows = skater_shot_summary_by_strength(own_shots)
    return {
        "status": "ok",
        "total_shots": len(own_shots),
        "by_strength": [
            {
                "strength_state": r.strength_state,
                "attempts": r.attempts,
                "on_goal": r.on_goal,
                "goals": r.goals,
                "shooting_pct": r.shooting_pct,
            }
            for r in rows
        ],
    }


def _goalie_shot_summary(
    player_id: int, all_team_shots: list[ShotEvent], *, shot_events_ok: bool
) -> dict[str, Any]:
    """Goalie counterpart of `_skater_shot_summary`: shots faced/goals
    against/save % by strength state, no zone/location needed.
    """
    not_available: dict[str, Any] = {
        "status": "not_available_for_league",
        "total_shots_faced": 0,
        "by_strength": [],
    }
    if not shot_events_ok:
        return not_available

    shots_faced = [
        s for s in all_team_shots if s.goalie_id == player_id and s.outcome in SHOT_ON_GOAL_OUTCOMES
    ]
    if not shots_faced:
        return {**not_available, "status": "no_shots_recorded"}

    rows = goalie_shot_summary_by_strength(shots_faced)
    return {
        "status": "ok",
        "total_shots_faced": len(shots_faced),
        "by_strength": [
            {
                "strength_state": r.strength_state,
                "shots_faced": r.shots_faced,
                "goals_against": r.goals_against,
                "save_pct": r.save_pct,
            }
            for r in rows
        ],
    }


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


#: Reason text for `game_entry.toi_unavailable_reason` -- the
#: `completeness.py`/module-docstring-item-2 "appearance with unknown
#: TOI" exception (currently only ever reachable for a PWHL skater; see
#: that module's docstring for why a goalie or an NHL skater can never
#: have a row with `toi_seconds is None` on disk at all). Plain,
#: pronoun-free language (this is pipeline-written text embedded
#: directly in the document, not resolved at site-render time the way
#: config/labels.json's `{he}`/`{she}` tokens are -- see CLAUDE.md's
#: "League-aware pronouns" entry) -- never implies the player didn't
#: play; the league's own peer table already counts this game toward
#: their season total.
TOI_UNAVAILABLE_REASON = (
    "This game is counted toward games played, to match the league's own count, but our "
    "own shift data has no usable ice-time row for this player this game -- time on ice "
    "is unknown for this one game and isn't counted toward per-60 rates or the confidence "
    "tier."
)


def _toi_unavailable_reason(row: dict[str, Any]) -> str | None:
    return TOI_UNAVAILABLE_REASON if "toi_seconds" in row and row.get("toi_seconds") is None else None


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
        "toi_unavailable_reason": _toi_unavailable_reason(row),
        "shots_against": None,
        "saves": None,
        "goals_against": None,
        "save_pct": None,
    }


def _goalie_game_entry(row: dict[str, Any]) -> dict[str, Any]:
    """Goalie counterpart of `_skater_game_entry` -- see its docstring.
    `toi_unavailable_reason` is included for the same flat-shape reason
    as every other field here, but is unreachable in practice: a goalie
    row with falsy TOI is filtered out before it ever reaches disk (see
    completeness.py's module docstring item 2), so `row.get("toi_seconds")`
    is never `None` here.
    """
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
        "toi_unavailable_reason": _toi_unavailable_reason(row),
        "shots_against": row.get("shots_against"),
        "saves": row.get("saves"),
        "goals_against": row.get("goals_against"),
        "save_pct": row.get("save_pct"),
    }


def _min_sample_key_for(stat_defs: list[dict[str, Any]]) -> str:
    keys = {sd["min_sample_key"] for sd in stat_defs}
    if len(keys) != 1:
        raise ValueError(f"expected exactly one min_sample_key across these stat definitions, got {keys}")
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

    This is the ESTABLISHED-tier pool -- unchanged by the early-read
    shrinkage feature. See `build_early_read_pool` below for the wider,
    shrunk-value pool used by the "early_read"/"settling" tiers.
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


def _qualifies_for_early_pool(
    player: dict[str, Any],
    *,
    position_group: str | None,
    min_exposure_field: str,
    min_exposure_value: float,
    min_games_value: int,
) -> bool:
    if position_group is not None and player.get("position_group") != position_group:
        return False
    if player.get("games_played", 0) < min_games_value:
        return False
    if player.get(min_exposure_field, 0) < min_exposure_value:
        return False
    return True


def resolve_prior_rate(
    established_pool: list[float],
    peer_players: list[dict[str, Any]],
    spec: RatioStatSpec,
    *,
    position_group: str | None,
    min_exposure_field: str,
    min_exposure_value: float,
    min_games_value: int,
) -> float | None:
    """The shrinkage PRIOR for one stat/position group: the mean of the
    ESTABLISHED (full min_sample) pool wherever that pool is non-empty
    -- anchoring the prior to players with a real, full season of
    evidence, never to other early-read players' own noisy numbers (see
    metrics/shrinkage.py's module docstring).

    FALLBACK, for the bootstrap edge case where literally nobody in this
    position group/role has cleared the established bar yet (only
    possible in the first handful of days of a brand-new league/
    season, never observed for NHL/PWHL's own real rosters once a
    season is any real distance in): the mean of every early-read-
    qualifying peer's own RAW (unshrunk) rate instead -- still
    well-defined without circularity, since it doesn't itself depend on
    a prior.

    None only if there is truly no qualifying peer data at all (an
    empty league/position group) -- callers must treat that as "no
    shrinkage possible for this stat right now," not substitute a
    silent zero.
    """
    established_mean = pool_mean(established_pool)
    if established_mean is not None:
        return established_mean
    raw_rates: list[float] = []
    for player in peer_players:
        if not _qualifies_for_early_pool(
            player,
            position_group=position_group,
            min_exposure_field=min_exposure_field,
            min_exposure_value=min_exposure_value,
            min_games_value=min_games_value,
        ):
            continue
        numerator_sum, denominator_sum = sum_components([player], spec)
        if denominator_sum > 0:
            raw_rates.append(round(numerator_sum / denominator_sum * spec.scale, 3))
    return pool_mean(raw_rates)


def build_early_read_pool(
    peer_players: list[dict[str, Any]],
    *,
    spec: RatioStatSpec,
    prior_rate: float | None,
    k_denominator_units: float,
    min_exposure_field: str,
    min_exposure_value: float,
    min_games_value: int,
    position_group: str | None = None,
) -> list[float]:
    """Every qualifying peer's OWN shrunk value for `spec`'s stat --
    the pool an "early_read"/"settling"-tier player's shrunk value gets
    percentile-ranked against (see `metrics/confidence.py`'s
    `tiered_percentile`). Qualifying means: at least `min_games_value`
    games played AND at least `min_exposure_value` of this role's
    exposure metric (`config/leagues.json`'s `early_read.min_exposure`)
    -- deliberately a much smaller bar than the established `pool`
    above, "just large enough to avoid garbage" (exclude a one-shift
    cameo or a zero-shot relief appearance), so early-read players are
    ranked against a real, broad peer group rather than a near-empty
    one. Each peer's OWN value in this pool is also shrunk (not their
    raw rate) -- so a peer who's also a thin early-read sample doesn't
    distort the pool with an unshrunk, noisy extreme either.

    `prior_rate=None` (no peer data at all to anchor a prior to) makes
    this an empty pool -- there's nothing sound to shrink toward.
    """
    if prior_rate is None:
        return []
    pool: list[float] = []
    for player in peer_players:
        if not _qualifies_for_early_pool(
            player,
            position_group=position_group,
            min_exposure_field=min_exposure_field,
            min_exposure_value=min_exposure_value,
            min_games_value=min_games_value,
        ):
            continue
        value = shrink_peer_row(player, spec, prior_rate=prior_rate, k_denominator_units=k_denominator_units)
        if value is None:
            continue
        pool.append(value)
    return pool


def build_shrinkage_pools(
    peer_players: list[dict[str, Any]],
    stat_defs: list[dict[str, Any]],
    *,
    peer_specs: dict[str, RatioStatSpec],
    established_pools: dict[str, list[float]],
    min_exposure_field: str,
    min_exposure_value: float,
    min_games_value: int,
    position_group: str | None = None,
) -> ShrinkagePools:
    """Build one `ShrinkagePools` for a position group (or a role, for
    goalies) -- one pass per rankable stat in `stat_defs`, each stat's
    `k`/unit read straight from its own `config/leagues.json` entry
    (`shrinkage_k`/`shrinkage_k_unit`) via
    `metrics.shrinkage.k_in_denominator_units`. Non-rankable stats
    (e.g. `giveaway_takeaway_diff`) are skipped entirely -- they never
    get a percentile of any kind, shrunk or otherwise.
    """
    prior_rates: dict[str, float | None] = {}
    early_pools: dict[str, list[float]] = {}
    k_units: dict[str, float] = {}
    for sd in stat_defs:
        if not sd.get("rankable"):
            continue
        key = sd["key"]
        spec = peer_specs[key]
        k_units[key] = k_in_denominator_units(sd["shrinkage_k"], sd["shrinkage_k_unit"])
        prior_rates[key] = resolve_prior_rate(
            established_pools.get(key, []),
            peer_players,
            spec,
            position_group=position_group,
            min_exposure_field=min_exposure_field,
            min_exposure_value=min_exposure_value,
            min_games_value=min_games_value,
        )
        early_pools[key] = build_early_read_pool(
            peer_players,
            spec=spec,
            prior_rate=prior_rates[key],
            k_denominator_units=k_units[key],
            min_exposure_field=min_exposure_field,
            min_exposure_value=min_exposure_value,
            min_games_value=min_games_value,
            position_group=position_group,
        )
    return ShrinkagePools(prior_rates=prior_rates, early_pools=early_pools, k_denominator_units=k_units)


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
    exactly like a stat whose field really does live in the file. The
    RAW fields these derive from (points/shots/hits/blocked_shots/
    games_played/toi_seconds) are untouched, so `metrics.shrinkage`'s
    `PEER_RATE_SPECS` (which reads those raw fields directly) works
    identically on an augmented or un-augmented row.
    """
    augmented = []
    for p in peer_players:
        row = dict(p)
        games_played = p.get("games_played") or 0
        row["toi_per_game"] = p["toi_seconds"] / games_played if games_played > 0 else None
        for stat_key, raw_field in PER_GAME_RAW_FIELD.items():
            raw_value = p.get(raw_field)
            row[stat_key] = (
                round(raw_value / games_played, 3) if games_played > 0 and raw_value is not None else None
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
    league: str,
    season_value: float | None,
    rolling_value: float | None,
    season_with_team_value: float | None,
    rolling_games_count: int,
    window_toi_seconds: int,
    confidence_tier: ConfidenceTier,
    shrunk_season_value: float | None,
    pool: list[float],
    early_pool: list[float],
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

    # Confidence-tier-aware percentile (metrics/confidence.py's
    # tiered_percentile is the ONE function both the established path
    # (raw value vs. raw pool -- bit-for-bit what this codebase has
    # always done) and the early-read/settling path (shrunk value vs.
    # the broader early-read pool) go through, so the two can never
    # silently diverge in how a tier maps to a number.
    percentile: float | None = None
    if not rankable:
        status = "unranked"
    elif confidence_tier == TIER_INSUFFICIENT:
        status = "limited_sample"
    else:
        percentile = tiered_percentile(
            tier=confidence_tier,
            raw_value=season_value,
            established_pool=pool,
            shrunk_value=shrunk_season_value,
            early_pool=early_pool,
            higher_is_better=higher_is_better,
        )
        if confidence_tier == TIER_ESTABLISHED:
            status = "ranked" if percentile is not None else "no_data"
        else:
            # "settling" or "early_read" -- a real percentile, built
            # from a shrunk estimate rather than the raw value, always
            # paired with confidence_tier so a reader knows why.
            status = "early_read" if percentile is not None else "no_data"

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
            league=league,
        )
        career_baseline = (career_doc or {}).get("baselines", {}).get(key)

    # The last-10-vs-season/season-vs-career "change" claims
    # (form/trend/career) are NEVER early-read-eligible -- they keep
    # exactly the same meets_min_sample-equivalent gate they always
    # had (classify_season_form's own `meets_min_sample` param below is
    # literally `confidence_tier == TIER_ESTABLISHED`, nothing looser).
    # See the early-read task's own "keep the noise gates for CHANGE
    # claims unchanged" instruction and metrics/confidence.py's module
    # docstring.
    season_form: FormResult = classify_season_form(
        category=stat_def["category"],
        stat_status=status,
        meets_min_sample=confidence_tier == TIER_ESTABLISHED,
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
        "confidence_tier": confidence_tier if rankable else "not_applicable",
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
    league: str,
    window_toi_seconds: int,
    confidence_tier: ConfidenceTier,
    pool: list[float],
    early_pool: list[float],
    prior_rate: float | None,
    k_denominator_units: float,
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
        # DIRECTION_LABELS or career_direction_labels()), so no noise
        # estimate is needed -- there's no RatioStatSpec for a raw
        # differential anyway. Not rankable either, so it never reaches
        # the shrinkage path -- no shrunk value to compute.
        spec = None
        rolling_noise = None
        season_noise = None
        shrunk_season_value = None
    else:
        spec = SKATER_RATE_SPECS[key]
        rolling_value = ratio_of_sums(rolling_games, spec)
        season_with_team_value = ratio_of_sums(season_games, spec)
        rolling_noise = rolling_window_noise_estimate(rolling_games, spec)
        season_noise = rolling_window_noise_estimate(season_games, spec)
        shrunk_season_value = (
            shrink_peer_row(
                peer_row, PEER_RATE_SPECS[key], prior_rate=prior_rate, k_denominator_units=k_denominator_units
            )
            if prior_rate is not None
            else None
        )

    return _build_stat_entry(
        stat_def,
        league=league,
        season_value=season_value,
        rolling_value=rolling_value,
        season_with_team_value=season_with_team_value,
        rolling_games_count=len(rolling_games),
        window_toi_seconds=window_toi_seconds,
        confidence_tier=confidence_tier,
        shrunk_season_value=shrunk_season_value,
        pool=pool,
        early_pool=early_pool,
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
    league: str,
    window_toi_seconds: int,
    confidence_tier: ConfidenceTier,
    pool: list[float],
    early_pool: list[float],
    prior_rate: float | None,
    k_denominator_units: float,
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
    shrunk_season_value = (
        shrink_peer_row(
            peer_row,
            GOALIE_PEER_RATE_SPECS[key],
            prior_rate=prior_rate,
            k_denominator_units=k_denominator_units,
        )
        if prior_rate is not None
        else None
    )

    return _build_stat_entry(
        stat_def,
        league=league,
        season_value=season_value,
        rolling_value=rolling_value,
        season_with_team_value=season_with_team_value,
        rolling_games_count=len(rolling_games),
        window_toi_seconds=window_toi_seconds,
        confidence_tier=confidence_tier,
        shrunk_season_value=shrunk_season_value,
        pool=pool,
        early_pool=early_pool,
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


def _attach_impact(scope: dict[str, Any] | None, *, league: str, team: str, player_id: int) -> None:
    """Mutates one deployment scope dict in place, adding its `impact`
    sub-block (deployment-card new-insights task, 2026-12-23) -- the
    on-ice-vs-off-ice and with/without-top-linemate shot-attempt splits
    from metrics/impact.py. A no-op when `scope` is None (no_shift_data_
    for_player/not_applicable/not_available_for_league callers never
    reach this) or when `league_config.line_effectiveness_supported` is
    False for this league (same two data dependencies -- shift + shot --
    that feature already gates on; no separate capability flag needed).
    """
    if scope is None:
        return
    if not line_effectiveness_supported(league):
        scope["impact"] = {
            "on_ice": {
                "status": "not_available_for_league",
                "games_used": None,
                "confidence_tier": None,
                "on_ice": None,
                "off_ice": None,
            },
            "with_without_top_linemate": {
                "status": "not_available_for_league",
                "games_used": None,
                "mate_player_id": None,
                "confidence_tier": None,
                "with_mate": None,
                "without_mate": None,
            },
        }
        return
    top_mate_id = scope["top_linemates_5v5"][0]["player_id"] if scope["top_linemates_5v5"] else None
    scope["impact"] = compute_player_impact(
        league,
        team,
        player_id,
        scope["game_ids_with_shift_data"],
        top_mate_id=top_mate_id,
        min_strength_segment_seconds=min_strength_segment_seconds(league),
        impact_config=on_ice_impact_config(league),
        line_effectiveness_config=line_effectiveness_config(league),
    )


def _deployment_field(
    *, role: str, player_id: int, lines_result: TeamLinesAndDeployment | None, league: str, team: str
) -> dict[str, Any]:
    """One player's `deployment` field (linemates/role/TOI split from
    metrics/lines.py's shift-based aggregation), in the same honest-
    status-enum shape `shot_zones`/`style` already use -- see
    metrics/lines.py's module docstring for the underlying "games with
    shift data, not every game" honesty contract this field must never
    obscure.

    - `"not_applicable"`: this player is a goalie -- shift intervals are
      skater-only by construction (metrics/deployment.py excludes
      goalies upstream), so there is no deployment concept for a
      goalie at all, the same way streaks' own `not_applicable` works.
    - `"not_available_for_league"`: `league_config.deployment_supported`
      is False for this league (doesn't happen for NHL/PWHL today, both
      true -- defensive for a future league).
    - `"no_shift_data_for_player"`: this league supports deployment and
      has SOME games with shift data, but not one of them has this
      specific player on the ice (a very recent call-up whose only
      games are all outside the current shift-data cut, most likely) --
      the team-level cut (`games_with_shift_data`/`games_played`/
      `through_date`) is still reported, just with `season`/`last_n`
      both null rather than a fabricated empty block.
    - `"ok"`: real data, `season` always present, `last_n` present only
      when there are MORE than window_games games with shift data (so
      it's a genuine, distinct subset) -- see metrics/lines.py's
      compute_team_lines_and_deployment for the last-N game-selection
      fix (2026-12-23: the last window_games games WITH shift data,
      never an all-or-nothing check against the full schedule).
      `latest_game_date` is this team's most recently PLAYED game
      regardless of shift coverage, so the site can flag when even the
      most recent available window still runs behind the real
      schedule.
    """
    if role == "goalie":
        return {
            "status": "not_applicable",
            "games_with_shift_data": None,
            "games_played": None,
            "through_date": None,
            "latest_game_date": None,
            "season": None,
            "last_n": None,
        }
    if lines_result is None:
        return {
            "status": "not_available_for_league",
            "games_with_shift_data": None,
            "games_played": None,
            "through_date": None,
            "latest_game_date": None,
            "season": None,
            "last_n": None,
        }
    team_season = lines_result.team_lines_document["season"]
    latest_game_date = lines_result.team_lines_document["latest_game_date"]
    entry = lines_result.deployment_by_player.get(player_id)
    if entry is None:
        return {
            "status": "no_shift_data_for_player",
            "games_with_shift_data": team_season["games_with_shift_data"],
            "games_played": team_season["games_played"],
            "through_date": team_season["through_date"],
            "latest_game_date": latest_game_date,
            "season": None,
            "last_n": None,
        }
    season_scope = entry["season"]
    last_n_scope = entry.get("last_n")
    _attach_impact(season_scope, league=league, team=team, player_id=player_id)
    _attach_impact(last_n_scope, league=league, team=team, player_id=player_id)
    return {
        "status": "ok",
        "games_with_shift_data": entry["games_with_shift_data"],
        "games_played": entry["games_played"],
        "through_date": entry["through_date"],
        "latest_game_date": entry.get("latest_game_date", latest_game_date),
        "season": season_scope,
        "last_n": last_n_scope,
    }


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
    shrinkage: ShrinkagePools | None = None,
    career_doc: dict[str, Any] | None = None,
    career_fetch_failed: bool = False,
    labels_config: dict[str, Any] | None = None,
    game_docs_by_id: dict[int, dict[str, Any]] | None = None,
    all_team_shots: list[ShotEvent] | None = None,
    lines_result: TeamLinesAndDeployment | None = None,
    bio: BioFields | None = None,
    team: str = "DET",
) -> dict[str, Any]:
    # Loaded from the real, committed config/labels.json by default --
    # same convention as stat_definitions(league) reading the real
    # config/leagues.json, so existing callers/tests don't need to pass
    # this explicitly. Only tests that want to assert on specific label
    # text (or avoid touching the filesystem) pass a fixture dict.
    labels_config = labels_config if labels_config is not None else load_labels_config()
    # Tests that don't care about early-read shrinkage (most of the
    # existing suite) can omit `shrinkage` entirely -- an empty one
    # behaves exactly like "no peer data for shrinkage," which, applied
    # to a player who clears the ESTABLISHED bar, changes nothing (the
    # established path never looks at `shrinkage` at all), and applied
    # to a player who doesn't, correctly reports "no_data" rather than
    # silently fabricating a prior from nothing.
    shrinkage = shrinkage if shrinkage is not None else ShrinkagePools({}, {}, {})

    actual_sample = peer_row.get(min_sample_field, 0)
    early_cfg = early_read_config(league)
    early_floor = early_cfg["min_exposure"].get(early_cfg_metric_key(min_sample_field))
    min_games_floor = early_cfg["min_games_played"]
    settling_fraction = early_cfg["settling_exposure_fraction"]

    window_size = league_window_games(league)
    rate_form_ok = rate_form_supported(league)
    style_ok = style_supported(league)
    career_ok = career_supported(league)
    rolling_games = own_games[-window_size:]
    window_toi_seconds = sum(g.get("toi_seconds") or 0 for g in rolling_games)
    multi_team_season = "," in peer_row["team"]

    # Jersey-numbers task (2026-12-23): the most recent game this player
    # appeared in for this team already carries his sweater number
    # (sources/nhl.py's sweaterNumber / sources/pwhl.py's jersey_number,
    # both already parsed into every own_games row's own
    # `sweater_number` field -- no new fetch for either league). `None`
    # when he genuinely has none on file for his most recent game (the
    # feed itself didn't report one) or has no own_games at all.
    jersey_number = own_games[-1].get("sweater_number") if own_games else None

    # Bio task (2026-12-23): tests/callers that don't care about bio
    # (most of the existing suite) can omit it entirely -- an absent
    # bio behaves exactly like "not fetched yet," the same honest null
    # state a brand-new player genuinely has (see metrics/bio.py).
    bio = bio if bio is not None else BioFields(height_in=None, weight_lb=None, shoots_catches=None)

    # Season-scope confidence tier (role-level: every stat a skater/
    # goalie has reuses the SAME one qualification metric -- see
    # config/leagues.json's `_min_sample_reuse_note` -- so this is
    # computed once per player, not once per stat). Below
    # `early_cfg.min_games_played` games with this team, there isn't
    # even an early read -- "games played" is checked explicitly, not
    # just inferred from a nonzero exposure value, so the floor means
    # what config/leagues.json's own note says it means.
    if len(own_games) < min_games_floor or early_floor is None:
        season_tier = TIER_INSUFFICIENT
    else:
        season_tier = classify_confidence_tier(
            actual_sample,
            floor=early_floor,
            established_threshold=min_sample_value,
            settling_fraction=settling_fraction,
        )
    meets_min_sample = season_tier == TIER_ESTABLISHED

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

    # Shot-location zones (Phase 2, 2026-12-22): see metrics/shots.py and
    # the _skater_shot_zones/_goalie_shot_zones helpers above. Honest
    # "not available for this league yet" when capabilities.shot_location
    # is False; "no shots recorded" when it's True but shots haven't been
    # ingested for this team (e.g. PWHL, not wired up this round) or this
    # specific player genuinely has none on file -- never a silently
    # empty/missing section.
    shot_location_ok = capabilities(league).get("shot_location", False)
    # Orientation-free shots-by-strength summary (PWHL Phase 1,
    # 2026-12-23): a separate capability from shot_location, since a
    # league can have real shot events without zone/orientation
    # derivation (PWHL this round) -- see _skater_shot_summary's
    # docstring.
    shot_events_ok = capabilities(league).get("shot_events", False)
    team_shots = all_team_shots or []
    if role == "skater":
        shot_zones = _skater_shot_zones(player_id, team_shots, shot_location_ok=shot_location_ok)
        shot_summary = _skater_shot_summary(player_id, team_shots, shot_events_ok=shot_events_ok)
    else:
        goalie_insight_config = shot_zones_config(league)["goalie_insight"] if shot_location_ok else {}
        shot_zones = _goalie_shot_zones(
            player_id,
            team_shots,
            shot_location_ok=shot_location_ok,
            goalie_insight_config=goalie_insight_config,
        )
        shot_summary = _goalie_shot_summary(player_id, team_shots, shot_events_ok=shot_events_ok)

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
                league=league,
                window_toi_seconds=window_toi_seconds,
                confidence_tier=season_tier,
                pool=pools.get(sd["key"], []),
                early_pool=shrinkage.early_pools.get(sd["key"], []),
                prior_rate=shrinkage.prior_rates.get(sd["key"]),
                k_denominator_units=shrinkage.k_denominator_units.get(sd["key"], 0.0),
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

        # Window-scope (last10 style) confidence tier -- a SEPARATE tier
        # from the season one above, since a rolling window of games is
        # never as large a sample as a season even once it's "full."
        # The established threshold here is style.py's own
        # MIN_STYLE_WINDOW_TOI_SECONDS (today's pre-existing "is this
        # window big enough to trust at all" bar), not the season
        # min_sample -- reusing the SAME small floor/settling_fraction
        # from config, since it's the same "avoid garbage" question
        # applied to a window instead of a season. Below
        # `early_cfg.min_games_played` games IN THE WINDOW, there's no
        # read at all (practically only possible at 0 games, since a
        # player only has a document at all once he has >= 1 game).
        if len(rolling_games) < min_games_floor or early_floor is None:
            last10_style_tier = TIER_INSUFFICIENT
        else:
            last10_style_tier = classify_confidence_tier(
                window_toi_seconds,
                floor=early_floor,
                established_threshold=MIN_STYLE_WINDOW_TOI_SECONDS,
                settling_fraction=settling_fraction,
            )

        # Style archetypes are v1-disabled for a league without
        # capabilities.style (see metrics/style.py's
        # not_available_for_league_style) -- independent of rate_form_ok/
        # career_ok (Phase C split these apart; PWHL now has style=True).
        style = (
            build_skater_style(
                peer_row=peer_row,
                pools=pools,
                rolling_games=rolling_games,
                season_tier=season_tier,
                window_tier=last10_style_tier,
                prior_rates=shrinkage.prior_rates,
                early_pools=shrinkage.early_pools,
                k_denominator_units=shrinkage.k_denominator_units,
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
        season_games = [_skater_game_entry(g) for g in own_games]
    else:
        streaks_result = not_applicable_streaks()
        last10_style_tier = "not_applicable"
        stats = [
            _goalie_stat_entry(
                sd,
                peer_row,
                rolling_games,
                own_games,
                league=league,
                window_toi_seconds=window_toi_seconds,
                confidence_tier=season_tier,
                pool=pools.get(sd["key"], []),
                early_pool=shrinkage.early_pools.get(sd["key"], []),
                prior_rate=shrinkage.prior_rates.get(sd["key"]),
                k_denominator_units=shrinkage.k_denominator_units.get(sd["key"], 0.0),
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
        season_games = [_goalie_game_entry(g) for g in own_games]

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
        "jersey_number": jersey_number,
        "height_in": bio.height_in,
        "weight_lb": bio.weight_lb,
        "shoots_catches": bio.shoots_catches,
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
        "confidence": {
            "season": {"tier": season_tier, "games_played": len(own_games)},
            "last10_style": {
                "tier": last10_style_tier,
                "games_played": len(rolling_games) if role == "skater" else 0,
            },
        },
        "last10_window": last10_window,
        "last10_totals": last10_totals,
        "season_totals_with_team": season_totals_with_team,
        "last10_games": last10_games,
        # Full-season game-by-game log (player-page rebalance task,
        # 2026-12-23) -- the site shows the most recent 10 of these
        # always, the rest inside a native <details> "Show all N games"
        # (no JS). Same _skater_game_entry/_goalie_game_entry row shape
        # as last10_games, just unsliced (own_games, not
        # own_games[-window_size:]) -- oldest first, same convention as
        # last10_games.
        "season_games": season_games,
        "data_source": data_source,
        "generated_at": generated_at,
        "stats": stats,
        "style": style,
        "headline_form": headline_form,
        "streaks": streaks_result.to_dict(),
        "shot_zones": shot_zones,
        "shot_summary": shot_summary,
        "deployment": _deployment_field(
            role=role, player_id=player_id, lines_result=lines_result, league=league, team=team
        ),
    }


def early_cfg_metric_key(min_sample_field: str) -> str:
    """`min_sample_field` (the PEER ROW field name, e.g. "toi_seconds"/
    "shots_against") -> the matching key in `config/leagues.json`'s
    `min_sample`/`early_read.min_exposure` blocks (e.g.
    "skater_toi_seconds"/"goalie_shots_against") -- the inverse of
    `MIN_SAMPLE_KEY_TO_PEER_FIELD` above, kept as its own small lookup
    rather than re-deriving it, since more than one `min_sample_key`
    could in principle map to the same peer field.
    """
    inverse = {v: k for k, v in MIN_SAMPLE_KEY_TO_PEER_FIELD.items()}
    return inverse[min_sample_field]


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
    early_cfg = early_read_config(league)

    game_docs = load_team_game_documents(league, team)
    skater_rows, goalie_rows = collect_player_game_rows(game_docs)
    # Keyed by game_id so style.py can pull "every OTHER DET skater's
    # row in this exact game" for the relative plus/minus check, for
    # whatever set of game_ids happen to fall in a given player's own
    # rolling window (which can differ player to player -- a healthy
    # scratch or an injury means his own last-10 isn't the same 10
    # calendar games as a teammate's).
    game_docs_by_id = {doc["game_id"]: doc for doc in game_docs}
    all_team_shots = load_team_shots_documents(league, team)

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
    appearance_unknown_toi: list[FlaggedAppearance] = []
    if check_completeness:
        appearance_unknown_toi = check_player_games_reconciliation(
            skater_rows_by_player=skater_rows,
            goalie_rows_by_player=goalie_rows,
            skater_peers_by_id=skater_peers_by_id,
            goalie_peers_by_id=goalie_peers_by_id,
            skater_requires_toi=capabilities(league)["skater_game_level_toi"],
        )
        for flagged_appearance in appearance_unknown_toi:
            print(
                "[wingdex-pipeline] WARNING: "
                f"{flagged_appearance.role} {flagged_appearance.name} "
                f"(id={flagged_appearance.player_id}) is counted as having appeared in game "
                f"{flagged_appearance.game_id} to match the league's own games-played total, "
                "but our own shift data has no usable ice-time row for her/him that game -- "
                "time on ice for this one game is unknown and excluded from her/his TOI-based "
                "rates and confidence tier. This does NOT fail the run; see "
                "completeness.py's module docstring item 2."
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
    skater_min_field = MIN_SAMPLE_KEY_TO_PEER_FIELD[skater_min_key] if skater_min_key else "toi_seconds"
    goalie_min_field = MIN_SAMPLE_KEY_TO_PEER_FIELD[goalie_min_key] if goalie_min_key else "shots_against"
    skater_early_floor = early_cfg["min_exposure"].get(skater_min_key) if skater_min_key else None
    goalie_early_floor = early_cfg["min_exposure"].get(goalie_min_key) if goalie_min_key else None
    early_min_games = early_cfg["min_games_played"]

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

    # Early-read shrinkage pools (metrics/shrinkage.py/confidence.py) --
    # one ShrinkagePools per position group/role, built once here (same
    # "once per run, not once per player" shape as forward_pools/
    # defense_pools/goalie_pools above). Skipped entirely (left empty)
    # if this league's early_read floor for this role is unset --
    # doesn't happen for NHL/PWHL today, both set real numbers, but
    # defensive rather than assuming every future league config will.
    forward_shrinkage = (
        build_shrinkage_pools(
            skater_peers_augmented,
            skater_stat_defs,
            peer_specs=PEER_RATE_SPECS,
            established_pools=forward_pools,
            min_exposure_field=skater_min_field,
            min_exposure_value=skater_early_floor,
            min_games_value=early_min_games,
            position_group="forward",
        )
        if skater_early_floor is not None
        else ShrinkagePools({}, {}, {})
    )
    defense_shrinkage = (
        build_shrinkage_pools(
            skater_peers_augmented,
            skater_stat_defs,
            peer_specs=PEER_RATE_SPECS,
            established_pools=defense_pools,
            min_exposure_field=skater_min_field,
            min_exposure_value=skater_early_floor,
            min_games_value=early_min_games,
            position_group="defense",
        )
        if skater_early_floor is not None
        else ShrinkagePools({}, {}, {})
    )
    goalie_shrinkage = (
        build_shrinkage_pools(
            goalie_peer_doc["players"],
            goalie_stat_defs,
            peer_specs=GOALIE_PEER_RATE_SPECS,
            established_pools=goalie_pools,
            min_exposure_field=goalie_min_field,
            min_exposure_value=goalie_early_floor,
            min_games_value=early_min_games,
            position_group=None,
        )
        if goalie_early_floor is not None
        else ShrinkagePools({}, {}, {})
    )

    generated_at = now_iso()
    labels_config = load_labels_config()
    # Deployment (Phase 3, linemates/lines): built ONCE per run, read
    # back entirely from already-ingested shift documents (zero live
    # calls -- see metrics/lines.py's module docstring). None for a
    # league without capabilities.deployment (not NHL/PWHL today), in
    # which case every player's own `deployment` field below reads
    # "not_available_for_league" rather than this function trying (and
    # failing) to compute real data for a league with no shift
    # ingestion wired up at all.
    lines_result = (
        compute_team_lines_and_deployment(
            league, team, min_strength_segment_seconds=min_strength_segment_seconds(league)
        )
        if deployment_supported(league)
        else None
    )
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

    # Bio task (2026-12-23): same non-blocking, write-once-and-reuse
    # shape as career above, just never gated by a capability flag --
    # every league gets bio, both already fetched by now for every
    # player this pipeline has ever tracked (see metrics/bio.py's
    # module docstring for why coverage converges over several runs
    # rather than all at once for a brand-new player).
    tracked_ids = list(skater_rows) + list(goalie_rows)
    if league == "nhl":
        bio_by_player_id = ensure_nhl_bio(
            source, team=team, tracked_player_ids=tracked_ids, fetched_at=generated_at
        )
    else:
        bio_by_player_id = ensure_pwhl_bio(source, tracked_player_ids=tracked_ids, fetched_at=generated_at)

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
        shrinkage = forward_shrinkage if peer_row["position_group"] == "forward" else defense_shrinkage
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
            shrinkage=shrinkage,
            career_doc=career_docs.get(player_id),
            career_fetch_failed=player_id in career_failed_ids,
            labels_config=labels_config,
            game_docs_by_id=game_docs_by_id,
            all_team_shots=all_team_shots,
            lines_result=lines_result,
            bio=bio_by_player_id.get(player_id),
            team=team,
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
            shrinkage=goalie_shrinkage,
            career_doc=career_docs.get(player_id),
            career_fetch_failed=player_id in career_failed_ids,
            labels_config=labels_config,
            all_team_shots=all_team_shots,
            lines_result=lines_result,
            bio=bio_by_player_id.get(player_id),
            team=team,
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
        appearance_unknown_toi=appearance_unknown_toi,
    )
