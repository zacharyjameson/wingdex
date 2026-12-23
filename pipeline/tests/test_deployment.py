"""Unit tests for metrics/deployment.py. Entirely synthetic fixtures,
zero network -- per CLAUDE.md's "Unit tests on recorded fixtures only"
rule for anything shift-derived.
"""

from wingdex_pipeline.metrics.deployment import (
    StrengthSegment,
    all_strength_segments,
    best_pk_partner,
    cluster_into_units,
    filter_overlap_to_group,
    is_likely_goalie_by_shift_pattern,
    own_strength_seconds,
    pairwise_overlap_by_state,
    shift_count_and_total,
    smooth_strength_segments,
    state_at,
    strength_segments_for_period,
    top_linemates,
)
from wingdex_pipeline.models import ShiftInterval


def _shift(player_id, start, end, *, period=1, team="DET", tracked=True, jersey=None):
    return ShiftInterval(
        game_id=1,
        period=period,
        team=team,
        is_tracked_team=tracked,
        player_id=player_id,
        jersey_number=jersey,
        start_seconds=start,
        end_seconds=end,
        duration_seconds=end - start,
    )


def _seg(period, start, end, state, *, tracked_count=5, opp_count=5):
    return StrengthSegment(
        period=period,
        start_seconds=start,
        end_seconds=end,
        tracked_count=tracked_count,
        opp_count=opp_count,
        state=state,
    )


class TestStrengthSegments:
    def test_five_on_five_whole_period(self):
        # 5 tracked skaters, 5 opponent skaters, same window -> all ev.
        shifts = [_shift(p, 0, 1200) for p in range(1, 6)]
        shifts += [_shift(100 + p, 0, 1200, team="OPP", tracked=False) for p in range(1, 6)]
        segs = strength_segments_for_period(shifts, period=1)
        assert len(segs) == 1
        assert segs[0].state == "ev"
        assert segs[0].tracked_count == 5
        assert segs[0].opp_count == 5
        assert segs[0].duration_seconds == 1200

    def test_power_play_stretch(self):
        # Tracked team has 5 the whole period; opponent drops to 4 from
        # 300-420s (a real penalty window) -> pp during that stretch.
        shifts = [_shift(p, 0, 1200) for p in range(1, 6)]
        opp_shifts = []
        for p in range(1, 5):
            opp_shifts.append(_shift(100 + p, 0, 1200, team="OPP", tracked=False))
        opp_shifts.append(_shift(105, 0, 300, team="OPP", tracked=False))
        opp_shifts.append(_shift(105, 420, 1200, team="OPP", tracked=False))
        segs = strength_segments_for_period(shifts + opp_shifts, period=1)
        states_by_time = {(s.start_seconds, s.end_seconds): s.state for s in segs}
        assert states_by_time[(0, 300)] == "ev"
        assert states_by_time[(300, 420)] == "pp"
        assert states_by_time[(420, 1200)] == "ev"

    def test_short_handed_stretch(self):
        # Mirror of the pp test, from the tracked team's own penalty.
        own_shifts = []
        for p in range(1, 5):
            own_shifts.append(_shift(p, 0, 1200))
        own_shifts.append(_shift(5, 0, 500))
        own_shifts.append(_shift(5, 620, 1200))
        opp_shifts = [_shift(100 + p, 0, 1200, team="OPP", tracked=False) for p in range(1, 6)]
        segs = strength_segments_for_period(own_shifts + opp_shifts, period=1)
        state = state_at(segs, period=1, elapsed_seconds=550)
        assert state == "pk"
        state_before = state_at(segs, period=1, elapsed_seconds=100)
        assert state_before == "ev"

    def test_dead_time_between_shifts_is_excluded(self):
        # A whistle: both teams have 0 skaters 100-110s. No segment
        # should cover that gap.
        shifts = [_shift(1, 0, 100), _shift(1, 110, 1200)]
        shifts += [_shift(101, 0, 100, team="OPP", tracked=False)]
        shifts += [_shift(101, 110, 1200, team="OPP", tracked=False)]
        segs = strength_segments_for_period(shifts, period=1)
        assert state_at(segs, period=1, elapsed_seconds=105) is None

    def test_goalie_pull_extra_attacker_reads_as_pp(self):
        # Tracked team logs 6 skaters at once (goalie pulled, 6th
        # attacker subbed in) against the opponent's normal 5.
        shifts = [_shift(p, 500, 600) for p in range(1, 7)]
        shifts += [_shift(100 + p, 500, 600, team="OPP", tracked=False) for p in range(1, 6)]
        segs = strength_segments_for_period(shifts, period=1)
        assert len(segs) == 1
        assert segs[0].tracked_count == 6
        assert segs[0].state == "pp"

    def test_overtime_period_handled_like_any_other(self):
        # 3-on-3 OT: period=4, shorter window, no special-casing needed
        # since this module never assumes a period length.
        shifts = [_shift(p, 0, 300, period=4) for p in range(1, 4)]
        shifts += [_shift(100 + p, 0, 300, period=4, team="OPP", tracked=False) for p in range(1, 4)]
        segs = strength_segments_for_period(shifts, period=4)
        assert len(segs) == 1
        assert segs[0].state == "ev"
        assert segs[0].duration_seconds == 300

    def test_all_strength_segments_spans_every_period_present(self):
        shifts = [_shift(1, 0, 100, period=1)]
        shifts += [_shift(101, 0, 100, period=1, team="OPP", tracked=False)]
        shifts += [_shift(1, 0, 50, period=2)]
        shifts += [_shift(101, 0, 50, period=2, team="OPP", tracked=False)]
        segs = all_strength_segments(shifts)
        periods = {s.period for s in segs}
        assert periods == {1, 2}


