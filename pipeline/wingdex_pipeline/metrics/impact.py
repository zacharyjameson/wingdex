"""Deployment-card new-insights task (2026-12-23): per-player on-ice
shot-attempt impact, and a shift-with/without-his-top-linemate split,
computed from data already on disk (shift intervals + shot events) --
zero new live calls, same qualifying-games filter and shrink-toward-
team-baseline machinery `metrics/line_effectiveness.py` already
established for a forward trio, just applied to a single player's own
on-ice seconds instead of three players' shared seconds.

**On-ice vs off-ice (5v5 shot-attempt share).** For every EV shot in a
qualifying game, decide whether this ONE player was on the ice at that
instant (his own shifts intersected against the game's smoothed
strength segments -- see `metrics/deployment.py`'s
`own_shift_intervals_by_state`), then split attempts for/against into
an "on ice" bucket and an "off ice" bucket. Both shares are shrunk
toward the team's own 5v5 baseline (same `shrink_rate` call line_
effectiveness.py uses) before being compared -- a few shifts' worth of
on-ice time is just as noisy a sample as a few shifts' worth of shared
trio time, and deserves the same stabilizing treatment.

**With vs without his own top 5v5 linemate.** Reuses the SAME on-ice
interval, split a second way: the portion of it that overlapped a
given teammate's own on-ice time ("together") and the portion that
didn't ("alone"). The "together" seconds are exactly what `metrics.
deployment.pairwise_overlap_by_state` already computes for that pair,
so no new ice-time arithmetic is needed there -- only the per-shot
attribution (was the mate ALSO on the ice at this exact shot) is new.

**Qualifying games** are the exact same cut line_effectiveness.py uses:
shift data AND shot data on file, AND (PWHL only) that game's own
scorer-on-ice alignment check passed (`_line_attribution_reliable`) --
reused directly from that module rather than re-derived, since it's
the same real data-quality gate either feature depends on.

Gated the same way line_effectiveness already is
(`league_config.line_effectiveness_supported`) -- same two data
dependencies (shift + shot), so no new capability flag was added.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.metrics.confidence import TIER_INSUFFICIENT, classify_confidence_tier
from wingdex_pipeline.metrics.deployment import (
    is_within_intervals,
    own_shift_intervals_by_state,
    pairwise_overlap_by_state,
    pairwise_shift_overlap_intervals,
    seconds_in_intervals,
)
from wingdex_pipeline.metrics.line_effectiveness import (
    GameRecord,
    TeamBaseline,
    _line_attribution_reliable,  # noqa: PLC2701 -- deliberate internal reuse, see module docstring
    _load_game_record,  # noqa: PLC2701
    compute_team_baseline,
)
from wingdex_pipeline.metrics.shrinkage import shrink_rate
from wingdex_pipeline.models import parse_mmss_to_seconds

EV_STATE = "ev"
PER_60_SCALE = 3600.0
SECONDS_PER_MINUTE = 60.0

STATUS_OK = "ok"
STATUS_INSUFFICIENT_DATA = "insufficient_data"
STATUS_NOT_APPLICABLE = "not_applicable"


def _share(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 3)


def _rate_per_60(count: int, denominator_seconds: int) -> float | None:
    if denominator_seconds <= 0:
        return None
    return round(count / denominator_seconds * PER_60_SCALE, 3)


@dataclass(frozen=True)
class _SplitCounts:
    leg_a_seconds: int = 0
    leg_a_for: int = 0
    leg_a_against: int = 0
    leg_b_seconds: int = 0
    leg_b_for: int = 0
    leg_b_against: int = 0


def _shrunk_leg(
    *, for_count: int, against_count: int, seconds: int, baseline: TeamBaseline, shrinkage_k_minutes: float
) -> dict[str, Any]:
    k_seconds = shrinkage_k_minutes * SECONDS_PER_MINUTE
    shrunk_for = shrink_rate(
        for_count,
        seconds,
        prior_rate=baseline.attempts_for_per_60 or 0.0,
        k_denominator_units=k_seconds,
        scale=PER_60_SCALE,
    )
    shrunk_against = shrink_rate(
        against_count,
        seconds,
        prior_rate=baseline.attempts_against_per_60 or 0.0,
        k_denominator_units=k_seconds,
        scale=PER_60_SCALE,
    )
    shrunk_for = shrunk_for if shrunk_for is not None else 0.0
    shrunk_against = shrunk_against if shrunk_against is not None else 0.0
    return {
        "toi_seconds": seconds,
        "attempts_for": for_count,
        "attempts_against": against_count,
        "attempt_share": _share(for_count, for_count + against_count),
        "shrunk_attempt_share": _share(shrunk_for, shrunk_for + shrunk_against),
    }


def _empty_on_ice_block(status: str, *, games_used: int) -> dict[str, Any]:
    """Same key set in every status branch (null where not applicable)
    -- the established convention every other honest-status-enum field
    in this codebase follows (e.g. player_metrics.py's `deployment`
    field itself), so the schema never needs a per-status shape."""
    return {
        "status": status,
        "games_used": games_used,
        "confidence_tier": None,
        "on_ice": None,
        "off_ice": None,
    }


def _empty_with_without_block(status: str, *, games_used: int, mate_player_id: int | None) -> dict[str, Any]:
    return {
        "status": status,
        "games_used": games_used,
        "mate_player_id": mate_player_id,
        "confidence_tier": None,
        "with_mate": None,
        "without_mate": None,
    }


def _load_qualifying_games(
    league: str, team: str, game_ids: list[int], *, min_strength_segment_seconds: int
) -> list[GameRecord]:
    games = []
    for game_id in sorted(game_ids):
        try:
            if not _line_attribution_reliable(league, team, game_id):
                continue
            games.append(
                _load_game_record(
                    league, team, game_id, min_strength_segment_seconds=min_strength_segment_seconds
                )
            )
        except FileNotFoundError:
            # No shot-event file for this game (shift data exists, but
            # the shot side of the "both on file" requirement doesn't)
            # -- simply not a qualifying game, never an error.
            continue
    return games


def compute_player_impact(
    league: str,
    team: str,
    player_id: int,
    game_ids: list[int],
    *,
    top_mate_id: int | None,
    min_strength_segment_seconds: int,
    impact_config: dict[str, Any],
    line_effectiveness_config: dict[str, Any],
) -> dict[str, Any]:
    """One player's on-ice-impact block for one deployment scope
    (season or last_n -- `game_ids` is that scope's own
    `game_ids_with_shift_data`, already known to have REAL shift data;
    this function further narrows to the subset that also has usable
    shot data). `top_mate_id` is that same scope's own
    `top_linemates_5v5[0]`, or None if this player has no 5v5 linemate
    at all this scope -- the with/without split is then `not_applicable`
    rather than a forced, meaningless comparison.
    """
    games = _load_qualifying_games(
        league, team, game_ids, min_strength_segment_seconds=min_strength_segment_seconds
    )
    on_ice_block = _empty_on_ice_block(STATUS_INSUFFICIENT_DATA, games_used=0)
    with_without_block = _empty_with_without_block(
        STATUS_NOT_APPLICABLE if top_mate_id is None else STATUS_INSUFFICIENT_DATA,
        games_used=0,
        mate_player_id=top_mate_id,
    )
    if not games:
        return {"on_ice": on_ice_block, "with_without_top_linemate": with_without_block}

    baseline = compute_team_baseline(games, tracked_team=team)

    on_ice_seconds = 0
    on_ice_for = 0
    on_ice_against = 0
    off_ice_seconds_total_ev = 0
    off_ice_for = 0
    off_ice_against = 0
    together_seconds = 0
    together_for = 0
    together_against = 0
    alone_for = 0
    alone_against = 0
    games_with_on_ice = 0
    games_with_mate_together = 0

    for game in games:
        own_intervals = own_shift_intervals_by_state(
            game.shifts, game.segments, player_id=player_id, state=EV_STATE
        )
        if not own_intervals:
            continue
        games_with_on_ice += 1
        own_ev_seconds = seconds_in_intervals(own_intervals)
        on_ice_seconds += own_ev_seconds

        total_ev_seconds = sum(seg.duration_seconds for seg in game.segments if seg.state == EV_STATE)
        off_ice_seconds_total_ev += max(total_ev_seconds - own_ev_seconds, 0)

        mate_intervals: list[tuple[int, int, int]] = []
        if top_mate_id is not None:
            mate_shifts = [s for s in game.shifts if s.player_id == top_mate_id]
            own_shifts = [s for s in game.shifts if s.player_id == player_id]
            if mate_shifts:
                raw = pairwise_shift_overlap_intervals(own_shifts, mate_shifts)
                overlap = pairwise_overlap_by_state(
                    game.shifts, game.segments, player_a=player_id, player_b=top_mate_id
                )
                together_seconds += overlap[EV_STATE]
                if overlap[EV_STATE] > 0:
                    games_with_mate_together += 1
                mate_intervals = raw

        for shot in game.shots:
            if shot.strength_state != EV_STATE:
                continue
            elapsed = parse_mmss_to_seconds(shot.time_in_period)
            if elapsed is None:
                continue
            on_ice = is_within_intervals(own_intervals, period=shot.period, elapsed_seconds=elapsed)
            suffix = "for" if shot.shooter_team == team else "against"
            if on_ice:
                if suffix == "for":
                    on_ice_for += 1
                else:
                    on_ice_against += 1
                if mate_intervals and is_within_intervals(
                    mate_intervals, period=shot.period, elapsed_seconds=elapsed
                ):
                    if suffix == "for":
                        together_for += 1
                    else:
                        together_against += 1
                else:
                    if suffix == "for":
                        alone_for += 1
                    else:
                        alone_against += 1
            else:
                if suffix == "for":
                    off_ice_for += 1
                else:
                    off_ice_against += 1

    if games_with_on_ice == 0:
        return {"on_ice": on_ice_block, "with_without_top_linemate": with_without_block}

    on_tier = classify_confidence_tier(
        on_ice_seconds / SECONDS_PER_MINUTE,
        floor=impact_config["min_on_ice_toi_minutes"],
        established_threshold=impact_config["established_on_ice_toi_minutes"],
        settling_fraction=0.5,
    )
    # Below the floor (TIER_INSUFFICIENT) is not a "here's a number, with
    # a badge saying don't trust it" situation -- it's the SAME floor
    # line_effectiveness.py's candidate_forward_trios uses to decide
    # whether a trio is even a candidate AT ALL (see that module's own
    # min_shared_toi_minutes filtering). This player's own on-ice sample
    # is simply too small to show a number for yet, same as every other
    # TIER_INSUFFICIENT read in this codebase (player_metrics.py's own
    # percentile/style fields hide their value the same way).
    if on_tier == TIER_INSUFFICIENT:
        on_ice_block = _empty_on_ice_block(STATUS_INSUFFICIENT_DATA, games_used=games_with_on_ice)
    else:
        on_ice_block = {
            "status": STATUS_OK,
            "games_used": games_with_on_ice,
            "confidence_tier": on_tier,
            "on_ice": _shrunk_leg(
                for_count=on_ice_for,
                against_count=on_ice_against,
                seconds=on_ice_seconds,
                baseline=baseline,
                shrinkage_k_minutes=line_effectiveness_config["shrinkage_k_minutes"],
            ),
            "off_ice": _shrunk_leg(
                for_count=off_ice_for,
                against_count=off_ice_against,
                seconds=off_ice_seconds_total_ev,
                baseline=baseline,
                shrinkage_k_minutes=line_effectiveness_config["shrinkage_k_minutes"],
            ),
        }

    if top_mate_id is None or games_with_mate_together == 0:
        with_without_block = _empty_with_without_block(
            STATUS_NOT_APPLICABLE if top_mate_id is None else STATUS_INSUFFICIENT_DATA,
            games_used=games_with_on_ice,
            mate_player_id=top_mate_id,
        )
    else:
        alone_seconds = max(on_ice_seconds - together_seconds, 0)
        wo_tier = classify_confidence_tier(
            together_seconds / SECONDS_PER_MINUTE,
            floor=line_effectiveness_config["min_shared_toi_minutes"],
            established_threshold=line_effectiveness_config["established_shared_toi_minutes"],
            settling_fraction=line_effectiveness_config["settling_exposure_fraction"],
        )
        if wo_tier == TIER_INSUFFICIENT:
            with_without_block = _empty_with_without_block(
                STATUS_INSUFFICIENT_DATA, games_used=games_with_on_ice, mate_player_id=top_mate_id
            )
        else:
            with_without_block = {
                "status": STATUS_OK,
                "games_used": games_with_on_ice,
                "mate_player_id": top_mate_id,
                "confidence_tier": wo_tier,
                "with_mate": _shrunk_leg(
                    for_count=together_for,
                    against_count=together_against,
                    seconds=together_seconds,
                    baseline=baseline,
                    shrinkage_k_minutes=line_effectiveness_config["shrinkage_k_minutes"],
                ),
                "without_mate": _shrunk_leg(
                    for_count=alone_for,
                    against_count=alone_against,
                    seconds=alone_seconds,
                    baseline=baseline,
                    shrinkage_k_minutes=line_effectiveness_config["shrinkage_k_minutes"],
                ),
            }

    return {"on_ice": on_ice_block, "with_without_top_linemate": with_without_block}
