"""Deployment / linemates: who a player actually shares the ice with,
derived from real shift data -- not from similar total ice time, which
is not enough (two bottom-six lines can rotate with equal TOI and never
once be on the ice together). Every function here is pure (no I/O, no
network) so the hard-to-get-right math -- interval overlap, the
strength-state sweep, and the line-clustering algorithm -- is fully
unit-testable against synthetic fixtures.

**Definitions and limits (read this before trusting a number here):**

- **Period-local time, never a whole-game clock.** Every `ShiftInterval`
  (models.py) carries `start_seconds`/`end_seconds` elapsed *within its
  own period* (0 at that period's opening faceoff). Overlap and the
  strength-state sweep are computed one period at a time and then
  summed across periods. This sidesteps ever needing to know an
  overtime period's exact length (it varies by league/season/rule and
  is never guessed here) -- a whole-game absolute timeline was
  considered and rejected for exactly this reason.
- **Strength state is derived from skater COUNTS only, from the
  TRACKED team's perspective.** `ev` = equal skaters both sides (5v5,
  4v4, or 3v3 all count as `ev` -- this is about MAN-ADVANTAGE, not an
  absolute skater count), `pp` = tracked team has more skaters on ice,
  `pk` = tracked team has fewer. A moment where the tracked team has
  ZERO skaters recorded on ice (a gap between consecutive shifts, which
  real shift data has at every stoppage) is dead time, not a strength
  state, and is excluded from every tally below -- it isn't "on ice"
  for anyone we track.
- **Goalies are excluded upstream, not here.** By the time a
  `ShiftInterval` list reaches this module, goalies have already been
  filtered out (see sources/nhl.py's `exclude_goalie_ids`/
  sources/pwhl.py's equivalent) -- a goalie pulled for an extra attacker
  shows up correctly as a 6th tracked skater, with no special-casing
  needed here, because that 6th attacker's own shift is a normal skater
  shift.
- **Opponent players are only ever used in aggregate.** This module
  never computes an opponent's own linemates -- opponent shifts exist
  solely to get an accurate skater COUNT for the strength-state sweep.
  For NHL games using the HTML-report fallback, an opponent skater may
  have `player_id=None` (no reliable numeric id available without an
  extra live call -- see sources/nhl.py) and that's fine here, since
  identity is never used, only presence.
- **Clustering is a real algorithm with a documented tie rule, not a
  guess.** See `cluster_into_units`'s docstring for the exact
  greedy-merge procedure and tiebreaks.
- **Strength state is noisy second-by-second around line changes and
  penalties -- it only becomes reliable over a window, not at an
  instant.** Confirmed against two different real cross-checks: (1)
  NHL game 2026020367 -- every one of 123 real shot events' own
  `strength_state` (derived upstream from `situationCode`) matched the
  shift-derived state at that shot's own clock time, a clean 100%
  agreement; (2) PWHL game 373 -- a real, independently-confirmed
  penalty (Shiann Darkangelo, hooking minor, called at 1:32 elapsed in
  period 2) is NOT visible as one clean ~120-second `pk` block when
  checked second-by-second: the ~129-second window around it actually
  splits 53s `pk` / 39s `ev` / 34s `pp`, because real on-ice skater
  counts flicker for a second or two during every line change (a
  player's shift ending a beat before or after her new teammate's
  begins briefly reads as a false PP/PK, and a delayed-penalty call --
  playing it out until the non-offending team touches the puck before
  the penalized player actually leaves the ice -- adds a real further
  few seconds of lag between the official call and the on-ice count
  actually dropping). `pk` IS the plurality state in that window
  (confirming the penalty happened and was mostly served at 4-skaters),
  just not a clean single block. **Practical implication: trust this
  module's WINDOW-level aggregates (own_strength_seconds,
  pairwise_overlap_by_state, a season or last-N total) -- never read a
  single instant's `state_at` as a confident verdict**, and don't
  expect a strength-state timeline built this way to exactly match a
  play-by-play feed's own event-level strength tagging second-for-
  second, only in aggregate. `smooth_strength_segments` (see its own
  docstring) applies a majority-vote filter over the raw per-second
  state before any aggregate below is computed from real ingested
  data -- checked against the same Darkangelo window, honestly: at the
  config-driven default (5s), the window's segment count drops from 31
  to 12 and `pk` stays the largest single bucket, but it does NOT fully
  resolve into one clean block -- real shift data is recorded to the
  nearest second, and two players on the SAME team routinely end their
  shifts in the same recorded second while their replacement starts a
  second later, producing a genuine (if brief) skater-count miscount
  that a several-second window can't always out-vote. A threshold large
  enough to force a clean block on this example (20-30s) changes that
  window's own EV/PP/PK split by 30%+ and is NOT used as the default
  for exactly that reason -- see test_deployment.py's real-data
  smoothing tests for the unrounded numbers this paragraph is based on.
  **Conclusion stands regardless of threshold: never read or display a
  single instant's strength state.** The site must still never
  present or imply a single-instant strength read either way --
  smoothing makes the WINDOW-level aggregate more honest, it doesn't
  make an instant trustworthy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from wingdex_pipeline.models import ShiftInterval

StrengthState = Literal["ev", "pp", "pk"]

# A game's own already-ingested shift document is only trusted if every
# TRACKED-team skater's summed shift duration matches their real,
# independently-ingested boxscore TOI within this many seconds. The
# Phase D probe found EXACT (0-second) reconciliation for both the
# shift-chart API and the HTML-report fallback on every player checked;
# this small allowance is for real-world rounding/edge cases (a shift
# that starts or ends exactly on a period boundary, etc.), not evidence
# that larger drift is expected.
RECONCILIATION_TOLERANCE_SECONDS = 5

# A forward/defenseman needs at least this many seconds of 5v5 ice time
# in the scope window (season-to-date or last-N-games) to be considered
# a "regular" eligible for a line/pair slot -- excludes a one-game
# call-up or an emergency fill-in from distorting the depth chart.
# 10 minutes: enough for a handful of real shifts, not a cameo.
MIN_5V5_TOI_SECONDS_FOR_LINE_ELIGIBILITY = 600

# How many line slots this module will ever assign, per position group
# -- matches a standard NHL/PWHL bench shape (4 forward lines, 3 D
# pairs). A team with fewer eligible regulars than a position group's
# full slate (unit_size * max_units) still gets as many complete units
# as its eligible pool allows; anyone left over simply gets no L/D
# label (see `cluster_into_units`), never a manufactured short line.
MAX_FORWARD_LINES = 4
FORWARD_LINE_SIZE = 3
MAX_DEFENSE_PAIRS = 3
DEFENSE_PAIR_SIZE = 2

# A likely-goalie heuristic for the one case where this pipeline can't
# resolve a player's real identity/position directly (an NHL HTML-report
# opponent, whose jersey number can't be cross-referenced against a
# roster without an extra live call -- see sources/nhl.py). A goalie
# plays almost an entire period in a small number of long shifts; a
# skater plays many short ones. These thresholds are intentionally far
# from the real boundary (a skater practically never exceeds ~10
# minutes of ice time in one period, and a goalie who's pulled still
# logs most of a period before coming off) -- see sources/nhl.py's
# module docstring for where this is actually applied.
GOALIE_SHIFT_PATTERN_MIN_TOTAL_SECONDS = 2400  # 40+ min across a game
GOALIE_SHIFT_PATTERN_MAX_SHIFTS = 10


def is_likely_goalie_by_shift_pattern(*, total_seconds: int, shift_count: int) -> bool:
    """Heuristic fallback for identifying a goalie when no roster/id
    cross-reference is available (see module docstring). Not used for
    the tracked team, which always has a real roster to check against.
    """
    return (
        total_seconds >= GOALIE_SHIFT_PATTERN_MIN_TOTAL_SECONDS
        and shift_count <= GOALIE_SHIFT_PATTERN_MAX_SHIFTS
    )


@dataclass(frozen=True)
class StrengthSegment:
    """One maximal stretch of one period during which both teams'
    on-ice skater counts (tracked team's own skaters, and the
    opponent's) stayed constant. `state` is always from the tracked
    team's own perspective.
    """

    period: int
    start_seconds: int
    end_seconds: int
    tracked_count: int
    opp_count: int
    state: StrengthState

    @property
    def duration_seconds(self) -> int:
        return self.end_seconds - self.start_seconds


def _state_for_counts(tracked_count: int, opp_count: int) -> StrengthState:
    if tracked_count == opp_count:
        return "ev"
    return "pp" if tracked_count > opp_count else "pk"


def strength_segments_for_period(shifts: list[ShiftInterval], *, period: int) -> list[StrengthSegment]:
    """Sweep-line over one period's shifts (both teams): break the
    period into maximal segments where the tracked team's on-ice skater
    count and the opponent's are both constant. Segments where the
    tracked team has zero skaters on ice are dropped (dead time -- see
    module docstring); segments where the opponent has zero skaters
    (goalie pulled with a delayed penalty, extremely rare but real) are
    kept and correctly read as a tracked-team advantage.
    """
    period_shifts = [s for s in shifts if s.period == period]
    if not period_shifts:
        return []

    # Sweep-line: +1 at a shift's start, -1 at its end, one sweep per
    # team side (tracked vs not), bucketed by timestamp.
    events: dict[int, list[tuple[int, bool]]] = {}
    for s in period_shifts:
        events.setdefault(s.start_seconds, []).append((1, s.is_tracked_team))
        events.setdefault(s.end_seconds, []).append((-1, s.is_tracked_team))

    timestamps = sorted(events)
    segments: list[StrengthSegment] = []
    tracked_count = 0
    opp_count = 0
    for idx, t in enumerate(timestamps):
        for delta, is_tracked in events[t]:
            if is_tracked:
                tracked_count += delta
            else:
                opp_count += delta
        if idx + 1 >= len(timestamps):
            break
        segment_end = timestamps[idx + 1]
        if tracked_count <= 0:
            continue  # dead time / not on-ice for anyone we track
        segments.append(
            StrengthSegment(
                period=period,
                start_seconds=t,
                end_seconds=segment_end,
                tracked_count=tracked_count,
                opp_count=max(opp_count, 0),
                state=_state_for_counts(tracked_count, max(opp_count, 0)),
            )
        )
    return segments


def all_strength_segments(shifts: list[ShiftInterval]) -> list[StrengthSegment]:
    """Every period's segments, in order. Convenience wrapper over
    `strength_segments_for_period` for a whole game's shift list.
    """
    periods = sorted({s.period for s in shifts})
    out: list[StrengthSegment] = []
    for period in periods:
        out.extend(strength_segments_for_period(shifts, period=period))
    return out


def smooth_strength_segments(
    segments: list[StrengthSegment], *, min_segment_seconds: int
) -> list[StrengthSegment]:
    """Replace every second's raw strength read with the MAJORITY state
    in a `min_segment_seconds`-wide window centered on it, before any
    aggregate (own_strength_seconds, pairwise_overlap_by_state, a
    season or last-N total) is computed -- a standard mode/majority
    filter for a noisy discrete state sequence, rather than treating
    every brief skater-count flicker around a line change or a
    delayed-penalty call as its own real strength state. See this
    module's docstring, "Strength state is noisy second-by-second...",
    for the real finding this exists to mitigate (a real PWHL
    penalty-kill window checked second-by-second split 53s pk / 39s ev
    / 34s pp rather than reading as one clean pk block).

    **Algorithm, per period:** materialize the period's raw state at
    every whole second (dead-time seconds -- no segment covers them --
    are left as a gap, never voted on or guessed). For each covered
    second, the smoothed state is whichever of ev/pp/pk has the most
    seconds within `[t - min_segment_seconds, t + min_segment_seconds]`
    of the RAW sequence; ties go to the second's own raw state if it's
    among the tied states, else to ev, then pp, then pk, for a fully
    deterministic result. The smoothed per-second sequence is then
    run-length-encoded back into segments. This reassigns seconds
    between EV/PP/PK buckets, it never drops them, so a whole period's
    (and a whole game's) total tracked duration is exactly preserved --
    only the seconds inside genuinely noisy stretches move between
    buckets, which is why this does not materially change season-level
    EV/PP/PK totals even though it does clean up a noisy short-window
    read (see test_deployment.py's real-data check against the
    Darkangelo window for the concrete numbers this claim rests on).
    **This is a real mitigation, not a cure**: a window majority vote
    can still be wrong if the genuine underlying noise in a stretch is
    wider than the window itself (seen on real data -- the window
    directly surrounding a real penalty call did not fully resolve to
    one clean block even after smoothing; see that same test for the
    honest, unrounded numbers). The site must still never present or
    imply a single-instant strength read either way -- this makes the
    WINDOW-level aggregate more honest, it doesn't make an instant
    trustworthy.

    `min_segment_seconds` is read from `config/leagues.json`'s
    `deployment.min_strength_segment_seconds` per league (see
    league_config.min_strength_segment_seconds) -- passed in here
    rather than looked up directly, since this module stays pure (no
    I/O) by design.
    """
    by_period: dict[int, list[StrengthSegment]] = {}
    for seg in segments:
        by_period.setdefault(seg.period, []).append(seg)

    out: list[StrengthSegment] = []
    for period in sorted(by_period):
        out.extend(_smooth_one_period(by_period[period], min_segment_seconds))
    return out


def _smooth_one_period(segments: list[StrengthSegment], min_segment_seconds: int) -> list[StrengthSegment]:
    if not segments:
        return []
    period = segments[0].period
    period_start = min(s.start_seconds for s in segments)
    period_end = max(s.end_seconds for s in segments)

    # Per-second raw state (None = dead time, no segment covers it).
    raw: list[StrengthState | None] = [None] * (period_end - period_start)
    for seg in segments:
        for t in range(seg.start_seconds, seg.end_seconds):
            raw[t - period_start] = seg.state

    # Tie-break order: a tied state wins if it's the second's own raw
    # state, else ev, then pp, then pk -- fully deterministic either way.
    tie_order: tuple[StrengthState, ...] = ("ev", "pp", "pk")

    smoothed: list[StrengthState | None] = [None] * len(raw)
    for i, own_state in enumerate(raw):
        if own_state is None:
            continue
        lo = max(0, i - min_segment_seconds)
        hi = min(len(raw), i + min_segment_seconds + 1)
        counts: dict[StrengthState, int] = {}
        for s in raw[lo:hi]:
            if s is not None:
                counts[s] = counts.get(s, 0) + 1
        best_count = max(counts.values())
        tied = [s for s, c in counts.items() if c == best_count]
        if len(tied) == 1:
            smoothed[i] = tied[0]
        elif own_state in tied:
            smoothed[i] = own_state
        else:
            smoothed[i] = next(s for s in tie_order if s in tied)

    # Run-length-encode the smoothed per-second sequence back into
    # segments, skipping dead-time gaps.
    out: list[StrengthSegment] = []
    run_state: StrengthState | None = None
    run_start = 0
    for i in range(len(smoothed) + 1):
        state = smoothed[i] if i < len(smoothed) else None
        if state != run_state:
            if run_state is not None:
                out.append(
                    StrengthSegment(
                        period=period,
                        start_seconds=period_start + run_start,
                        end_seconds=period_start + i,
                        # -1 sentinel: a smoothed segment can straddle
                        # several different raw skater counts, so there
                        # is no single real tracked_count/opp_count to
                        # report here -- only `.state` (and `.period`/
                        # `.start_seconds`/`.end_seconds`) is meaningful
                        # post-smoothing, which is all every consumer in
                        # this module (own_strength_seconds,
                        # pairwise_overlap_by_state, state_at) reads.
                        tracked_count=-1,
                        opp_count=-1,
                        state=run_state,
                    )
                )
            run_state = state
            run_start = i
    return out


def state_at(segments: list[StrengthSegment], *, period: int, elapsed_seconds: int) -> StrengthState | None:
    """The derived strength state at one exact (period, elapsed-seconds)
    moment, or None if no segment covers it (dead time, or a moment
    before the first/after the last recorded shift that period).
    """
    for seg in segments:
        if seg.period == period and seg.start_seconds <= elapsed_seconds < seg.end_seconds:
            return seg.state
    return None


def own_strength_seconds(
    shifts: list[ShiftInterval], segments: list[StrengthSegment], *, player_id: int
) -> dict[StrengthState, int]:
    """One tracked player's own EV/PP/PK ice time, in seconds, for this
    game -- intersect their own shifts against the period's strength
    segments.
    """
    totals: dict[StrengthState, int] = {"ev": 0, "pp": 0, "pk": 0}
    own_shifts = [s for s in shifts if s.player_id == player_id]
    for shift in own_shifts:
        for seg in segments:
            if seg.period != shift.period:
                continue
            overlap_start = max(shift.start_seconds, seg.start_seconds)
            overlap_end = min(shift.end_seconds, seg.end_seconds)
            if overlap_end > overlap_start:
                totals[seg.state] += overlap_end - overlap_start
    return totals


def own_shift_intervals_by_state(
    shifts: list[ShiftInterval], segments: list[StrengthSegment], *, player_id: int, state: StrengthState
) -> list[tuple[int, int, int]]:
    """One tracked player's own (period, start, end) on-ice stretches
    at a single strength state -- the interval-list sibling of
    `own_strength_seconds` (which only returns a total). Deployment-
    impact task (2026-12-23): used to decide, per shot event, whether
    this one player (not a trio -- see `triple_shift_overlap_intervals`
    for that) was on the ice at the moment it happened.
    """
    out: list[tuple[int, int, int]] = []
    own_shifts = [s for s in shifts if s.player_id == player_id]
    for shift in own_shifts:
        for seg in segments:
            if seg.period != shift.period or seg.state != state:
                continue
            overlap_start = max(shift.start_seconds, seg.start_seconds)
            overlap_end = min(shift.end_seconds, seg.end_seconds)
            if overlap_end > overlap_start:
                out.append((shift.period, overlap_start, overlap_end))
    return out


def pairwise_shift_overlap_intervals(
    shifts_a: list[ShiftInterval], shifts_b: list[ShiftInterval]
) -> list[tuple[int, int, int]]:
    """Every (period, start, end) stretch during which both players'
    own shifts overlapped -- before any strength-state attribution.
    """
    out: list[tuple[int, int, int]] = []
    for a in shifts_a:
        for b in shifts_b:
            if a.period != b.period:
                continue
            start = max(a.start_seconds, b.start_seconds)
            end = min(a.end_seconds, b.end_seconds)
            if end > start:
                out.append((a.period, start, end))
    return out


def triple_shift_overlap_intervals(
    shifts_a: list[ShiftInterval],
    shifts_b: list[ShiftInterval],
    shifts_c: list[ShiftInterval],
) -> list[tuple[int, int, int]]:
    """Every (period, start, end) stretch during which all THREE players'
    own shifts overlapped simultaneously -- generalizes
    `pairwise_shift_overlap_intervals` (pairwise) by intersecting its result
    against a third player's shifts. "All three on the ice together"
    can't be derived from the three pairwise overlaps alone (A+B and
    B+C can each be real overlaps at different moments without A, B,
    and C ever sharing the ice all at once) -- used for forward-trio
    shared-ice-time (metrics/line_effectiveness.py), the one place this
    module needs a three-way intersection rather than a two-way one.
    """
    ab = pairwise_shift_overlap_intervals(shifts_a, shifts_b)
    out: list[tuple[int, int, int]] = []
    for period, start, end in ab:
        for c in shifts_c:
            if c.period != period:
                continue
            overlap_start = max(start, c.start_seconds)
            overlap_end = min(end, c.end_seconds)
            if overlap_end > overlap_start:
                out.append((period, overlap_start, overlap_end))
    return out


def restrict_intervals_to_state(
    intervals: list[tuple[int, int, int]],
    segments: list[StrengthSegment],
    *,
    state: StrengthState,
) -> list[tuple[int, int, int]]:
    """Every sub-interval of `intervals` that falls within a segment of
    the given strength `state` -- the same "intersect against segments"
    pattern `own_strength_seconds`/`pairwise_overlap_by_state` already
    use for one player's own shifts, generalized to an arbitrary
    interval list (e.g. a triple-overlap result) so a caller can ask
    "how much of this stretch was at 5v5 (ev)" without duplicating the
    intersection logic.
    """
    out: list[tuple[int, int, int]] = []
    for period, start, end in intervals:
        for seg in segments:
            if seg.period != period or seg.state != state:
                continue
            overlap_start = max(start, seg.start_seconds)
            overlap_end = min(end, seg.end_seconds)
            if overlap_end > overlap_start:
                out.append((period, overlap_start, overlap_end))
    return out


def seconds_in_intervals(intervals: list[tuple[int, int, int]]) -> int:
    """Total duration of a list of (period, start, end) intervals --
    trivial, but named so callers don't re-derive the same one-liner
    (and so a reviewer doesn't have to check each call site's math).
    """
    return sum(end - start for _, start, end in intervals)


def is_within_intervals(intervals: list[tuple[int, int, int]], *, period: int, elapsed_seconds: int) -> bool:
    """Whether one exact (period, elapsed-seconds) moment falls inside
    any of `intervals` -- used to decide whether a single shot event
    happened while a given trio was on the ice together (see
    metrics/line_effectiveness.py's shot-attribution step). `intervals`
    use the same half-open [start, end) convention as a `ShiftInterval`
    and a `StrengthSegment`.
    """
    return any(p == period and start <= elapsed_seconds < end for p, start, end in intervals)


def pairwise_overlap_by_state(
    shifts: list[ShiftInterval],
    segments: list[StrengthSegment],
    *,
    player_a: int,
    player_b: int,
) -> dict[StrengthState, int]:
    """Shared ice seconds between two tracked teammates, split into
    EV/PP/PK buckets -- a single overlapping shift is split across
    buckets if the strength state changed mid-shift (e.g. a penalty
    called while both were already on the ice).
    """
    shifts_a = [s for s in shifts if s.player_id == player_a]
    shifts_b = [s for s in shifts if s.player_id == player_b]
    totals: dict[StrengthState, int] = {"ev": 0, "pp": 0, "pk": 0}
    for period, start, end in pairwise_shift_overlap_intervals(shifts_a, shifts_b):
        for seg in segments:
            if seg.period != period:
                continue
            overlap_start = max(start, seg.start_seconds)
            overlap_end = min(end, seg.end_seconds)
            if overlap_end > overlap_start:
                totals[seg.state] += overlap_end - overlap_start
    return totals


def shift_count_and_total(shifts: list[ShiftInterval], *, player_id: int) -> tuple[int, int]:
    """(shift count, total seconds) for one player, across every period
    supplied -- used for average-shift-length/shifts-per-game.
    """
    own = [s for s in shifts if s.player_id == player_id]
    return len(own), sum(s.duration_seconds for s in own)


# --- Line clustering -------------------------------------------------


def cluster_into_units(
    overlap_seconds: dict[frozenset[int], float],
    toi_seconds: dict[int, float],
    *,
    unit_size: int,
    max_units: int,
) -> list[list[int]]:
    """Greedy agglomerative clustering into fixed-size units (a forward
    trio or a defense pair), ranked by the unit's own total ice time.

    **Algorithm** (deliberately simple and fully deterministic):
    1. Eligible players are the top `unit_size * max_units` players by
       individual ice time (`toi_seconds`), already filtered by the
       caller to a minimum-sample floor. If fewer are eligible, as many
       FULL units as the pool allows are still built; a remainder
       smaller than `unit_size` is dropped (never a manufactured short
       line -- the caller decides what "no line" means for those
       players).
    2. Start every eligible player as their own singleton cluster.
    3. Repeat: among every pair of distinct clusters whose COMBINED
       size is <= `unit_size`, merge whichever pair has the highest
       **average** pairwise shared seconds between their members (the
       average, not the sum, so a singleton joining an existing pair
       isn't penalized relative to two singletons merging). This is
       the step that makes the result depend on who actually shared
       the ice, not on raw total minutes -- two players can have
       identical season TOI and never be clustered together if they
       were never on the ice at the same time.
    4. Ties are broken, in order: (a) the merge with the higher combined
       ice time, (b) the merge whose lowest player_id is numerically
       smallest -- arbitrary but fully reproducible, never a coin flip.
    5. Stop when no two clusters can merge without exceeding
       `unit_size`.
    6. Rank the finished clusters by total ice time, descending (L1 is
       the highest-ice-time trio, etc.).
    """
    eligible = sorted(toi_seconds, key=lambda p: (-toi_seconds[p], p))
    pool_size = (len(eligible) // unit_size) * unit_size
    pool_size = min(pool_size, unit_size * max_units)
    pool = eligible[:pool_size]

    def shared(a: int, b: int) -> float:
        return overlap_seconds.get(frozenset((a, b)), 0.0)

    clusters: list[list[int]] = [[p] for p in pool]

    while True:
        best_key: tuple[float, float, int] | None = None
        best_pair: tuple[int, int] | None = None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                combined = clusters[i] + clusters[j]
                if len(combined) > unit_size:
                    continue
                cross_pairs = [(a, b) for a in clusters[i] for b in clusters[j]]
                affinity = sum(shared(a, b) for a, b in cross_pairs) / len(cross_pairs)
                combined_toi = sum(toi_seconds[p] for p in combined)
                min_id = min(combined)
                key = (affinity, combined_toi, -min_id)
                if best_key is None or key > best_key:
                    best_key = key
                    best_pair = (i, j)
        if best_pair is None:
            break
        i, j = best_pair
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]

    full_units = [c for c in clusters if len(c) == unit_size]
    full_units.sort(key=lambda c: -sum(toi_seconds[p] for p in c))
    return full_units


def top_linemates(
    overlap_seconds: dict[frozenset[int], float],
    *,
    player_id: int,
    own_toi_seconds: float,
    limit: int = 3,
) -> list[dict[str, float]]:
    """This player's top N teammates by shared seconds in some scope
    (5v5/PP/PK, whichever `overlap_seconds` was built for), with each
    entry's share of the PLAYER's own ice time in that same scope --
    "how much of my own 5v5 time did I spend with this linemate", not
    the linemate's own share.
    """
    shared: list[tuple[int, float]] = []
    for key, seconds in overlap_seconds.items():
        if player_id not in key or seconds <= 0:
            continue
        other = next(p for p in key if p != player_id)
        shared.append((other, seconds))
    shared.sort(key=lambda t: (-t[1], t[0]))
    out = []
    for other_id, seconds in shared[:limit]:
        share = (seconds / own_toi_seconds) if own_toi_seconds > 0 else None
        out.append({"player_id": other_id, "shared_seconds": seconds, "share_of_own_time": share})
    return out


def best_pk_partner(
    overlap_seconds_pk: dict[frozenset[int], float], *, player_id: int
) -> dict[str, float] | None:
    """This player's single most-shared penalty-kill partner, or None
    if they have no recorded PK overlap with anyone this scope.
    """
    matches = top_linemates(overlap_seconds_pk, player_id=player_id, own_toi_seconds=0, limit=1)
    return matches[0] if matches else None


def filter_overlap_to_group(
    overlap_seconds: dict[frozenset[int], float],
    position_group_by_player: dict[int, str],
    *,
    player_id: int,
) -> dict[frozenset[int], float]:
    """Linemates bug fix (2026-12-23): restrict an overlap dict down to
    only the pairs where the OTHER player shares `player_id`'s own
    position group, before it's ever handed to `top_linemates`/
    `best_pk_partner` -- those two functions are intentionally generic
    (they rank by shared seconds alone, no position awareness), so the
    position scoping has to happen at the call site, once, here.

    **The real bug this fixes**: `aggregate_games`'s `overlap_5v5`/
    `overlap_pk` are built across every pair of tracked teammates with
    no position filter at all -- a forward's "top linemates" could
    include a defenseman he happened to share a lot of 5v5 ice with
    (e.g. a real case: Moritz Seider showing up in Lucas Raymond's top
    linemates). A forward's real linemates are other forwards (C/L/R);
    a defenseman's real partners are other defensemen. Power-play units
    are deliberately NOT filtered this way (a real PP unit is usually a
    genuine mix of forwards and defensemen, e.g. 4F+1D) -- this helper
    is only ever applied to the 5v5-linemates and PK-partner call
    sites, never to `overlap_pp`.

    A player with no recorded position group (should not happen for a
    tracked team's own skater, but defensive regardless) is excluded
    from the result rather than assumed to match -- same "never guess"
    posture as the rest of this module.
    """
    own_group = position_group_by_player.get(player_id)
    if own_group is None:
        return {}
    out: dict[frozenset[int], float] = {}
    for key, seconds in overlap_seconds.items():
        if player_id not in key:
            continue
        other = next(p for p in key if p != player_id)
        if position_group_by_player.get(other) == own_group:
            out[key] = seconds
    return out