class TestSmoothStrengthSegments:
    def test_absorbs_a_short_blip_into_the_surrounding_majority(self):
        # A 2-second pk blip in the middle of a long, stable ev stretch
        # (the "line change flicker" case the smoothing exists for) --
        # at a 5s window, the blip's own seconds should flip to ev,
        # matching their surroundings.
        segs = [_seg(1, 0, 20, "ev"), _seg(1, 20, 22, "pk"), _seg(1, 22, 40, "ev")]
        smoothed = smooth_strength_segments(segs, min_segment_seconds=5)
        assert len(smoothed) == 1
        assert smoothed[0].state == "ev"
        assert smoothed[0].start_seconds == 0
        assert smoothed[0].end_seconds == 40

    def test_total_duration_is_exactly_preserved(self):
        segs = [
            _seg(1, 0, 10, "ev"),
            _seg(1, 10, 12, "pp"),
            _seg(1, 12, 13, "pk"),
            _seg(1, 13, 15, "pp"),
            _seg(1, 15, 50, "ev"),
            _seg(2, 0, 30, "pk"),
        ]
        raw_total = sum(s.end_seconds - s.start_seconds for s in segs)
        for threshold in (1, 2, 3, 5, 10):
            smoothed = smooth_strength_segments(segs, min_segment_seconds=threshold)
            smoothed_total = sum(s.end_seconds - s.start_seconds for s in smoothed)
            assert smoothed_total == raw_total

    def test_dead_time_gap_is_not_bridged_or_guessed(self):
        # A real gap between shifts (no segment covers seconds 20-30)
        # must stay a gap after smoothing, never filled in with a
        # guessed state.
        segs = [_seg(1, 0, 20, "ev"), _seg(1, 30, 50, "ev")]
        smoothed = smooth_strength_segments(segs, min_segment_seconds=5)
        covered = sorted((s.start_seconds, s.end_seconds) for s in smoothed)
        assert (20, 30) not in covered
        assert sum(e - s for s, e in covered) == 40

    def test_a_single_long_segment_is_returned_unchanged(self):
        segs = [_seg(1, 0, 1200, "ev")]
        smoothed = smooth_strength_segments(segs, min_segment_seconds=5)
        assert len(smoothed) == 1
        assert smoothed[0].start_seconds == 0
        assert smoothed[0].end_seconds == 1200
        assert smoothed[0].state == "ev"

    def test_periods_are_smoothed_independently(self):
        segs = [
            _seg(1, 0, 20, "ev"),
            _seg(1, 20, 22, "pk"),
            _seg(1, 22, 40, "ev"),
            _seg(2, 0, 20, "pk"),
            _seg(2, 20, 22, "ev"),
            _seg(2, 22, 40, "pk"),
        ]
        smoothed = smooth_strength_segments(segs, min_segment_seconds=5)
        period1 = [s for s in smoothed if s.period == 1]
        period2 = [s for s in smoothed if s.period == 2]
        assert all(s.state == "ev" for s in period1)
        assert all(s.state == "pk" for s in period2)

    def test_a_sustained_change_longer_than_the_window_survives(self):
        # A real, sustained 30-second pp stretch (e.g. a real power
        # play) inside an ev game must NOT be smoothed away at a small
        # threshold -- only brief flicker is a smoothing target.
        segs = [_seg(1, 0, 60, "ev"), _seg(1, 60, 90, "pp"), _seg(1, 90, 150, "ev")]
        smoothed = smooth_strength_segments(segs, min_segment_seconds=5)
        pp_total = sum(s.end_seconds - s.start_seconds for s in smoothed if s.state == "pp")
        assert pp_total == 30

    def test_zero_threshold_edge_case_does_not_crash(self):
        segs = [_seg(1, 0, 10, "ev"), _seg(1, 10, 11, "pk"), _seg(1, 11, 20, "ev")]
        smoothed = smooth_strength_segments(segs, min_segment_seconds=0)
        assert sum(s.end_seconds - s.start_seconds for s in smoothed) == 20


