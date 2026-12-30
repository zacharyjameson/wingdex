from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingdex_pipeline.io_paths import career_doc_path
from wingdex_pipeline.migrations import (
    MigrationOutcome,
    migrate_any_role_baseline_v5_to_v6,
    migrate_any_role_baseline_v11_to_v12,
    migrate_any_role_baseline_v12_to_v13,
    migrate_any_role_baseline_v13_to_v14,
    migrate_any_role_baseline_v14_to_v15,
    migrate_any_role_baseline_v15_to_v16,
    migrate_career_baseline_file,
    migrate_career_baselines_on_disk,
    migrate_goalie_baseline_v4_to_v5,
    migrate_skater_baseline_v4_to_v5,
)
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION


def _v4_skater_doc(**overrides) -> dict:
    """A schema_version=4 skater career baseline -- the real pre-bump
    shape: no points_per_game/shots_per_game/hits_per_game/
    blocked_shots_per_game entries in `baselines`."""
    doc = {
        "schema_version": 4,
        "league": "nhl",
        "player_id": 8482078,
        "role": "skater",
        "current_season_excluded": "20262027",
        "prior_seasons_included": [20212022, 20222023],
        "status": "ok",
        "prior_games": 400,
        "prior_toi_seconds": 436476,
        "prior_shots_against": None,
        "baselines": {
            "points_per_60": {"value": 2.722, "numerator_sum": 330.0, "denominator_sum": 436476.0},
            "shots_per_60": {"value": 6.978, "numerator_sum": 846.0, "denominator_sum": 436476.0},
            "hits_per_60": {"value": 2.136, "numerator_sum": 259.0, "denominator_sum": 436476.0},
            "blocked_shots_per_60": {
                "value": 1.105,
                "numerator_sum": 134.0,
                "denominator_sum": 436476.0,
            },
        },
        "sources": [
            {
                "report": "skater_summary",
                "source_endpoint": "https://api.nhle.com/stats/rest/en/skater/summary",
                "fetched_at": "2026-12-15T00:00:00+00:00",
                "raw_response_hash": "a" * 64,
            },
            {
                "report": "skater_realtime",
                "source_endpoint": "https://api.nhle.com/stats/rest/en/skater/realtime",
                "fetched_at": "2026-12-15T00:00:00+00:00",
                "raw_response_hash": "b" * 64,
            },
        ],
        "generated_at": "2026-12-15T00:00:00+00:00",
    }
    doc.update(overrides)
    return doc


def _v4_goalie_doc(**overrides) -> dict:
    doc = {
        "schema_version": 4,
        "league": "nhl",
        "player_id": 8480193,
        "role": "goalie",
        "current_season_excluded": "20262027",
        "prior_seasons_included": [20232024],
        "status": "ok",
        "prior_games": 50,
        "prior_toi_seconds": 100000,
        "prior_shots_against": 1400,
        "baselines": {
            "save_pct": {"value": 0.9, "numerator_sum": 1260.0, "denominator_sum": 1400.0},
            "gaa": {"value": 2.5, "numerator_sum": 140.0, "denominator_sum": 100000.0},
        },
        "sources": [
            {
                "report": "goalie_summary",
                "source_endpoint": "https://api.nhle.com/stats/rest/en/goalie/summary",
                "fetched_at": "2026-12-15T00:00:00+00:00",
                "raw_response_hash": "c" * 64,
            }
        ],
        "generated_at": "2026-12-15T00:00:00+00:00",
    }
    doc.update(overrides)
    return doc


def _v5_doc(**overrides) -> dict:
    """A schema_version=5 document (already has per-game baselines for
    skaters, or is a goalie doc) -- the shape that only needs the
    v5 -> v6 bookkeeping-only bridge."""
    doc = migrate_skater_baseline_v4_to_v5(_v4_skater_doc())
    doc.update(overrides)
    return doc


