from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.ingest import ingest_team_shots
from wingdex_pipeline.io_paths import shots_file_path
from wingdex_pipeline.league_config import shot_zones_config
from wingdex_pipeline.metrics.shots import (
    STATUS_OK,
    STATUS_TOO_FEW_SHOTS,
    goalie_zone_insight,
    goalie_zone_summary,
    shot_type_split,
    skater_zone_summary,
    zone_for,
)
from wingdex_pipeline.models import ShotEvent
from wingdex_pipeline.sources.nhl import (
    NHLFixtureSource,
    normalize_shot_coords,
    parse_play_by_play_shots,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


def _shot(
    *,
    shooter_id: int = 1,
    goalie_id: int | None = 2,
    outcome: str = "save",
    zone: str = "slot",
    shot_type: str | None = "wrist",
    strength_state: str = "ev",
) -> ShotEvent:
    return ShotEvent(
        game_id=1,
        game_date="2026-01-01",
        period=1,
        time_in_period="10:00",
        shooter_id=shooter_id,
        shooter_team="DET",
        goalie_id=goalie_id,
        blocker_id=None,
        x=80.0,
        y=0.0,
        x_norm=80.0,
        y_norm=0.0,
        zone=zone,
        shot_type=shot_type,
        outcome=outcome,
        strength_state=strength_state,
    )


class TestZoneFor:
    ZONES = {
        "zones": [
            {"key": "slot", "label": "Slot", "x_min": 69, "x_max": 89, "y_min": -22, "y_max": 22},
            {
                "key": "catch_all",
                "label": "Everywhere else",
                "x_min": -200,
                "x_max": 200,
                "y_min": -200,
                "y_max": 200,
            },
        ]
    }

    def test_point_inside_first_zone_matches_it(self) -> None:
        assert zone_for(75, 0, self.ZONES) == "slot"

    def test_point_outside_first_zone_falls_through_to_catch_all(self) -> None:
        assert zone_for(0, 0, self.ZONES) == "catch_all"

    def test_boundary_is_inclusive(self) -> None:
        assert zone_for(69, 22, self.ZONES) == "slot"

    def test_real_nhl_zone_config_has_a_wide_catch_all(self) -> None:
        # Every normalized shot anywhere on the ice should land somewhere
        # -- a regression here would mean a real shot silently has no zone.
        zones = shot_zones_config("nhl")
        assert zone_for(-150, 0, zones) != None  # noqa: E711 (explicit, not just truthy)


class TestZoneMapTilesTheOffensiveZoneWithNoGaps:
    """Real-rink-graphic task, 2026-12-23: the earlier zone map left a
    real gap (nothing covered high_slot's x-depth outside its own
    narrow y-range), which is exactly how one real PWHL goal ended up
    in the old 'neutral_other' catch-all. The retiled map is a full
    partition of the offensive zone (x 25-100ft, y -42.5 to 42.5ft) --
    this walks a fine grid across it and asserts every point lands in
    a real named zone, never either catch-all. Both leagues now share
    the identical real-feet zone list (PWHL's shots are converted to
    feet before a zone lookup, same as NHL's always were).
    """

    CATCH_ALL_KEYS = {"other_offensive_zone", "long_range_other"}

    @pytest.mark.parametrize("league", ["nhl", "pwhl"])
    def test_every_point_in_the_offensive_zone_matches_a_named_zone(self, league: str) -> None:
        zones = shot_zones_config(league)
        misses = []
        x = 25.0
        while x <= 100.0:
            y = -42.5
            while y <= 42.5:
                key = zone_for(x, y, zones)
                if key in self.CATCH_ALL_KEYS:
                    misses.append((x, y, key))
                y += 0.5
            x += 0.5
        assert misses == []

    @pytest.mark.parametrize("league", ["nhl", "pwhl"])
    def test_a_point_outside_the_offensive_zone_is_long_range(self, league: str) -> None:
        zones = shot_zones_config(league)
        assert zone_for(0, 0, zones) == "long_range_other"

    def test_nhl_and_pwhl_zone_lists_are_identical_real_feet(self) -> None:
        # Both leagues play on the same real rink -- now that PWHL's
        # shots are converted to feet first, there's no reason for the
        # two zone maps to differ at all.
        nhl_zones = shot_zones_config("nhl")["zones"]
        pwhl_zones = shot_zones_config("pwhl")["zones"]
        assert nhl_zones == pwhl_zones


class TestSkaterZoneSummary:
    def test_shooting_pct_is_goals_over_shots_on_goal_not_all_attempts(self) -> None:
        shots = [
            _shot(outcome="goal", zone="slot"),
            _shot(outcome="save", zone="slot"),
            _shot(outcome="miss", zone="slot"),  # not a shot-on-goal attempt
            _shot(outcome="block", zone="slot"),  # not a shot-on-goal attempt
        ]
        rows = skater_zone_summary(shots)
        row = next(r for r in rows if r.zone == "slot")
        assert row.shots == 4
        assert row.goals == 1
        # 1 goal / 2 shots-on-goal (goal + save), not 1/4.
        assert row.shooting_pct == 0.5

    def test_zone_with_no_shots_on_goal_has_none_shooting_pct(self) -> None:
        shots = [_shot(outcome="miss", zone="point"), _shot(outcome="block", zone="point")]
        rows = skater_zone_summary(shots)
        row = next(r for r in rows if r.zone == "point")
        assert row.shooting_pct is None

    def test_zone_with_zero_shots_is_omitted_not_shown_as_zero(self) -> None:
        shots = [_shot(zone="slot")]
        rows = skater_zone_summary(shots)
        assert {r.zone for r in rows} == {"slot"}


class TestShotTypeSplit:
    def test_counts_and_shares(self) -> None:
        shots = [_shot(shot_type="wrist"), _shot(shot_type="wrist"), _shot(shot_type="slap")]
        rows = shot_type_split(shots)
        by_type = {r["shot_type"]: r for r in rows}
        assert by_type["wrist"]["attempts"] == 2
        assert by_type["wrist"]["share"] == round(2 / 3, 4)
        assert by_type["slap"]["attempts"] == 1

    def test_missing_shot_type_grouped_as_unknown(self) -> None:
        shots = [_shot(shot_type=None)]
        rows = shot_type_split(shots)
        assert rows[0]["shot_type"] == "unknown"


class TestGoalieZoneSummary:
    def test_save_pct_computed_per_zone(self) -> None:
        shots = [
            _shot(outcome="save", zone="slot"),
            _shot(outcome="save", zone="slot"),
            _shot(outcome="goal", zone="slot"),
        ]
        rows = goalie_zone_summary(shots)
        row = next(r for r in rows if r.zone == "slot")
        assert row.shots_faced == 3
        assert row.goals_against == 1
        assert row.save_pct == round(1 - 1 / 3, 4)


class TestGoalieZoneInsight:
    CONFIG = {"min_shots_per_zone": 5, "min_goals_for_insight": 3, "noise_threshold_se_multiplier": 2.0}

    def _shots(self, goalie_id: int, zone: str, *, goals: int, saves: int) -> list[ShotEvent]:
        return [_shot(goalie_id=goalie_id, zone=zone, outcome="goal") for _ in range(goals)] + [
            _shot(goalie_id=goalie_id, zone=zone, outcome="save") for _ in range(saves)
        ]

    def test_too_few_total_goals_against_is_too_few_shots(self) -> None:
        # Only 2 goals against all season -- below min_goals_for_insight (3).
        shots = self._shots(1, "slot", goals=2, saves=20)
        result = goalie_zone_insight(
            this_goalie_id=1, all_team_shots=shots, goalie_insight_config=self.CONFIG
        )
        assert result.status == STATUS_TOO_FEW_SHOTS
        assert result.zone is None

    def test_no_other_goalie_baseline_is_too_few_shots(self) -> None:
        # Enough shots/goals for this goalie, but no other goalie's shots
        # in all_team_shots at all -- no baseline to compare against.
        shots = self._shots(1, "slot", goals=4, saves=10)
        result = goalie_zone_insight(
            this_goalie_id=1, all_team_shots=shots, goalie_insight_config=self.CONFIG
        )
        assert result.status == STATUS_TOO_FEW_SHOTS

    def test_clearly_worse_zone_is_reported(self) -> None:
        # This goalie: 6 GA / 10 shots in the slot (60%). Other goalie: 1
        # GA / 20 shots in the slot (5%) -- a real, large gap.
        this_goalie = self._shots(1, "slot", goals=6, saves=4)
        other_goalie = self._shots(2, "slot", goals=1, saves=19)
        result = goalie_zone_insight(
            this_goalie_id=1, all_team_shots=this_goalie + other_goalie, goalie_insight_config=self.CONFIG
        )
        assert result.status == STATUS_OK
        assert result.zone == "slot"
        assert result.goals_against == 6
        assert result.shots_faced == 10

    def test_small_gap_within_noise_is_too_few_shots(self) -> None:
        # This goalie: 4 GA / 20 (20%). Other goalie: 3 GA / 20 (15%) --
        # a small, noisy gap that shouldn't clear 2 SE.
        this_goalie = self._shots(1, "slot", goals=4, saves=16)
        other_goalie = self._shots(2, "slot", goals=3, saves=17)
        result = goalie_zone_insight(
            this_goalie_id=1, all_team_shots=this_goalie + other_goalie, goalie_insight_config=self.CONFIG
        )
        assert result.status == STATUS_TOO_FEW_SHOTS


class TestNormalizeShotCoords:
    def test_attacking_right_keeps_raw_coords(self) -> None:
        assert normalize_shot_coords(10, -5, attacking_side="right") == (10, -5)

    def test_attacking_left_flips_both_axes(self) -> None:
        assert normalize_shot_coords(10, -5, attacking_side="left") == (-10, 5)


class TestParsePlayByPlayShots:
    def _shots(self) -> list[ShotEvent]:
        src = NHLFixtureSource(FIXTURE_DIR)
        fetched = src.get_play_by_play(2026020521)
        zones = shot_zones_config("nhl")
        return parse_play_by_play_shots(fetched, team="DET", zones_config=zones)

    def test_shootout_attempts_are_excluded(self) -> None:
        # The real fixture contains exactly one shootout shot-on-goal
        # event (periodType "SO") -- confirm it never shows up as a
        # ShotEvent with period 5.
        shots = self._shots()
        assert all(s.period < 4 or s.period == 4 for s in shots)  # REG (1-3) or OT (4) only
        raw = json.loads((FIXTURE_DIR / "pbp_2026020521.json").read_text())
        so_event_count = sum(
            1
            for p in raw["plays"]
            if p.get("periodDescriptor", {}).get("periodType") == "SO"
            and p.get("typeDescKey") in {"shot-on-goal", "missed-shot", "blocked-shot", "goal"}
        )
        assert so_event_count == 1  # the fixture really does have one, proving exclusion is active
        shot_type_desc_keys = {"shot-on-goal", "missed-shot", "blocked-shot", "goal"}
        all_shot_type_plays = [p for p in raw["plays"] if p.get("typeDescKey") in shot_type_desc_keys]
        assert len(shots) < len(all_shot_type_plays)

    def test_every_shot_attacks_positive_x_after_normalization(self) -> None:
        # The whole point of normalization: no matter which raw side a
        # shot came from, every shooter's x_norm should put them in their
        # own attacking zone (never deep negative, which would mean a
        # shot from their own end -- implausible for the bulk of shot
        # attempts in a real game).
        shots = self._shots()
        # Allow some defensive-zone attempts (e.g. odd bounces logged with
        # a shot type) but the large majority should be positive.
        positive_share = sum(1 for s in shots if s.x_norm > 0) / len(shots)
        assert positive_share > 0.8

    def test_outcomes_and_strength_states_are_well_formed(self) -> None:
        shots = self._shots()
        assert len(shots) > 0
        assert {s.outcome for s in shots} <= {"goal", "save", "miss", "block"}
        assert {s.strength_state for s in shots} <= {"ev", "pp", "pk", "other"}
        assert any(s.outcome == "goal" for s in shots)
        assert any(s.strength_state == "pp" for s in shots)

    def test_teammate_blocked_shot_is_attributed_to_the_real_shooter(self) -> None:
        # Real, confirmed edge case (docs/DATA-SOURCES.md 1.10): a block
        # can be a teammate's own deflection, not necessarily an opponent.
        # The shooter attribution must still be the actual shooter, not
        # whoever's listed as the blocker.
        shots = self._shots()
        teammate_blocked = next(
            s for s in shots if s.outcome == "block" and s.shooter_id == 8481607
        )
        assert teammate_blocked.shooter_team == "DET"
        assert teammate_blocked.blocker_id == 8477429

    def test_every_shot_has_a_zone_from_config(self) -> None:
        shots = self._shots()
        zones = shot_zones_config("nhl")
        valid_zone_keys = {z["key"] for z in zones["zones"]}
        assert {s.zone for s in shots} <= valid_zone_keys

    def test_wrong_team_raises(self) -> None:
        src = NHLFixtureSource(FIXTURE_DIR)
        fetched = src.get_play_by_play(2026020521)
        zones = shot_zones_config("nhl")
        with pytest.raises(ValueError, match="did not play"):
            parse_play_by_play_shots(fetched, team="BOS", zones_config=zones)


class TestIngestTeamShots:
    def test_writes_a_valid_shots_document_for_the_one_fixture_game(self, tmp_data_dir) -> None:
        src = NHLFixtureSource(FIXTURE_DIR)
        result = ingest_team_shots(src, team="DET")
        assert result.written_game_ids == [2026020521]
        assert result.skipped_game_ids == []

        path = shots_file_path("nhl", "DET", 2026020521)
        assert path.exists()
        doc = json.loads(path.read_text())
        assert doc["league"] == "nhl"
        assert doc["team"] == "DET"
        assert len(doc["shots"]) > 0

    def test_running_twice_skips_the_already_written_game(self, tmp_data_dir) -> None:
        src = NHLFixtureSource(FIXTURE_DIR)
        ingest_team_shots(src, team="DET")
        result = ingest_team_shots(src, team="DET")
        assert result.written_game_ids == []
        assert result.skipped_game_ids == [2026020521]