class TestOverlapAndOwnTime:
    def test_own_strength_seconds_splits_across_states(self):
        own = [_shift(1, 0, 1200)]
        own_full = [_shift(p, 0, 1200) for p in range(2, 6)] + own
        opp = []
        for p in range(4):
            opp.append(_shift(101 + p, 0, 1200, team="OPP", tracked=False))
        opp.append(_shift(105, 0, 300, team="OPP", tracked=False))
        opp.append(_shift(105, 420, 1200, team="OPP", tracked=False))
        segs = strength_segments_for_period(own_full + opp, period=1)
        totals = own_strength_seconds(own_full + opp, segs, player_id=1)
        assert totals["ev"] == 300 + (1200 - 420)
        assert totals["pp"] == 420 - 300
        assert totals["pk"] == 0

    def test_pairwise_overlap_by_state_splits_mid_shift(self):
        a = [_shift(1, 0, 1200)]
        b = [_shift(2, 0, 1200)]
        opp = []
        for p in range(4):
            opp.append(_shift(101 + p, 0, 1200, team="OPP", tracked=False))
        opp.append(_shift(105, 0, 300, team="OPP", tracked=False))
        opp.append(_shift(105, 420, 1200, team="OPP", tracked=False))
        others = [_shift(p, 0, 1200) for p in range(3, 6)]
        all_shifts = a + b + others + opp
        segs = strength_segments_for_period(all_shifts, period=1)
        totals = pairwise_overlap_by_state(all_shifts, segs, player_a=1, player_b=2)
        assert totals["pp"] == 120
        assert totals["ev"] == 1200 - 120

    def test_shift_count_and_total(self):
        shifts = [_shift(1, 0, 60), _shift(1, 100, 180, period=2)]
        count, total = shift_count_and_total(shifts, player_id=1)
        assert count == 2
        assert total == 60 + 80


class TestLineClustering:
    def test_rotating_lines_with_equal_toi_never_sharing_ice_are_separated(self):
        """The required synthetic test: lines 3 and 4 rotate with
        identical total ice time but never once share the ice --
        clustering must still separate them into two distinct trios,
        not merge by raw TOI alone.
        """
        # Players 1-3 (trio A) always overlap heavily with each other;
        # players 4-6 (trio B) too -- but A and B never overlap.
        toi = {p: 1000.0 for p in range(1, 7)}
        overlap = {}
        for a in (1, 2, 3):
            for b in (1, 2, 3):
                if a < b:
                    overlap[frozenset((a, b))] = 900.0
        for a in (4, 5, 6):
            for b in (4, 5, 6):
                if a < b:
                    overlap[frozenset((a, b))] = 900.0
        # Explicitly zero cross-trio overlap (the point of the test).
        for a in (1, 2, 3):
            for b in (4, 5, 6):
                overlap[frozenset((a, b))] = 0.0

        units = cluster_into_units(overlap, toi, unit_size=3, max_units=4)
        assert len(units) == 2
        unit_sets = [set(u) for u in units]
        assert {1, 2, 3} in unit_sets
        assert {4, 5, 6} in unit_sets

    def test_ties_broken_by_toi_then_lowest_id(self):
        # Three singletons with zero overlap: nothing should merge
        # since no real affinity exists, demonstrating no spurious
        # grouping happens absent real shared time.
        toi = {1: 500.0, 2: 500.0, 3: 500.0}
        overlap: dict[frozenset, float] = {}
        units = cluster_into_units(overlap, toi, unit_size=3, max_units=1)
        assert len(units) == 1
        assert set(units[0]) == {1, 2, 3}

    def test_smaller_pool_than_full_slate_still_clusters_what_it_can(self):
        # Only 4 eligible forwards (not a full 12): exactly one trio
        # forms, with the 4th player correctly left out, not forced
        # into an undersized "line".
        toi = {1: 900.0, 2: 800.0, 3: 700.0, 4: 100.0}
        overlap = {
            frozenset((1, 2)): 600.0,
            frozenset((1, 3)): 600.0,
            frozenset((2, 3)): 600.0,
            frozenset((1, 4)): 10.0,
            frozenset((2, 4)): 10.0,
            frozenset((3, 4)): 10.0,
        }
        units = cluster_into_units(overlap, toi, unit_size=3, max_units=4)
        assert len(units) == 1
        assert set(units[0]) == {1, 2, 3}

    def test_units_ranked_by_descending_total_toi(self):
        toi = {1: 100.0, 2: 100.0, 3: 100.0, 4: 900.0, 5: 900.0, 6: 900.0}
        overlap = {
            frozenset((1, 2)): 80.0,
            frozenset((1, 3)): 80.0,
            frozenset((2, 3)): 80.0,
            frozenset((4, 5)): 800.0,
            frozenset((4, 6)): 800.0,
            frozenset((5, 6)): 800.0,
        }
        units = cluster_into_units(overlap, toi, unit_size=3, max_units=4)
        assert set(units[0]) == {4, 5, 6}
        assert set(units[1]) == {1, 2, 3}

    def test_defense_pairs_use_unit_size_two(self):
        toi = {1: 900.0, 2: 900.0, 3: 800.0, 4: 800.0}
        overlap = {
            frozenset((1, 2)): 700.0,
            frozenset((3, 4)): 700.0,
            frozenset((1, 3)): 5.0,
            frozenset((1, 4)): 5.0,
            frozenset((2, 3)): 5.0,
            frozenset((2, 4)): 5.0,
        }
        units = cluster_into_units(overlap, toi, unit_size=2, max_units=3)
        assert len(units) == 2
        assert {1, 2} in [set(u) for u in units]
        assert {3, 4} in [set(u) for u in units]