class TestMigrateSkaterBaselineV4ToV5:
    def test_lands_at_exactly_v5_not_current_schema_version(self) -> None:
        # Pinned to the literal next version, not CURRENT_SCHEMA_VERSION
        # -- see module docstring on why a straight jump would be wrong
        # once CURRENT_SCHEMA_VERSION moves past 6 for an unrelated
        # reason.
        migrated = migrate_skater_baseline_v4_to_v5(_v4_skater_doc())
        assert migrated["schema_version"] == 5

    def test_new_per_game_entries_reuse_the_per_60_numerator_with_prior_games_as_denominator(
        self,
    ) -> None:
        doc = _v4_skater_doc()
        migrated = migrate_skater_baseline_v4_to_v5(doc)

        # Exact real numbers this bridges to -- pinned against the real,
        # live-fetched baseline file for this same player (Lucas
        # Raymond, 8482078) computed fresh under schema_version 5, so
        # this migration is known to reproduce EXACTLY what a live
        # rebuild would have produced, not an approximation.
        assert migrated["baselines"]["points_per_game"] == {
            "value": 0.825,
            "numerator_sum": 330.0,
            "denominator_sum": 400.0,
        }
        assert migrated["baselines"]["shots_per_game"] == {
            "value": 2.115,
            "numerator_sum": 846.0,
            "denominator_sum": 400.0,
        }
        assert migrated["baselines"]["hits_per_game"] == {
            "value": 0.647,
            "numerator_sum": 259.0,
            "denominator_sum": 400.0,
        }
        assert migrated["baselines"]["blocked_shots_per_game"] == {
            "value": 0.335,
            "numerator_sum": 134.0,
            "denominator_sum": 400.0,
        }
        # Every old field is preserved untouched.
        assert migrated["baselines"]["points_per_60"] == doc["baselines"]["points_per_60"]
        assert migrated["prior_games"] == 400
        assert migrated["player_id"] == 8482078

    def test_does_not_mutate_the_input_document(self) -> None:
        doc = _v4_skater_doc()
        original = json.loads(json.dumps(doc))
        migrate_skater_baseline_v4_to_v5(doc)
        assert doc == original

    def test_no_prior_seasons_rookie_gets_none_value_not_a_crash(self) -> None:
        doc = _v4_skater_doc(
            status="no_prior_seasons",
            prior_seasons_included=[],
            prior_games=0,
            prior_toi_seconds=0,
            baselines={
                "points_per_60": {"value": None, "numerator_sum": 0.0, "denominator_sum": 0.0},
                "shots_per_60": {"value": None, "numerator_sum": 0.0, "denominator_sum": 0.0},
                "hits_per_60": {"value": None, "numerator_sum": 0.0, "denominator_sum": 0.0},
                "blocked_shots_per_60": {
                    "value": None,
                    "numerator_sum": 0.0,
                    "denominator_sum": 0.0,
                },
            },
        )
        migrated = migrate_skater_baseline_v4_to_v5(doc)
        for key in (
            "points_per_game",
            "shots_per_game",
            "hits_per_game",
            "blocked_shots_per_game",
        ):
            assert migrated["baselines"][key] == {
                "value": None,
                "numerator_sum": 0.0,
                "denominator_sum": 0.0,
            }

    def test_raises_on_a_goalie_document(self) -> None:
        with pytest.raises(ValueError, match="role='skater'"):
            migrate_skater_baseline_v4_to_v5(_v4_goalie_doc())

    def test_raises_if_a_needed_per_60_baseline_is_missing(self) -> None:
        doc = _v4_skater_doc()
        del doc["baselines"]["hits_per_60"]
        with pytest.raises(ValueError, match="hits_per_60"):
            migrate_skater_baseline_v4_to_v5(doc)


class TestMigrateGoalieBaselineV4ToV5:
    def test_lands_at_exactly_v5(self) -> None:
        migrated = migrate_goalie_baseline_v4_to_v5(_v4_goalie_doc())
        assert migrated["schema_version"] == 5

    def test_schema_version_bumped_everything_else_unchanged(self) -> None:
        doc = _v4_goalie_doc()
        migrated = migrate_goalie_baseline_v4_to_v5(doc)
        assert migrated["baselines"] == doc["baselines"]

    def test_raises_on_a_skater_document(self) -> None:
        with pytest.raises(ValueError, match="role='goalie'"):
            migrate_goalie_baseline_v4_to_v5(_v4_skater_doc())


