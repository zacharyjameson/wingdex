"""Shot-location zone aggregation (Phase 2, shot/goalie-zone task,
2026-12-22): turns a list of normalized `ShotEvent`s (models.py) --
already shooter-team-attacks-positive-x normalized by sources/nhl.py's
`normalize_shot_coords`/sources/pwhl.py's equivalent -- into the
per-player numbers the site actually renders. Everything here is pure
(no I/O, no network): the fetch/parse/normalize step lives in
sources/nhl.py and sources/pwhl.py; this module only aggregates
already-normalized events.

**No ranking, no percentile, no shrinkage here.** A shot-zone share or
a shooting percentage is a descriptive count, not a stat ranked
against position peers -- the existing confidence-tier badge shown
next to a player's shot-zone section on the site is the SAME
`player.confidence.season` tier already computed for everything else on
that player's page (metrics/confidence.py), not a new one invented for
shots. This module never touches that machinery.

**The one piece of actual inference here is the goalie zone insight**
("most goals allowed from the left circle"), and it is deliberately
conservative: a zone is only named when (1) the goalie faced at least
`min_shots_per_zone` shots there this season, (2) his own total
goals-against is at least `min_goals_for_insight` (a near-zero total
can't support any zone claim at all), and (3) his goals-against RATE in
that zone clears `noise_threshold_se_multiplier` standard errors above
his own team's OTHER goalies' rate in the same zone -- a binomial
standard-error comparison, the same 2.0-SE convention
`metrics/trend.py`'s `NOISE_THRESHOLD_SE_MULTIPLIER` already uses for
noise-gating a rolling-window trend claim. **Never a league-wide
comparison** -- this pipeline only ingests the team we follow's own
games, so "the rest of the league" isn't data we have, only "this
team's other goalies." If a team has no second goalie with enough
shots in a zone, or this goalie's own sample is too small, the honest
status is "too few shots to call," never a guessed zone.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.models import ShotEvent

OUTCOME_GOAL = "goal"
OUTCOME_SAVE = "save"
OUTCOME_MISS = "miss"
OUTCOME_BLOCK = "block"

# A shot ON GOAL, for save-percentage purposes, is a goal or a save --
# a missed shot or a blocked shot never reached the goalie, so neither
# counts as a "shot faced."
SHOT_ON_GOAL_OUTCOMES = (OUTCOME_GOAL, OUTCOME_SAVE)

STATUS_OK = "ok"
STATUS_TOO_FEW_SHOTS = "too_few_shots_to_call"


def zone_for(x_norm: float, y_norm: float, zones_config: dict[str, Any]) -> str:
    """First-match-wins lookup against `config/leagues.json`'s per-league
    `shot_zones.zones` list (already validated to always include a
    catch-all with wide-enough bounds, see league_capabilities.schema.json) --
    see shot_zones_config() in league_config.py for the loader this reads
    the output of.
    """
    for zone in zones_config["zones"]:
        if zone["x_min"] <= x_norm <= zone["x_max"] and zone["y_min"] <= y_norm <= zone["y_max"]:
            return zone["key"]
    # Defensive only: the schema requires at least one zone and config
    # always defines a catch-all with very wide bounds, so this should
    # be unreachable against a valid config.
    return zones_config["zones"][-1]["key"]


@dataclass(frozen=True)
class ZoneCount:
    zone: str
    shots: int  # shot attempts in this zone (goal + save + miss + block)
    goals: int
    shooting_pct: float | None  # goals / shots_on_goal_in_zone, None if 0 shots-on-goal in zone


def skater_zone_summary(shots: list[ShotEvent]) -> list[ZoneCount]:
    """One row per zone that has at least one shot ATTEMPT (goal, save,
    miss, or block) by this skater -- a zone with zero attempts is
    simply omitted, never shown as a false zero. `shooting_pct` is
    goals divided by shots **on goal** in that zone (goal + save,
    matching every other shooting-percentage convention in this
    pipeline -- a blocked or missed shot was never a chance to score on
    that specific attempt), not goals / all attempts.
    """
    by_zone: dict[str, list[ShotEvent]] = {}
    for s in shots:
        by_zone.setdefault(s.zone, []).append(s)

    rows = []
    for zone, zone_shots in by_zone.items():
        goals = sum(1 for s in zone_shots if s.outcome == OUTCOME_GOAL)
        on_goal = sum(1 for s in zone_shots if s.outcome in SHOT_ON_GOAL_OUTCOMES)
        shooting_pct = round(goals / on_goal, 4) if on_goal > 0 else None
        rows.append(ZoneCount(zone=zone, shots=len(zone_shots), goals=goals, shooting_pct=shooting_pct))
    rows.sort(key=lambda r: r.shots, reverse=True)
    return rows


def shot_type_split(shots: list[ShotEvent]) -> list[dict[str, Any]]:
    """Overall shot-type counts (wrist/slap/snap/etc.) across every
    attempt, independent of zone -- "shot-type split," not a per-zone
    breakdown. `None`/unknown shot types are grouped under "unknown"
    rather than silently dropped.
    """
    counts: dict[str, int] = {}
    for s in shots:
        key = s.shot_type or "unknown"
        counts[key] = counts.get(key, 0) + 1
    total = len(shots)
    rows = [
        {"shot_type": k, "attempts": v, "share": round(v / total, 4) if total else None}
        for k, v in counts.items()
    ]
    rows.sort(key=lambda r: r["attempts"], reverse=True)
    return rows


@dataclass(frozen=True)
class GoalieZoneCount:
    zone: str
    shots_faced: int
    goals_against: int
    save_pct: float | None


def goalie_zone_summary(shots_faced_by_this_goalie: list[ShotEvent]) -> list[GoalieZoneCount]:
    """Shots FACED (goal + save only -- a block/miss was never a shot
    this goalie had to stop) by zone, for one goalie. Caller is
    responsible for filtering `shots` down to `goalie_id == this
    goalie` and outcome in SHOT_ON_GOAL_OUTCOMES before calling this --
    kept as a plain list-in, so the same filtering helper
    (`_shots_faced_by`) below is reused by both the summary and the
    insight check.
    """
    by_zone: dict[str, list[ShotEvent]] = {}
    for s in shots_faced_by_this_goalie:
        by_zone.setdefault(s.zone, []).append(s)

    rows = []
    for zone, zone_shots in by_zone.items():
        goals_against = sum(1 for s in zone_shots if s.outcome == OUTCOME_GOAL)
        shots_faced = len(zone_shots)
        save_pct = round(1 - goals_against / shots_faced, 4) if shots_faced > 0 else None
        rows.append(
            GoalieZoneCount(
                zone=zone, shots_faced=shots_faced, goals_against=goals_against, save_pct=save_pct
            )
        )
    rows.sort(key=lambda r: r.shots_faced, reverse=True)
    return rows


def _shots_faced_by(shots: list[ShotEvent], goalie_id: int) -> list[ShotEvent]:
    return [s for s in shots if s.goalie_id == goalie_id and s.outcome in SHOT_ON_GOAL_OUTCOMES]


# --- Orientation-free shot summary (PWHL Phase 1, 2026-12-23) ------
#
# `skater_zone_summary`/`goalie_zone_summary` above need a real zone
# (and therefore real x_norm/y_norm orientation) on every shot --
# never true for PWHL yet (docs/DATA-SOURCES.md 2.12.3/2.13). These two
# functions need neither: they key purely on `strength_state`, which
# IS available for any league with real shot events (`capabilities.
# shot_events`), orientation or not. Also computed for NHL (which has
# both this AND the zone view) -- the site only renders this one when
# `capabilities.shot_location` is false, so NHL's own pages are
# unaffected; see player_metrics.py's `_skater_shot_summary`/
# `_goalie_shot_summary`.

ALL_STRENGTH_STATES = ("ev", "pp", "pk", "other")


def _strength_state_sort_key(row: Any) -> int:
    try:
        return ALL_STRENGTH_STATES.index(row.strength_state)
    except ValueError:
        return 99


@dataclass(frozen=True)
class StrengthStateCount:
    strength_state: str
    attempts: int  # goal + save + miss + block
    on_goal: int  # goal + save
    goals: int
    shooting_pct: float | None  # goals / on_goal, None if on_goal == 0


def skater_shot_summary_by_strength(shots: list[ShotEvent]) -> list[StrengthStateCount]:
    """One row per strength state that has at least one shot ATTEMPT by
    this skater -- a state with zero attempts is simply omitted, never
    a false zero (same convention as `skater_zone_summary`).
    """
    by_state: dict[str, list[ShotEvent]] = {}
    for s in shots:
        by_state.setdefault(s.strength_state, []).append(s)

    rows = []
    for state, state_shots in by_state.items():
        goals = sum(1 for s in state_shots if s.outcome == OUTCOME_GOAL)
        on_goal = sum(1 for s in state_shots if s.outcome in SHOT_ON_GOAL_OUTCOMES)
        shooting_pct = round(goals / on_goal, 4) if on_goal > 0 else None
        rows.append(
            StrengthStateCount(
                strength_state=state,
                attempts=len(state_shots),
                on_goal=on_goal,
                goals=goals,
                shooting_pct=shooting_pct,
            )
        )
    rows.sort(key=_strength_state_sort_key)
    return rows


@dataclass(frozen=True)
class GoalieStrengthStateCount:
    strength_state: str
    shots_faced: int
    goals_against: int
    save_pct: float | None


def goalie_shot_summary_by_strength(
    shots_faced_by_this_goalie: list[ShotEvent],
) -> list[GoalieStrengthStateCount]:
    """Shots FACED (goal + save only, same convention as
    `goalie_zone_summary`) by strength state, for one goalie. Caller
    filters `shots` down to this goalie first (`_shots_faced_by`).
    """
    by_state: dict[str, list[ShotEvent]] = {}
    for s in shots_faced_by_this_goalie:
        by_state.setdefault(s.strength_state, []).append(s)

    rows = []
    for state, state_shots in by_state.items():
        goals_against = sum(1 for s in state_shots if s.outcome == OUTCOME_GOAL)
        shots_faced = len(state_shots)
        save_pct = round(1 - goals_against / shots_faced, 4) if shots_faced > 0 else None
        rows.append(
            GoalieStrengthStateCount(
                strength_state=state,
                shots_faced=shots_faced,
                goals_against=goals_against,
                save_pct=save_pct,
            )
        )
    rows.sort(key=_strength_state_sort_key)
    return rows


def _binomial_se(goals: int, shots: int) -> float | None:
    if shots <= 0:
        return None
    p = goals / shots
    return math.sqrt(p * (1 - p) / shots)


@dataclass(frozen=True)
class GoalieZoneInsight:
    status: str  # STATUS_OK | STATUS_TOO_FEW_SHOTS
    zone: str | None
    goals_against: int | None
    shots_faced: int | None
    team_other_goalies_rate: float | None  # goals-against rate in that zone for this team's other goalies


def goalie_zone_insight(
    *,
    this_goalie_id: int,
    all_team_shots: list[ShotEvent],
    goalie_insight_config: dict[str, Any],
) -> GoalieZoneInsight:
    """The one-line "most goals allowed from X" read -- see this
    module's docstring for the full noise-gate reasoning. `all_team_shots`
    is every shot this team's games this season, across every goalie who
    has appeared for them (so the "other goalies" baseline can be built
    without a second fetch).
    """
    min_shots_per_zone = goalie_insight_config["min_shots_per_zone"]
    min_goals_for_insight = goalie_insight_config["min_goals_for_insight"]
    se_multiplier = goalie_insight_config["noise_threshold_se_multiplier"]

    this_goalie_shots = _shots_faced_by(all_team_shots, this_goalie_id)
    total_goals_against = sum(1 for s in this_goalie_shots if s.outcome == OUTCOME_GOAL)
    if total_goals_against < min_goals_for_insight:
        return GoalieZoneInsight(
            status=STATUS_TOO_FEW_SHOTS,
            zone=None,
            goals_against=None,
            shots_faced=None,
            team_other_goalies_rate=None,
        )

    other_goalie_ids = {
        s.goalie_id for s in all_team_shots if s.goalie_id is not None and s.goalie_id != this_goalie_id
    }
    other_shots = [
        s for s in all_team_shots if s.goalie_id in other_goalie_ids and s.outcome in SHOT_ON_GOAL_OUTCOMES
    ]

    this_by_zone = {z.zone: z for z in goalie_zone_summary(this_goalie_shots)}
    other_by_zone: dict[str, list[ShotEvent]] = {}
    for s in other_shots:
        other_by_zone.setdefault(s.zone, []).append(s)

    best_zone: str | None = None
    best_gap_in_se: float = 0.0
    best_rate: float | None = None

    for zone, this_zone_count in this_by_zone.items():
        if this_zone_count.shots_faced < min_shots_per_zone:
            continue
        other_zone_shots = other_by_zone.get(zone, [])
        if len(other_zone_shots) < min_shots_per_zone:
            continue  # no real baseline to compare against for this zone

        this_rate = this_zone_count.goals_against / this_zone_count.shots_faced
        other_goals = sum(1 for s in other_zone_shots if s.outcome == OUTCOME_GOAL)
        other_rate = other_goals / len(other_zone_shots)

        se_this = _binomial_se(this_zone_count.goals_against, this_zone_count.shots_faced) or 0.0
        se_other = _binomial_se(other_goals, len(other_zone_shots)) or 0.0
        combined_se = math.sqrt(se_this**2 + se_other**2)
        if combined_se <= 0:
            continue

        gap_in_se = (this_rate - other_rate) / combined_se
        if gap_in_se > se_multiplier and gap_in_se > best_gap_in_se:
            best_zone = zone
            best_gap_in_se = gap_in_se
            best_rate = other_rate

    if best_zone is None:
        return GoalieZoneInsight(
            status=STATUS_TOO_FEW_SHOTS,
            zone=None,
            goals_against=None,
            shots_faced=None,
            team_other_goalies_rate=None,
        )

    winning = this_by_zone[best_zone]
    return GoalieZoneInsight(
        status=STATUS_OK,
        zone=best_zone,
        goals_against=winning.goals_against,
        shots_faced=winning.shots_faced,
        team_other_goalies_rate=best_rate,
    )