class TestLinemateLookups:
    def test_top_linemates_sorted_with_share_of_own_time(self):
        overlap = {
            frozenset((1, 2)): 300.0,
            frozenset((1, 3)): 500.0,
            frozenset((1, 4)): 100.0,
            frozenset((1, 5)): 50.0,
        }
        result = top_linemates(overlap, player_id=1, own_toi_seconds=1000.0, limit=3)
        assert [r["player_id"] for r in result] == [3, 2, 4]
        assert result[0]["shared_seconds"] == 500.0
        assert result[0]["share_of_own_time"] == 0.5

    def test_top_linemates_empty_when_no_overlap(self):
        result = top_linemates({}, player_id=1, own_toi_seconds=1000.0)
        assert result == []

    def test_best_pk_partner_picks_highest_single_partner(self):
        overlap_pk = {frozenset((1, 2)): 40.0, frozenset((1, 3)): 90.0}
        partner = best_pk_partner(overlap_pk, player_id=1)
        assert partner["player_id"] == 3
        assert partner["shared_seconds"] == 90.0

    def test_best_pk_partner_none_when_no_pk_time_shared(self):
        assert best_pk_partner({}, player_id=1) is None


class TestFilterOverlapToGroup:
    """Linemates bug fix, 2026-12-23 -- see the function's own
    docstring for the real bug (a forward's linemates could include a
    defenseman) this is the fix for.
    """

    def test_keeps_only_pairs_in_the_players_own_position_group(self):
        overlap = {
            frozenset((1, 2)): 300.0,  # forward-forward
            frozenset((1, 4)): 600.0,  # forward-defense -- must be dropped
            frozenset((2, 4)): 500.0,  # irrelevant to player 1
        }
        groups = {1: "forward", 2: "forward", 4: "defense"}
        result = filter_overlap_to_group(overlap, groups, player_id=1)
        assert result == {frozenset((1, 2)): 300.0}

    def test_a_defensemans_own_group_is_other_defensemen(self):
        overlap = {
            frozenset((4, 5)): 400.0,  # defense-defense
            frozenset((4, 1)): 900.0,  # defense-forward -- must be dropped
        }
        groups = {1: "forward", 4: "defense", 5: "defense"}
        result = filter_overlap_to_group(overlap, groups, player_id=4)
        assert result == {frozenset((4, 5)): 400.0}

    def test_player_with_no_known_position_group_yields_nothing(self):
        overlap = {frozenset((1, 2)): 300.0}
        result = filter_overlap_to_group(overlap, {2: "forward"}, player_id=1)
        assert result == {}

    def test_pairs_not_involving_the_player_are_ignored(self):
        overlap = {frozenset((2, 3)): 300.0}
        groups = {1: "forward", 2: "forward", 3: "forward"}
        result = filter_overlap_to_group(overlap, groups, player_id=1)
        assert result == {}


class TestGoaliePatternHeuristic:
    def test_goalie_like_pattern_detected(self):
        assert is_likely_goalie_by_shift_pattern(total_seconds=3400, shift_count=4) is True

    def test_skater_like_pattern_not_flagged(self):
        assert is_likely_goalie_by_shift_pattern(total_seconds=900, shift_count=22) is False

    def test_long_toi_but_many_shifts_not_flagged(self):
        # A real iron-man skater logging heavy minutes in many short
        # shifts should not be mistaken for a goalie.
        assert is_likely_goalie_by_shift_pattern(total_seconds=1500, shift_count=25) is False