class TestMigrateAnyRoleBaselineV5ToV6:
    def test_bumps_schema_version_only_for_a_skater_doc(self) -> None:
        doc = _v5_doc()
        migrated = migrate_any_role_baseline_v5_to_v6(doc)
        assert migrated["schema_version"] == 6
        assert migrated["baselines"] == doc["baselines"]

    def test_bumps_schema_version_only_for_a_goalie_doc(self) -> None:
        doc = migrate_goalie_baseline_v4_to_v5(_v4_goalie_doc())
        migrated = migrate_any_role_baseline_v5_to_v6(doc)
        assert migrated["schema_version"] == 6
        assert migrated["baselines"] == doc["baselines"]

    def test_does_not_mutate_the_input(self) -> None:
        doc = _v5_doc()
        original = json.loads(json.dumps(doc))
        migrate_any_role_baseline_v5_to_v6(doc)
        assert doc == original


class TestMigrateAnyRoleBaselineV11ToV12:
    def test_bumps_schema_version_only_for_a_skater_doc(self) -> None:
        doc = _v4_skater_doc(schema_version=11)
        migrated = migrate_any_role_baseline_v11_to_v12(doc)
        assert migrated["schema_version"] == 12
        assert migrated["baselines"] == doc["baselines"]

    def test_bumps_schema_version_only_for_a_goalie_doc(self) -> None:
        doc = _v4_goalie_doc(schema_version=11)
        migrated = migrate_any_role_baseline_v11_to_v12(doc)
        assert migrated["schema_version"] == 12
        assert migrated["baselines"] == doc["baselines"]

    def test_does_not_mutate_the_input(self) -> None:
        doc = _v4_skater_doc(schema_version=11)
        original = json.loads(json.dumps(doc))
        migrate_any_role_baseline_v11_to_v12(doc)
        assert doc == original


class TestMigrateAnyRoleBaselineV12ToV13:
    def test_bumps_schema_version_only_for_a_skater_doc(self) -> None:
        doc = _v4_skater_doc(schema_version=12)
        migrated = migrate_any_role_baseline_v12_to_v13(doc)
        assert migrated["schema_version"] == 13
        assert migrated["baselines"] == doc["baselines"]

    def test_bumps_schema_version_only_for_a_goalie_doc(self) -> None:
        doc = _v4_goalie_doc(schema_version=12)
        migrated = migrate_any_role_baseline_v12_to_v13(doc)
        assert migrated["schema_version"] == 13
        assert migrated["baselines"] == doc["baselines"]

    def test_does_not_mutate_the_input(self) -> None:
        doc = _v4_skater_doc(schema_version=12)
        original = json.loads(json.dumps(doc))
        migrate_any_role_baseline_v12_to_v13(doc)
        assert doc == original


class TestMigrateAnyRoleBaselineV13ToV14:
    def test_bumps_schema_version_only_for_a_skater_doc(self) -> None:
        doc = _v4_skater_doc(schema_version=13)
        migrated = migrate_any_role_baseline_v13_to_v14(doc)
        assert migrated["schema_version"] == 14
        assert migrated["baselines"] == doc["baselines"]

    def test_bumps_schema_version_only_for_a_goalie_doc(self) -> None:
        doc = _v4_goalie_doc(schema_version=13)
        migrated = migrate_any_role_baseline_v13_to_v14(doc)
        assert migrated["schema_version"] == 14
        assert migrated["baselines"] == doc["baselines"]

    def test_does_not_mutate_the_input(self) -> None:
        doc = _v4_skater_doc(schema_version=13)
        original = json.loads(json.dumps(doc))
        migrate_any_role_baseline_v13_to_v14(doc)
        assert doc == original


class TestMigrateAnyRoleBaselineV14ToV15:
    def test_bumps_schema_version_only_for_a_skater_doc(self) -> None:
        doc = _v4_skater_doc(schema_version=14)
        migrated = migrate_any_role_baseline_v14_to_v15(doc)
        assert migrated["schema_version"] == 15
        assert migrated["baselines"] == doc["baselines"]

    def test_bumps_schema_version_only_for_a_goalie_doc(self) -> None:
        doc = _v4_goalie_doc(schema_version=14)
        migrated = migrate_any_role_baseline_v14_to_v15(doc)
        assert migrated["schema_version"] == 15
        assert migrated["baselines"] == doc["baselines"]

    def test_does_not_mutate_the_input(self) -> None:
        doc = _v4_skater_doc(schema_version=14)
        original = json.loads(json.dumps(doc))
        migrate_any_role_baseline_v14_to_v15(doc)
        assert doc == original


