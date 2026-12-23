"""Unit tests for PWHL shot-event ingestion (Phase 1+2, PWHL shot-event
task, 2026-12-23) -- see docs/DATA-SOURCES.md 2.13.

Synthetic payloads below are hand-built to match the REAL observed
`pxpverbose` shape exactly (field names/types/quality codes), as
captured in `tests/fixtures/pwhl/pxpverbose_373.json` and
`.cache/pwhl-game373-pxp.json` during Phase 1 probing -- never
invented fields. The real, trimmed fixture file is used for the
end-to-end ingestion test; small inline synthetic events (clearly
labeled) are used for edge cases the trimmed fixture doesn't happen to
contain (a goal, a malformed row, a missing coordinate).
"""

from __future__ import annotations

from pathlib import Path

from wingdex_pipeline.ingest import (
    SCORER_ON_ICE_RELIABILITY_THRESHOLD,
    PWHLShotsIngestResult,
    _print_pwhl_shot_validation,
    _scorer_on_ice,
    ingest_pwhl_team_shots,
)
from wingdex_pipeline.metrics.shots import (
    goalie_shot_summary_by_strength,
    skater_shot_summary_by_strength,
)
from wingdex_pipeline.models import ShiftInterval, ShotEvent
from wingdex_pipeline.sources.pwhl import (
    FetchedPlayByPlay,
    PWHLFixtureSource,
    build_play_by_play_url,
    extract_goal_scorer_checks,
    parse_play_by_play_shots,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pwhl"


def _real_fetched_373() -> FetchedPlayByPlay:
    return PWHLFixtureSource(FIXTURE_DIR).get_play_by_play(373)


def _shift(player_id: int, period: int, start: int, end: int) -> ShiftInterval:
    return ShiftInterval(
        game_id=373,
        period=period,
        team="DET",
        is_tracked_team=True,
        player_id=player_id,
        jersey_number=None,
        start_seconds=start,
        end_seconds=end,
        duration_seconds=end - start,
    )


class TestParsePlayByPlayShots:
    def test_real_fixture_produces_shot_and_blocked_shot_events_only(self) -> None:
        # pxpverbose_373.json has 10 real shot/blocked_shot events for
        # its 6 trimmed players, and zero goal events (none of them
        # scored) -- see fixtures/pwhl/README.md.
        shots = parse_play_by_play_shots(
            _real_fetched_373(),
            game_id=373,
            game_date="2026-12-12",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="NY",
            state_lookup=None,
        )
        assert len(shots) == 10
        assert {s.outcome for s in shots} <= {"save", "goal", "block"}

    def test_orientation_is_always_null_regardless_of_state_lookup(self) -> None:
        shots = parse_play_by_play_shots(
            _real_fetched_373(),
            game_id=373,
            game_date="2026-12-12",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="NY",
            state_lookup=None,
        )
        assert shots
        for s in shots:
            assert s.x_norm is None
            assert s.y_norm is None
            assert s.zone is None
            # Raw coordinates ARE kept, unnormalized.
            assert s.x is not None
            assert s.y is not None

    def test_goal_quality_shot_event_becomes_a_goal_not_double_counted(self) -> None:
        # Real shape (docs/DATA-SOURCES.md 2.13): every goal ALSO shows
        # up as a `shot` event with quality "5"/"6" -- plus a SEPARATE,
        # informational `goal` event. Only the `shot` event should ever
        # become a ShotEvent.
        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 390,
                        "time_formatted": "6:30",
                        "team_id": "10",
                        "player_id": "63",
                        "goalie_id": "85",
                        "x_location": 45,
                        "y_location": 212,
                        "quality": "5",
                        "shot_quality_description": "Quality goal",
                        "shot_type_description": "Wrist",
                    },
                    {
                        # Informational duplicate -- must NOT become a
                        # second ShotEvent.
                        "event": "goal",
                        "period_id": "1",
                        "s": 390,
                        "team_id": "10",
                        "goal_player_id": "63",
                    },
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="OPP",
            state_lookup=None,
        )
        assert len(shots) == 1
        assert shots[0].outcome == "goal"
        assert shots[0].shooter_id == 63

    def test_non_quality_goal_code_also_counts_as_goal(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "shot",
                        "period_id": "2",
                        "s": 100,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "x_location": 10,
                        "y_location": 10,
                        "quality": "6",
                        "shot_quality_description": "Non quality goal",
                    }
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="OPP",
            state_lookup=None,
        )
        assert shots[0].outcome == "goal"

    def test_on_net_quality_codes_are_saves(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 5,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "x_location": 10,
                        "y_location": 10,
                        "quality": "1",
                    },
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 6,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "x_location": 10,
                        "y_location": 10,
                        "quality": "2",
                    },
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="OPP",
            state_lookup=None,
        )
        assert [s.outcome for s in shots] == ["save", "save"]

    def test_blocked_shot_captures_blocker_id_and_outcome(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "blocked_shot",
                        "period_id": "3",
                        "s": 200,
                        "team_id": "4",
                        "player_id": "333",
                        "blocker_player_id": "196",
                        "x_location": 50,
                        "y_location": 60,
                        "quality": "7",
                        "shot_quality_description": "Non quality blocked",
                    }
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="NY",
            state_lookup=None,
        )
        assert len(shots) == 1
        s = shots[0]
        assert s.outcome == "block"
        assert s.blocker_id == 196
        assert s.shooter_team == "NY"  # team_id 4 != tracked_team_id 10

    def test_malformed_event_is_skipped_not_fatal(self, capsys) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {"event": "shot", "period_id": "not-a-number", "s": 1, "team_id": "10"},
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 1,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "x_location": 1,
                        "y_location": 1,
                        "quality": "1",
                    },
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="OPP",
            state_lookup=None,
        )
        assert len(shots) == 1
        assert "WARNING" in capsys.readouterr().out

    def test_missing_coordinates_skipped_defensively(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 1,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "quality": "1",
                        # no x_location/y_location at all
                    }
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="OPP",
            state_lookup=None,
        )
        assert shots == []

    def test_strength_state_flips_relative_to_shooter(self) -> None:
        # tracked team (DET, id 10) on the PP at s=50 in period 1 --
        # a DET shooter should see "pp", the opponent shooter "pk".
        def state_lookup(period: int, elapsed_seconds: int) -> str | None:
            return "pp"

        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 50,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "x_location": 1,
                        "y_location": 1,
                        "quality": "1",
                    },
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 51,
                        "team_id": "4",
                        "player_id": "2",
                        "goalie_id": "408",
                        "x_location": 1,
                        "y_location": 1,
                        "quality": "1",
                    },
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="NY",
            state_lookup=state_lookup,
        )
        det_shot = next(s for s in shots if s.shooter_team == "DET")
        ny_shot = next(s for s in shots if s.shooter_team == "NY")
        assert det_shot.strength_state == "pp"
        assert ny_shot.strength_state == "pk"

    def test_no_state_lookup_means_other_not_a_guess(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {
                        "event": "shot",
                        "period_id": "1",
                        "s": 1,
                        "team_id": "10",
                        "player_id": "1",
                        "goalie_id": "85",
                        "x_location": 1,
                        "y_location": 1,
                        "quality": "1",
                    }
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        shots = parse_play_by_play_shots(
            fetched,
            game_id=1,
            game_date="2026-01-01",
            tracked_team_id="10",
            tracked_team_code="DET",
            opponent_team_code="OPP",
            state_lookup=None,
        )
        assert shots[0].strength_state == "other"


class TestExtractGoalScorerChecks:
    def test_real_fixture_has_no_goals(self) -> None:
        # Confirmed real (see fixtures README): none of the 6 trimmed
        # players scored in game 373.
        assert extract_goal_scorer_checks(_real_fetched_373()) == []

    def test_extracts_goal_events_only(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {"event": "shot", "period_id": "1", "s": 390, "team_id": "10"},
                    {
                        "event": "goal",
                        "period_id": "1",
                        "s": 390,
                        "team_id": "10",
                        "goal_player_id": "63",
                    },
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        checks = extract_goal_scorer_checks(fetched)
        assert len(checks) == 1
        assert checks[0].period == 1
        assert checks[0].elapsed_seconds == 390
        assert checks[0].scorer_id == 63

    def test_malformed_goal_event_is_skipped(self) -> None:
        payload = {
            "GC": {
                "Pxpverbose": [
                    {"event": "goal", "period_id": "1", "s": 1},  # no goal_player_id
                ]
            }
        }
        fetched = FetchedPlayByPlay(data=payload, raw_bytes=b"", source_endpoint="test")
        assert extract_goal_scorer_checks(fetched) == []


class TestScorerOnIce:
    def test_inside_shift_matches(self) -> None:
        shifts = [_shift(63, period=1, start=300, end=420)]
        assert _scorer_on_ice(shifts, player_id=63, period=1, elapsed_seconds=390) is True

    def test_inclusive_end_bound_matches_real_clock_rounding_case(self) -> None:
        # Real case from game 373 (docs/DATA-SOURCES.md 2.13): a goal
        # landed at the EXACT second a shift was recorded as ending.
        shifts = [_shift(63, period=1, start=300, end=390)]
        assert _scorer_on_ice(shifts, player_id=63, period=1, elapsed_seconds=390) is True

    def test_outside_every_shift_does_not_match(self) -> None:
        shifts = [_shift(63, period=1, start=300, end=350)]
        assert _scorer_on_ice(shifts, player_id=63, period=1, elapsed_seconds=390) is False

    def test_different_period_does_not_match(self) -> None:
        shifts = [_shift(63, period=2, start=300, end=420)]
        assert _scorer_on_ice(shifts, player_id=63, period=1, elapsed_seconds=390) is False

    def test_different_player_does_not_match(self) -> None:
        shifts = [_shift(1, period=1, start=300, end=420)]
        assert _scorer_on_ice(shifts, player_id=63, period=1, elapsed_seconds=390) is False


class TestIngestPwhlTeamShots:
    def test_real_fixture_game_reconciles_cleanly(self, tmp_path, monkeypatch) -> None:
        # Writes a real shots.json for fixture game 373 and confirms
        # the honest-default provenance fields for a game with no
        # shift data on disk (never guessed): zero checked/matched,
        # and `line_attribution_reliable` stays True (nothing to call
        # unreliable when there's nothing to check).
        from wingdex_pipeline import io_paths

        monkeypatch.setattr(io_paths, "DATA_DIR", tmp_path)
        game_doc = {
            "game_id": 373,
            "game_date": "2026-12-12",
            "team": "DET",
            "opponent": "NY",
            "skaters": [
                {"player_id": 196, "goals": 0, "blocked_shots": 1},
                {"player_id": 254, "goals": 0, "blocked_shots": 1},
                {"player_id": 219, "goals": 0, "blocked_shots": 0},
            ],
            "goalies": [{"player_id": 408, "goals_against": 0, "shots_against": 0}],
        }
        game_path = io_paths.game_file_path("pwhl", "DET", 373)
        game_path.parent.mkdir(parents=True, exist_ok=True)
        import json

        with game_path.open("w", encoding="utf-8") as f:
            json.dump(game_doc, f)

        result = ingest_pwhl_team_shots(
            PWHLFixtureSource(FIXTURE_DIR),
            league="pwhl",
            team_code="DET",
            team_id="10",
            finished_game_ids=[373],
        )
        assert isinstance(result, PWHLShotsIngestResult)
        assert result.written_game_ids == [373]
        assert result.unreliable_line_attribution_game_ids == []

        shots_path = io_paths.shots_file_path("pwhl", "DET", 373)
        with shots_path.open("r", encoding="utf-8") as f:
            written = json.load(f)
        assert written["scorer_on_ice_goals_checked"] == 0
        assert written["scorer_on_ice_goals_matched"] == 0
        assert written["line_attribution_reliable"] is True
        assert len(written["shots"]) == 10

    def test_already_written_game_is_skipped(self, tmp_path, monkeypatch) -> None:
        from wingdex_pipeline import io_paths

        monkeypatch.setattr(io_paths, "DATA_DIR", tmp_path)
        shots_path = io_paths.shots_file_path("pwhl", "DET", 373)
        shots_path.parent.mkdir(parents=True, exist_ok=True)
        shots_path.write_text("{}")

        result = ingest_pwhl_team_shots(
            PWHLFixtureSource(FIXTURE_DIR),
            league="pwhl",
            team_code="DET",
            team_id="10",
            finished_game_ids=[373],
        )
        assert result.written_game_ids == []
        assert result.skipped_game_ids == [373]


class TestPrintPwhlShotValidation:
    def test_prints_warning_on_goal_mismatch(self, capsys) -> None:
        game_doc = {
            "team": "DET",
            "skaters": [{"player_id": 1, "goals": 5, "blocked_shots": 0}],
            "goalies": [{"player_id": 408, "goals_against": 0, "shots_against": 0}],
        }
        shots: list[ShotEvent] = []  # zero goals found, box score says 5
        _print_pwhl_shot_validation(game_id=999, game_doc=game_doc, shots=shots, hit_rate=(0, 0))
        out = capsys.readouterr().out
        assert "WARNING" in out
        assert "goal count mismatch" in out

    def test_no_warning_when_everything_reconciles(self, capsys) -> None:
        game_doc = {
            "team": "DET",
            "skaters": [{"player_id": 1, "goals": 0, "blocked_shots": 0}],
            "goalies": [{"player_id": 408, "goals_against": 0, "shots_against": 0}],
        }
        _print_pwhl_shot_validation(game_id=1, game_doc=game_doc, shots=[], hit_rate=(0, 0))
        out = capsys.readouterr().out
        assert "WARNING" not in out


class TestReliabilityThresholdConstant:
    def test_is_one_half(self) -> None:
        # Pinned so a future change is deliberate, not accidental --
        # see ingest.py's module-level comment for the real-data
        # reasoning (2/3 games hit 100%, the third 67%).
        assert SCORER_ON_ICE_RELIABILITY_THRESHOLD == 0.5


class TestBuildPlayByPlayUrl:
    def test_shape(self) -> None:
        url = build_play_by_play_url(373)
        assert "feed=gc" in url
        assert "tab=pxpverbose" in url
        assert "game_id=373" in url


class TestSkaterShotSummaryByStrength:
    def _shot(self, *, strength_state: str, outcome: str, shooter_id: int = 1) -> ShotEvent:
        return ShotEvent(
            game_id=1,
            game_date="2026-01-01",
            period=1,
            time_in_period="1:00",
            shooter_id=shooter_id,
            shooter_team="DET",
            goalie_id=85,
            blocker_id=None,
            x=1.0,
            y=1.0,
            x_norm=None,
            y_norm=None,
            zone=None,
            shot_type="Wrist",
            outcome=outcome,
            strength_state=strength_state,
            shot_quality=None,
        )

    def test_counts_attempts_on_goal_and_goals_separately(self) -> None:
        shots = [
            self._shot(strength_state="ev", outcome="goal"),
            self._shot(strength_state="ev", outcome="save"),
            self._shot(strength_state="ev", outcome="block"),
        ]
        rows = skater_shot_summary_by_strength(shots)
        assert len(rows) == 1
        ev = rows[0]
        assert ev.strength_state == "ev"
        assert ev.attempts == 3
        assert ev.on_goal == 2  # goal + save, not block
        assert ev.goals == 1
        assert ev.shooting_pct == 0.5

    def test_omits_strength_states_with_no_attempts(self) -> None:
        shots = [self._shot(strength_state="ev", outcome="save")]
        rows = skater_shot_summary_by_strength(shots)
        assert [r.strength_state for r in rows] == ["ev"]

    def test_shooting_pct_is_none_when_no_shots_on_goal(self) -> None:
        shots = [self._shot(strength_state="pk", outcome="block")]
        rows = skater_shot_summary_by_strength(shots)
        assert rows[0].shooting_pct is None

    def test_rows_sorted_ev_pp_pk_other(self) -> None:
        shots = [
            self._shot(strength_state="other", outcome="save"),
            self._shot(strength_state="pk", outcome="save"),
            self._shot(strength_state="pp", outcome="save"),
            self._shot(strength_state="ev", outcome="save"),
        ]
        rows = skater_shot_summary_by_strength(shots)
        assert [r.strength_state for r in rows] == ["ev", "pp", "pk", "other"]


class TestGoalieShotSummaryByStrength:
    def _shot(self, *, strength_state: str, outcome: str) -> ShotEvent:
        return ShotEvent(
            game_id=1,
            game_date="2026-01-01",
            period=1,
            time_in_period="1:00",
            shooter_id=1,
            shooter_team="NY",
            goalie_id=408,
            blocker_id=None,
            x=1.0,
            y=1.0,
            x_norm=None,
            y_norm=None,
            zone=None,
            shot_type="Wrist",
            outcome=outcome,
            strength_state=strength_state,
            shot_quality=None,
        )

    def test_save_pct_computed_correctly(self) -> None:
        shots_faced = [
            self._shot(strength_state="ev", outcome="save"),
            self._shot(strength_state="ev", outcome="save"),
            self._shot(strength_state="ev", outcome="goal"),
        ]
        rows = goalie_shot_summary_by_strength(shots_faced)
        assert rows[0].shots_faced == 3
        assert rows[0].goals_against == 1
        assert rows[0].save_pct == round(2 / 3, 4)

    def test_save_pct_none_when_no_shots_faced_in_a_state(self) -> None:
        assert goalie_shot_summary_by_strength([]) == []
