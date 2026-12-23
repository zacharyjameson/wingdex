"""Forward-trio effectiveness: the home page's "most/least effective
line of the season" cards (the task this module was built for:
surfacing a defensively sound checking/"cardio" line as genuinely
effective, not just whichever trio racked up the most goals).

**NHL only, this round.** `data/pwhl/det/` has no `shots/` directory at
all -- PWHL shot-event ingestion was never built (the period-3+
coordinate-orientation problem, docs/DATA-SOURCES.md 2.12.3, left
PWHL shot location out of Phase 2; see docs/METRICS.md's "Shot-location
zones" section), and building it now is explicitly out of scope for
the task this module was built under ("PWHL shot charts"). Every
function below that needs real shot data is simply never called for
PWHL -- `league_config.line_effectiveness_supported` gates this the
same way `career_supported`/`deployment_supported` gate everything
else, and PWHL's own `capabilities.line_effectiveness` is `False`.

**Shot-attempt SHARE is the ranking metric. Goals are shown, never used
to rank.** At the scale of one forward trio's shared ice time (tens of
minutes across a season, not a full roster's worth), goals are far too
small and bounce-dependent a sample to rank on directly -- a trio can
be dominating play and still go scoreless for a stretch, or get
outplayed and still score on a couple of odd bounces. Shot-attempt
share (how often a trio's own team is the one taking the next shot
attempt, while all three are on the ice together at 5-on-5) is a
steadier read on whether a trio is actually controlling play, and it
rewards SUPPRESSING chances exactly as much as generating them -- a
checking line that reliably keeps pucks away from its own net is, by
this measure, just as "effective" as a line that scores a lot, which
is the whole point of this feature (see the owner's own framing: a
line is not just its goals and assists).

**The three building blocks, and why each exists:**

- **Triple ice-time overlap** (`metrics.deployment.
  triple_shift_overlap_intervals`): "all three forwards on the ice
  together" cannot be derived from the three PAIRWISE shared-ice
  numbers `metrics/lines.py` already computes for line clustering --
  A+B and B+C can each be real, substantial overlaps at different
  moments without A, B, and C ever sharing the ice all three at once.
  This module computes the real three-way intersection per game, not
  an approximation from pairwise sums. Pairwise 5v5 overlap (already
  computed by `metrics.lines.aggregate_games`) is still used as a
  cheap PRE-FILTER: a trio can't have positive triple overlap unless
  all three of its pairwise overlaps are positive too, which prunes
  the combinatorial candidate list before the expensive exact
  computation.
- **Shot attribution: the shot's own `strength_state` (authoritative,
  from `situationCode`), not a shift-derived EV window.** A shot event
  is attributed to a trio when (1) the shot's own `strength_state ==
  "ev"` -- the independently-derived, authoritative strength signal
  this pipeline already trusts most (docs/DATA-SOURCES.md 1.10.1) --
  AND (2) the shot's own (period, elapsed-seconds) falls inside the
  trio's RAW (not EV-restricted) triple-overlap window for that game.
  Two independent EV signals (situationCode-derived per shot,
  shift-derived per the strength-state sweep) are DELIBERATELY not
  forced to agree here -- `metrics/deployment.py`'s own module
  docstring documents real, small disagreement windows around line
  changes and penalty calls, and compounding two independently noisy
  EV classifiers would only concentrate that noise at exactly the
  moments it's worst. The shared 5v5 TOI DENOMINATOR (below) uses the
  shift-derived EV segments instead, for consistency with every other
  "5v5 ice time" number already on this site (a player's own
  `toi_ev_seconds`, line-clustering TOI, etc.) -- using a different
  definition of "5v5" for the rate's numerator than its denominator
  would be the more confusing inconsistency.
- **Shared 5v5 TOI** (the denominator for every per-60 rate here): the
  trio's raw triple-overlap intervals restricted to this game's
  smoothed EV segments (`metrics.deployment.smooth_strength_segments`,
  applied once per game exactly like `metrics/lines.py`), summed
  across every game with BOTH shift and shot data for this team.
  "Both" matters: NHL shot data exists for every game, but shift data
  only for well under half of them right now (docs/DATA-SOURCES.md
  1.10.5) -- the shift-having games are always the binding constraint.

**The team baseline, and why this specific choice.** A trio's attempt
share is judged against this TEAM's own season-wide 5v5 attempt share
over the SAME qualifying games (every forward combination that ever
stepped on the ice at 5v5, including the trio being judged, not just
when it's off the ice). The alternative -- excluding the trio's own
ice time from its own baseline -- was considered and rejected: it adds
real complexity (a different baseline per trio instead of one shared
number) for a team's top line specifically, exactly the trio with the
most ice time to remove from an already-modest-sized baseline sample,
making the comparison noisier for the trio people care most about.
One shared, simpler, less-recursive baseline was chosen instead --
documented here as a real judgment call, not treated as the only
correct answer.

**Noise handling reuses two already-built, already-tested mechanisms,
not a new scheme invented for this feature:**

- `metrics.shrinkage.shrink_rate` (the same "blend toward a prior in
  proportion to real exposure" tool every per-player per-60 stat
  already uses) shrinks a trio's own attempts-for-per-60 and
  attempts-against-per-60 toward the team baseline separately, with a
  prior strength in MINUTES of shared 5v5 TOI (`config/leagues.json`'s
  `line_effectiveness.shrinkage_k_minutes`) -- never the raw share
  directly. `shrunk_attempt_share = shrunk_for / (shrunk_for +
  shrunk_against)` is the PRIMARY ranking number.
- `metrics.confidence.classify_confidence_tier` (the same early_read/
  settling/established vocabulary a player's own early-read percentile
  already uses) tiers a SURVIVING trio's confidence from its own
  shared-TOI minutes -- a trio below the floor is never enumerated at
  all (excluded before ranking, not shown as "insufficient"); this
  tiering only ever applies to trios that already cleared it.

**Style labels are a real rule against config thresholds, not a
guess**, from each trio's SHRUNK rates (shrinkage-stabilized, not the
raw small-sample numbers) relative to the team baseline -- see
`classify_style` below for the exact rule and `config/leagues.json`'s
`line_effectiveness.style_threshold_attempts_per_60` for the cutoff
(PROPOSED, not owner-locked, same posture as `style.py`'s own
thresholds).

**Never a ranking of noise.** Fewer than two trios clearing the
shared-TOI floor means there's nothing honest to contrast -- the
document's status is `insufficient_shared_ice_time`, with both
`most_effective`/`least_effective` null, never a one-trio "ranking" or
a forced pick from trios too thin to trust.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.io_paths import shifts_dir, shifts_file_path, shots_dir, shots_file_path
from wingdex_pipeline.league_config import capabilities, line_effectiveness_config
from wingdex_pipeline.metrics.confidence import TIER_ESTABLISHED, TIER_SETTLING, classify_confidence_tier
from wingdex_pipeline.metrics.deployment import (
    StrengthSegment,
    all_strength_segments,
    is_within_intervals,
    restrict_intervals_to_state,
    seconds_in_intervals,
    smooth_strength_segments,
    triple_shift_overlap_intervals,
)
from wingdex_pipeline.metrics.lines import (
    aggregate_games,
    load_team_game_docs,
    position_groups_and_display,
    shift_interval_from_dict,
)
from wingdex_pipeline.metrics.shrinkage import shrink_rate
from wingdex_pipeline.models import ShiftInterval, ShotEvent, parse_mmss_to_seconds

PER_60_SCALE = 3600.0
SECONDS_PER_MINUTE = 60.0

OUTCOME_GOAL = "goal"
OUTCOME_SAVE = "save"
OUTCOME_MISS = "miss"
OUTCOME_BLOCK = "block"
ON_GOAL_OUTCOMES = (OUTCOME_GOAL, OUTCOME_SAVE)
SLOT_ZONE_KEY = "slot"
EV_STATE = "ev"

STATUS_OK = "ok"
STATUS_NOT_AVAILABLE_FOR_LEAGUE = "not_available_for_league"
STATUS_INSUFFICIENT_SHARED_ICE_TIME = "insufficient_shared_ice_time"

STYLE_DRIVES_OFFENSE = "drives_offense"
STYLE_SUPPRESSES_CHANCES = "suppresses_chances"
STYLE_TWO_WAY = "two_way"
STYLE_GETTING_OUTSHOT = "getting_outshot"
STYLE_BALANCED = "balanced"

# Minimum trios needed to show a most/least-effective PAIR at all --
# one trio clearing the floor has nothing honest to contrast against.
MIN_TRIOS_TO_RANK = 2


def _rate_per_60(count: int, denominator_seconds: int) -> float | None:
    if denominator_seconds <= 0:
        return None
    return round(count / denominator_seconds * PER_60_SCALE, 3)


def _share(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


@dataclass(frozen=True)
class GameRecord:
    """One qualifying game's already-loaded, already-derived data --
    loaded once per game, reused across every candidate trio this
    module checks against it.
    """

    game_id: int
    shifts: list[ShiftInterval]
    segments: list[StrengthSegment]
    shots: list[ShotEvent]


def _line_attribution_reliable(league: str, team: str, game_id: int) -> bool:
    """`GameShotsDocument.line_attribution_reliable` for this game --
    always True for NHL (the field's own honest default; NHL's
    strength tagging comes from `situationCode`, independent of shift
    alignment, so this check was never needed there). For PWHL
    (2026-12-23, docs/DATA-SOURCES.md 2.13), False means this game's
    own scorer-on-ice alignment fell below `ingest.py`'s reliability
    threshold -- excluded from this feature's qualifying set entirely
    (see `compute_line_effectiveness`), even though its shots file
    still exists and is used by the simpler, shift-independent
    per-player shot table on that player's own page.
    """
    with shots_file_path(league, team, game_id).open("r", encoding="utf-8") as f:
        return bool(json.load(f).get("line_attribution_reliable", True))


def _load_game_record(
    league: str, team: str, game_id: int, *, min_strength_segment_seconds: int
) -> GameRecord:
    with shifts_file_path(league, team, game_id).open("r", encoding="utf-8") as f:
        shift_dicts = json.load(f)["shifts"]
    shifts = [shift_interval_from_dict(s) for s in shift_dicts]
    segments = smooth_strength_segments(
        all_strength_segments(shifts), min_segment_seconds=min_strength_segment_seconds
    )
    with shots_file_path(league, team, game_id).open("r", encoding="utf-8") as f:
        shot_dicts = json.load(f)["shots"]
    shots = [ShotEvent(**s) for s in shot_dicts]
    return GameRecord(game_id=game_id, shifts=shifts, segments=segments, shots=shots)


@dataclass(frozen=True)
class TeamBaseline:
    """The team's own 5v5 attempt rate across every qualifying game --
    one shared number every candidate trio is judged against (see
    module docstring, "The team baseline, and why this specific
    choice").
    """

    ev_seconds: int
    attempts_for: int
    attempts_against: int
    attempts_for_per_60: float | None
    attempts_against_per_60: float | None
    attempt_share: float | None


def compute_team_baseline(games: list[GameRecord], *, tracked_team: str) -> TeamBaseline:
    ev_seconds = 0
    attempts_for = 0
    attempts_against = 0
    for game in games:
        for seg in game.segments:
            if seg.state == EV_STATE:
                ev_seconds += seg.duration_seconds
        for shot in game.shots:
            if shot.strength_state != EV_STATE:
                continue
            if shot.shooter_team == tracked_team:
                attempts_for += 1
            else:
                attempts_against += 1
    return TeamBaseline(
        ev_seconds=ev_seconds,
        attempts_for=attempts_for,
        attempts_against=attempts_against,
        attempts_for_per_60=_rate_per_60(attempts_for, ev_seconds),
        attempts_against_per_60=_rate_per_60(attempts_against, ev_seconds),
        attempt_share=_share(attempts_for, attempts_for + attempts_against),
    )


def candidate_forward_trios(
    games: list[list[dict[str, Any]]],
    position_group_by_player: dict[int, str],
    *,
    min_strength_segment_seconds: int,
) -> list[tuple[int, int, int]]:
    """Every forward trio with at least SOME positive pairwise 5v5
    overlap between all three members, across the qualifying games --
    a cheap, exact pre-filter (triple overlap can't be positive unless
    every pairwise overlap is) before the real per-game triple-overlap
    computation. `games` is the plain-dict shift-list shape
    `metrics.lines.aggregate_games` already expects (reused here
    rather than re-deriving pairwise overlap from scratch).
    """
    aggregated = aggregate_games(games, min_strength_segment_seconds=min_strength_segment_seconds)
    forwards = sorted(pid for pid in aggregated.own_seconds if position_group_by_player.get(pid) == "forward")
    connected: dict[int, set[int]] = {p: set() for p in forwards}
    for pair, seconds in aggregated.overlap_5v5.items():
        if seconds <= 0:
            continue
        a, b = sorted(pair)
        if a in connected and b in connected:
            connected[a].add(b)
            connected[b].add(a)

    trios = []
    for a in forwards:
        for b in sorted(connected[a]):
            if b <= a:
                continue
            for c in sorted(connected[a] & connected[b]):
                if c <= b:
                    continue
                trios.append((a, b, c))
    return trios


@dataclass(frozen=True)
class TrioAggregate:
    shared_ev_seconds: int
    games_together: int
    attempts_for: int
    attempts_against: int
    on_goal_for: int
    on_goal_against: int
    missed_for: int
    missed_against: int
    blocked_for: int
    blocked_against: int
    slot_for: int
    slot_against: int
    goals_for: int
    goals_against: int


def aggregate_trio_across_games(
    games: list[GameRecord], trio: tuple[int, int, int], *, tracked_team: str
) -> TrioAggregate:
    a, b, c = trio
    shared_ev_seconds = 0
    games_together = 0
    counts = {
        "attempts_for": 0,
        "attempts_against": 0,
        "on_goal_for": 0,
        "on_goal_against": 0,
        "missed_for": 0,
        "missed_against": 0,
        "blocked_for": 0,
        "blocked_against": 0,
        "slot_for": 0,
        "slot_against": 0,
        "goals_for": 0,
        "goals_against": 0,
    }
    for game in games:
        shifts_a = [s for s in game.shifts if s.player_id == a]
        shifts_b = [s for s in game.shifts if s.player_id == b]
        shifts_c = [s for s in game.shifts if s.player_id == c]
        raw_overlap = triple_shift_overlap_intervals(shifts_a, shifts_b, shifts_c)
        if not raw_overlap:
            continue
        games_together += 1
        ev_overlap = restrict_intervals_to_state(raw_overlap, game.segments, state=EV_STATE)
        shared_ev_seconds += seconds_in_intervals(ev_overlap)

        for shot in game.shots:
            if shot.strength_state != EV_STATE:
                continue
            elapsed = parse_mmss_to_seconds(shot.time_in_period)
            if elapsed is None or not is_within_intervals(
                raw_overlap, period=shot.period, elapsed_seconds=elapsed
            ):
                continue
            suffix = "for" if shot.shooter_team == tracked_team else "against"
            counts[f"attempts_{suffix}"] += 1
            if shot.outcome in ON_GOAL_OUTCOMES:
                counts[f"on_goal_{suffix}"] += 1
            if shot.outcome == OUTCOME_MISS:
                counts[f"missed_{suffix}"] += 1
            if shot.outcome == OUTCOME_BLOCK:
                counts[f"blocked_{suffix}"] += 1
            if shot.zone == SLOT_ZONE_KEY:
                counts[f"slot_{suffix}"] += 1
            if shot.outcome == OUTCOME_GOAL:
                counts[f"goals_{suffix}"] += 1

    return TrioAggregate(shared_ev_seconds=shared_ev_seconds, games_together=games_together, **counts)


def classify_style(
    *,
    shrunk_for_per_60: float,
    shrunk_against_per_60: float,
    baseline_for_per_60: float,
    baseline_against_per_60: float,
    threshold: float,
) -> str:
    """A trio's style label from its SHRUNK (shrinkage-stabilized, not
    raw small-sample) for/against rates relative to the team baseline.
    `delta_for` positive means this trio generates MORE attempts than
    the team's own average while on the ice; `delta_against` positive
    means it ALLOWS FEWER than average (suppresses chances) -- both
    signs are deliberately defined so "positive" always means "better
    for this trio," in either direction.

    - both deltas clear `threshold`: `two_way` (drives offense AND
      suppresses chances -- the rare, genuinely dominant trio).
    - only `delta_for` clears it: `drives_offense`.
    - only `delta_against` clears it: `suppresses_chances`.
    - both deltas clear `-threshold` on the bad side: `getting_outshot`
      (worse than the team's own average in both directions).
    - otherwise: `balanced` (close enough to the team's own average on
      both ends that neither label is earned).
    """
    delta_for = shrunk_for_per_60 - baseline_for_per_60
    delta_against = baseline_against_per_60 - shrunk_against_per_60
    drives = delta_for > threshold
    suppresses = delta_against > threshold
    bad_offense = delta_for < -threshold
    bad_defense = delta_against < -threshold
    if drives and suppresses:
        return STYLE_TWO_WAY
    if drives:
        return STYLE_DRIVES_OFFENSE
    if suppresses:
        return STYLE_SUPPRESSES_CHANCES
    if bad_offense and bad_defense:
        return STYLE_GETTING_OUTSHOT
    return STYLE_BALANCED


def build_trio_entry(
    trio: tuple[int, int, int],
    agg: TrioAggregate,
    *,
    baseline: TeamBaseline,
    display_by_player: dict[int, dict[str, str]],
    config: dict[str, Any],
    zone_data_available: bool = True,
) -> dict[str, Any]:
    k_seconds = config["shrinkage_k_minutes"] * SECONDS_PER_MINUTE
    shrunk_for = shrink_rate(
        agg.attempts_for,
        agg.shared_ev_seconds,
        prior_rate=baseline.attempts_for_per_60 or 0.0,
        k_denominator_units=k_seconds,
        scale=PER_60_SCALE,
    )
    shrunk_against = shrink_rate(
        agg.attempts_against,
        agg.shared_ev_seconds,
        prior_rate=baseline.attempts_against_per_60 or 0.0,
        k_denominator_units=k_seconds,
        scale=PER_60_SCALE,
    )
    shrunk_for = shrunk_for if shrunk_for is not None else 0.0
    shrunk_against = shrunk_against if shrunk_against is not None else 0.0
    shrunk_share = _share(shrunk_for, shrunk_for + shrunk_against)

    confidence_tier = classify_confidence_tier(
        agg.shared_ev_seconds / SECONDS_PER_MINUTE,
        floor=config["min_shared_toi_minutes"],
        established_threshold=config["established_shared_toi_minutes"],
        settling_fraction=config["settling_exposure_fraction"],
    )
    # Tier-scaling task (2026-12-23): a second, absolute-events floor on
    # top of the minutes-based one above -- a trio can clear
    # established_shared_toi_minutes purely on quiet, low-pace shared
    # ice time (few actual shot attempts either way), which the minutes
    # threshold alone can't catch. `established_min_shared_attempts`
    # (config/leagues.json's line_effectiveness block, PROPOSED) downgrades
    # an otherwise-established trio to "settling" when its combined
    # for+against attempt count doesn't clear it -- never applied to a
    # tier below established (settling/early_read already mean "take
    # this with a grain of salt," so there's nothing to further
    # downgrade there).
    total_attempts = agg.attempts_for + agg.attempts_against
    min_established_attempts = config.get("established_min_shared_attempts", 0)
    if confidence_tier == TIER_ESTABLISHED and total_attempts < min_established_attempts:
        confidence_tier = TIER_SETTLING

    style = classify_style(
        shrunk_for_per_60=shrunk_for,
        shrunk_against_per_60=shrunk_against,
        baseline_for_per_60=baseline.attempts_for_per_60 or 0.0,
        baseline_against_per_60=baseline.attempts_against_per_60 or 0.0,
        threshold=config["style_threshold_attempts_per_60"],
    )

    players = [
        {"player_id": pid, **display_by_player.get(pid, {"name": None, "position": None})} for pid in trio
    ]

    return {
        "players": players,
        "shared_ev_seconds": agg.shared_ev_seconds,
        "games_together": agg.games_together,
        "confidence_tier": confidence_tier,
        "style": style,
        "attempts_for": agg.attempts_for,
        "attempts_against": agg.attempts_against,
        "attempts_for_per_60": _rate_per_60(agg.attempts_for, agg.shared_ev_seconds),
        "attempts_against_per_60": _rate_per_60(agg.attempts_against, agg.shared_ev_seconds),
        "attempt_share": _share(agg.attempts_for, agg.attempts_for + agg.attempts_against),
        "shrunk_attempts_for_per_60": round(shrunk_for, 3),
        "shrunk_attempts_against_per_60": round(shrunk_against, 3),
        "shrunk_attempt_share": shrunk_share,
        "on_goal_for": agg.on_goal_for,
        "on_goal_against": agg.on_goal_against,
        "on_goal_for_per_60": _rate_per_60(agg.on_goal_for, agg.shared_ev_seconds),
        "on_goal_against_per_60": _rate_per_60(agg.on_goal_against, agg.shared_ev_seconds),
        "missed_for": agg.missed_for,
        "missed_against": agg.missed_against,
        "blocked_for": agg.blocked_for,
        "blocked_against": agg.blocked_against,
        # Omitted (null), never a real zero, when this league has no
        # zone/orientation data at all (PWHL this round -- docs/
        # DATA-SOURCES.md 2.13/2.12.3) -- `aggregate_trio_across_games`
        # never increments these for a league whose shots all carry
        # `zone=None`, but "never incremented" and "genuinely zero
        # slot shots" are different claims; this flag keeps them from
        # being presented as the latter.
        "slot_for": agg.slot_for if zone_data_available else None,
        "slot_against": agg.slot_against if zone_data_available else None,
        "slot_for_per_60": _rate_per_60(agg.slot_for, agg.shared_ev_seconds) if zone_data_available else None,
        "slot_against_per_60": (
            _rate_per_60(agg.slot_against, agg.shared_ev_seconds) if zone_data_available else None
        ),
        "goals_for": agg.goals_for,
        "goals_against": agg.goals_against,
    }


def _ranking_key(entry: dict[str, Any]) -> tuple[float, int, tuple[int, ...]]:
    """Primary: shrunk attempt share (never goals). Ties broken by more
    shared ice time, then by sorted player ids -- fully deterministic,
    never a coin flip, same convention `cluster_into_units` already
    uses for its own tie rule.
    """
    share = entry["shrunk_attempt_share"]
    share = share if share is not None else 0.0
    player_ids = tuple(sorted(p["player_id"] for p in entry["players"]))
    return (share, entry["shared_ev_seconds"], player_ids)


def compute_line_effectiveness(
    league: str,
    team: str,
    *,
    min_strength_segment_seconds: int,
    config_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The one orchestration entrypoint -- zero live calls, reads
    whatever games/shifts/shots are already on disk. Returns exactly
    the `line_effectiveness` field `team_summary.py` embeds verbatim.

    `config_override` replaces this league's own config/leagues.json
    `line_effectiveness` block outright when given -- the same
    test-friendliness `metrics.lines.compute_team_lines_and_deployment`
    already offers via its own `window_games` override, so a test can
    exercise the floor/shrinkage/style logic against small synthetic
    numbers without needing minutes of real-shaped fixture data.
    """
    config = config_override if config_override is not None else line_effectiveness_config(league)
    zone_data_available = bool(capabilities(league).get("shot_location", False))
    game_docs = load_team_game_docs(league, team)
    games_played = len(game_docs)
    shift_ids = {int(p.stem) for p in shifts_dir(league, team).glob("*.json")}
    shot_ids = {int(p.stem) for p in shots_dir(league, team).glob("*.json")}
    # "Unavailable for line stats" (docs/DATA-SOURCES.md 2.13): a PWHL
    # game whose scorer-on-ice alignment fell below ingest.py's
    # reliability threshold still has a real, written shots file (its
    # simple per-player shot table doesn't need shift alignment at
    # all), but is excluded from THIS feature's qualifying set, which
    # depends on shot<->shift attribution being trustworthy. Always
    # True for every NHL game (the field's own honest default).
    reliable_ids = {gid for gid in (shift_ids & shot_ids) if _line_attribution_reliable(league, team, gid)}
    qualifying_ids = shift_ids & shot_ids & reliable_ids
    qualifying_docs = [d for d in game_docs if d["game_id"] in qualifying_ids]

    base_result = {
        "games_with_shift_and_shot_data": len(qualifying_docs),
        "games_played": games_played,
        "since_date": qualifying_docs[0]["game_date"] if qualifying_docs else None,
        "through_date": qualifying_docs[-1]["game_date"] if qualifying_docs else None,
        "min_shared_toi_minutes": config["min_shared_toi_minutes"],
        "baseline_attempts_for_per_60": None,
        "baseline_attempts_against_per_60": None,
        "baseline_attempt_share": None,
        "most_effective": None,
        "least_effective": None,
    }

    if not qualifying_docs:
        return {**base_result, "status": STATUS_INSUFFICIENT_SHARED_ICE_TIME}

    # position_groups_and_display now returns a 3rd value (a per-game
    # position map, lines.py's own Borgiel bug fix, 2026-12-23) that
    # this feature doesn't use -- candidate_forward_trios below still
    # filters by the single season-wide (majority-vote) label, a known,
    # narrower version of the same potential mislabeling lines.py now
    # avoids; not fixed here, out of scope for that task (which was
    # scoped to the home page's Lines card, not Line Effectiveness).
    position_group_by_player, display_by_player, _position_group_by_player_game = position_groups_and_display(
        game_docs
    )

    games = [
        _load_game_record(
            league, team, doc["game_id"], min_strength_segment_seconds=min_strength_segment_seconds
        )
        for doc in qualifying_docs
    ]
    baseline = compute_team_baseline(games, tracked_team=team)
    base_result["baseline_attempts_for_per_60"] = baseline.attempts_for_per_60
    base_result["baseline_attempts_against_per_60"] = baseline.attempts_against_per_60
    base_result["baseline_attempt_share"] = baseline.attempt_share

    raw_shift_lists = [[s.to_dict() for s in g.shifts] for g in games]
    trios = candidate_forward_trios(
        raw_shift_lists, position_group_by_player, min_strength_segment_seconds=min_strength_segment_seconds
    )

    floor_seconds = config["min_shared_toi_minutes"] * SECONDS_PER_MINUTE
    entries = []
    for trio in trios:
        agg = aggregate_trio_across_games(games, trio, tracked_team=team)
        if agg.shared_ev_seconds < floor_seconds:
            continue
        entries.append(
            build_trio_entry(
                trio,
                agg,
                baseline=baseline,
                display_by_player=display_by_player,
                config=config,
                zone_data_available=zone_data_available,
            )
        )

    if len(entries) < MIN_TRIOS_TO_RANK:
        return {**base_result, "status": STATUS_INSUFFICIENT_SHARED_ICE_TIME}

    entries.sort(key=_ranking_key, reverse=True)
    base_result["most_effective"] = entries[0]
    base_result["least_effective"] = entries[-1]
    return {**base_result, "status": STATUS_OK}