class TestMigrateAnyRoleBaselineV15ToV16:
    def test_bumps_schema_version_only_for_a_skater_doc(self) -> None:
        doc = _v4_skater_doc(schema_version=15)
        migrated = migrate_any_role_baseline_v15_to_v16(doc)
        assert migrated["schema_version"] == 16
        assert migrated["baselines"] == doc["baselines"]

    def test_bumps_schema_version_only_for_a_goalie_doc(self) -> None:
        doc = _v4_goalie_doc(schema_version=15)
        migrated = migrate_any_role_baseline_v15_to_v16(doc)
        assert migrated["schema_version"] == 16
        assert migrated["baselines"] == doc["baselines"]

    def test_does_not_mutate_the_input(self) -> None:
        doc = _v4_skater_doc(schema_version=15)
        original = json.loads(json.dumps(doc))
        migrate_any_role_baseline_v15_to_v16(doc)
        assert doc == original


class TestMigrateCareerBaselineFile:
    def test_already_current_is_a_no_op(self) -> None:
        doc = _v4_skater_doc(schema_version=CURRENT_SCHEMA_VERSION)
        result, action = migrate_career_baseline_file(doc)
        assert result is None
        assert action == "already_current"

    def test_unknown_old_version_needs_refetch(self) -> None:
        doc = _v4_skater_doc(schema_version=1)
        result, action = migrate_career_baseline_file(doc)
        assert result is None
        assert action == "needs_refetch"

    def test_chains_all_the_way_from_v4_to_v6_then_needs_refetch(self) -> None:
        # Exercises BOTH known bridges (4->5, 5->6) in one call, landing
        # at exactly v6 -- but CURRENT_SCHEMA_VERSION is 7 now (see
        # schema_version.py's 2026-12-18 bump) and there is deliberately
        # no 6->7 bridge (see migrations.py's module docstring), so the
        # chain runs out and this reports needs_refetch, not migrated.
        # The real case for every career file written before
        # 2026-12-18.
        result, action = migrate_career_baseline_file(_v4_skater_doc())
        assert action == "needs_refetch"
        assert result is None

    def test_chains_all_the_way_from_v4_for_a_goalie_then_needs_refetch(self) -> None:
        result, action = migrate_career_baseline_file(_v4_goalie_doc())
        assert action == "needs_refetch"
        assert result is None

    def test_single_step_from_v5_then_needs_refetch(self) -> None:
        result, action = migrate_career_baseline_file(_v5_doc())
        assert action == "needs_refetch"
        assert result is None

    def test_a_v6_doc_is_already_one_bridge_short_of_current_so_needs_refetch(self) -> None:
        # A real, already-at-v6 file (the normal case right before the
        # 2026-12-18 bump) has no further bridge to CURRENT_SCHEMA_VERSION
        # (7) at all -- confirm this is reported honestly as
        # needs_refetch, not silently treated as already_current.
        v6_doc = migrate_any_role_baseline_v5_to_v6(_v5_doc())
        result, action = migrate_career_baseline_file(v6_doc)
        assert action == "needs_refetch"
        assert result is None

    def test_a_v11_doc_now_bridges_straight_to_current(self) -> None:
        # CURRENT_SCHEMA_VERSION is 24 (Adolfsson reconciliation-crash
        # fix); the 11 -> 12, 12 -> 13, 13 -> 14, 14 -> 15, 15 -> 16,
        # 16 -> 17, 17 -> 18, 18 -> 19, 19 -> 20, 20 -> 21, 21 -> 22,
        # 22 -> 23, and 23 -> 24 bridges are all pure bookkeeping (see
        # migrations.py's migrate_any_role_baseline_v11_to_v12/
        # _v12_to_v13/_v13_to_v14/_v14_to_v15/_v15_to_v16/_v16_to_v17/
        # _v17_to_v18/_v18_to_v19/_v19_to_v20/_v20_to_v21/_v21_to_v22/
        # _v22_to_v23/_v23_to_v24), so a real v11 career file -- the
        # normal case for every file written before any of the thirteen
        # bumps -- lands at exactly CURRENT_SCHEMA_VERSION via thirteen
        # chained bridges, not needs_refetch.
        doc = _v4_skater_doc(schema_version=11)
        result, action = migrate_career_baseline_file(doc)
        assert action == "migrated"
        assert result is not None
        assert result["schema_version"] == CURRENT_SCHEMA_VERSION == 24

    def test_migrating_up_to_v6_still_validates_against_the_v6_shape(self) -> None:
        # The bridges THEMSELVES (4->5->6) are still correct and still
        # independently tested -- this just confirms the v6 output (not
        # run through the now-nonexistent 6->7 bridge) is well-formed,
        # by checking it against the one thing that didn't change
        # between v6 and v7: every field's type/shape (only
        # prior_seasons_included's MEANING changed, not its JSON type --
        # see career_baseline.schema.json's description).
        bridged = migrate_any_role_baseline_v5_to_v6(migrate_skater_baseline_v4_to_v5(_v4_skater_doc()))
        assert bridged["schema_version"] == 6
        validate_document(bridged, "career_baseline.schema.json")


class TestMigrateCareerBaselinesOnDisk:
    def test_v4_files_now_have_no_complete_bridge_and_need_refetch(self, tmp_data_dir: Path) -> None:
        # Since schema_version 7 (2026-12-18, see migrations.py's module
        # docstring on why there's deliberately no 6->7 bridge), a v4
        # file's chain runs out at v6 and is left untouched, to be
        # refetched live by ensure_career_baselines instead -- the live
        # career endpoint being fixed is exactly what makes this safe.
        skater_path = career_doc_path("nhl", "20262027", 8482078)
        goalie_path = career_doc_path("nhl", "20262027", 8480193)
        skater_path.parent.mkdir(parents=True, exist_ok=True)
        skater_path.write_text(json.dumps(_v4_skater_doc()))
        goalie_path.write_text(json.dumps(_v4_goalie_doc()))

        outcomes = migrate_career_baselines_on_disk("nhl", "20262027")

        assert {o.action for o in outcomes} == {"needs_refetch"}
        assert len(outcomes) == 2

        with skater_path.open() as f:
            on_disk = json.load(f)
        assert on_disk["schema_version"] == 4  # left exactly as-is

    def test_dry_run_reports_without_writing(self, tmp_data_dir: Path) -> None:
        path = career_doc_path("nhl", "20262027", 8482078)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_v4_skater_doc()))

        outcomes = migrate_career_baselines_on_disk("nhl", "20262027", dry_run=True)
        assert outcomes[0].action == "needs_refetch"

        with path.open() as f:
            on_disk = json.load(f)
        assert on_disk["schema_version"] == 4  # untouched on disk

    def test_second_run_is_idempotent_no_op(self, tmp_data_dir: Path) -> None:
        path = career_doc_path("nhl", "20262027", 8482078)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_v4_skater_doc()))

        migrate_career_baselines_on_disk("nhl", "20262027")
        second = migrate_career_baselines_on_disk("nhl", "20262027")
        # Still needs_refetch both times -- "idempotent no-op" here means
        # repeatedly reporting the same (correct) needs_refetch, not
        # reaching already_current, since nothing on disk changes either
        # run.
        assert second[0].action == "needs_refetch"

    def test_a_v6_file_also_has_no_further_bridge_and_needs_refetch(self, tmp_data_dir: Path) -> None:
        path = career_doc_path("nhl", "20262027", 8482078)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_v5_doc()))  # bridges to v6, then stops

        outcomes = migrate_career_baselines_on_disk("nhl", "20262027")
        assert outcomes[0].action == "needs_refetch"

        with path.open() as f:
            on_disk = json.load(f)
        assert on_disk["schema_version"] == 5  # left exactly as-is, not bumped to 6

    def test_missing_directory_returns_empty_list(self, tmp_data_dir: Path) -> None:
        assert migrate_career_baselines_on_disk("nhl", "99999999") == []

    def test_a_file_with_no_known_migration_path_is_left_untouched(self, tmp_data_dir: Path) -> None:
        path = career_doc_path("nhl", "20262027", 1)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_v4_skater_doc(player_id=1, schema_version=1)))

        outcomes = migrate_career_baselines_on_disk("nhl", "20262027")
        assert outcomes[0].action == "needs_refetch"

        with path.open() as f:
            on_disk = json.load(f)
        assert on_disk["schema_version"] == 1  # left exactly as-is


def test_migration_outcome_is_frozen() -> None:
    outcome = MigrationOutcome(path=Path("x"), player_id=1, action="migrated", detail="d")
    with pytest.raises(AttributeError):
        outcome.action = "already_current"  # type: ignore[misc]
