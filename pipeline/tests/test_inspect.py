from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from wingdex_pipeline.inspect import (
    AmbiguousPlayerQueryError,
    PlayerNotFoundError,
    find_player,
    format_compare_table,
    format_list_table,
    format_player_detail,
    load_all_players,
    percentile_tier_label,
)
from wingdex_pipeline.io_paths import player_doc_path
from wingdex_pipeline.schema_validate import validate_document


def _stat(
    key: str,
    label: str,
    *,
    category: str = "production",
    season_value: float | None = 2.0,
    status: str = "ranked",
    percentile: float | None = 70.0,
    confidence_tier: str = "established",
    rankable: bool = True,
    comparability: str | None = None,
    caveat: str | None = None,
    higher_is_better: bool = True,
    trend_status: str = "ok",
    direction: str | None = "no_clear_change",
    direction_label: str | None = "no clear change",
    rolling_value: float | None = 2.0,
    season_with_team_value: float | None = 2.0,
    rolling_games_count: int = 10,
    career_status: str = "ok",
    career_direction: str | None = "no_clear_change",
    career_direction_label: str | None = "in line with his career norm",
    career_reason: str | None = None,
    career_value: float | None = 1.9,
    season_value_for_comparison: float | None = 2.0,
    prior_games: int = 400,
    headline: bool = False,
    last10_form_status: str = "ok",
    last10_form_tag: str | None = None,
    last10_form_label: str | None = None,
    last10_form_basis: str | None = None,
    season_form_status: str = "ok",
    season_form_tag: str | None = None,
    season_form_label: str | None = None,
    season_form_basis: str | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "category": category,
        "headline": headline,
        "caveat": caveat,
        "comparability": comparability,
        "higher_is_better": higher_is_better,
        "season_value": season_value,
        "status": status,
        "percentile": percentile if status in ("ranked", "early_read") else None,
        "confidence_tier": confidence_tier if rankable else "not_applicable",
        "trend": {
            "rolling_value": rolling_value,
            "season_with_team_value": season_with_team_value,
            "rolling_games_count": rolling_games_count,
            "status": trend_status,
            "direction": direction,
            "direction_label": direction_label,
        },
        "form": {
            "last10": {
                "status": last10_form_status,
                "tag": last10_form_tag,
                "label": last10_form_label,
                "basis": last10_form_basis,
            },
            "season": {
                "status": season_form_status,
                "tag": season_form_tag,
                "label": season_form_label,
                "basis": season_form_basis,
            },
        },
        "career": {
            "status": career_status,
            "direction": career_direction,
            "direction_label": career_direction_label,
            "reason": career_reason,
            "career_value": career_value,
            "season_value_for_comparison": season_value_for_comparison,
            "prior_games": prior_games,
        },
    }


def _player_doc(
    *,
    player_id: int = 1,
    name: str = "Test Player",
    jersey_number: int | None = 71,
    team: str = "DET",
    position: str = "C",
    position_group: str = "forward",
    role: str = "skater",
    multi_team_season: bool = False,
    games_played_with_team: int = 10,
    games_played_season_all_teams: int = 10,
    meets_min_sample: bool = True,
    stats: list[dict[str, Any]] | None = None,
    style: dict[str, Any] | None = None,
    streaks: dict[str, Any] | None = None,
    confidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    not_applicable_style_entry = {
        "status": "not_applicable",
        "archetype": None,
        "label": None,
        "confidence_tier": "not_applicable",
        "axes": {"offense": None, "shots": None, "hits": None, "blocks": None},
        "toi_percentile": None,
        "relative_plus_minus_per_60": None,
    }
    not_applicable_streaks_entry = {
        "status": "not_applicable",
        "current_point_streak": None,
        "longest_point_streak": None,
        "current_pointless_streak": None,
    }
    ok_streaks_entry = {
        "status": "ok",
        "current_point_streak": {"games": 0, "goals": 0, "assists": 0, "points": 0, "start_date": None},
        "longest_point_streak": {"games": 0, "start_date": None, "end_date": None},
        "current_pointless_streak": {"games": 0},
    }
    resolved_stats = stats if stats is not None else [_stat("points_per_60", "Points per 60 minutes")]
    headline_stat = next((s for s in resolved_stats if s["headline"]), None)
    skater_totals = {
        "games": games_played_with_team,
        "goals": 0,
        "assists": 0,
        "points": 0,
        "shots": 0,
        "hits": 0,
        "blocked_shots": 0,
        "plus_minus": 0,
        "pim": 0,
        "avg_toi_seconds": 1000.0 if games_played_with_team > 0 else None,
        "shots_against": None,
        "saves": None,
        "goals_against": None,
        "save_pct": None,
    }
    goalie_totals = {
        "games": games_played_with_team,
        "goals": None,
        "assists": None,
        "points": None,
        "shots": None,
        "hits": None,
        "blocked_shots": None,
        "plus_minus": None,
        "pim": None,
        "avg_toi_seconds": 3600.0 if games_played_with_team > 0 else None,
        "shots_against": 0,
        "saves": 0,
        "goals_against": 0,
        "save_pct": None,
    }
    totals = skater_totals if role == "skater" else goalie_totals
    return {
        "schema_version": 1,
        "league": "nhl",
        "season": "20262027",
        "player_id": player_id,
        "name": name,
        "jersey_number": jersey_number,
        "height_in": None,
        "weight_lb": None,
        "shoots_catches": None,
        "team": team,
        "position": position,
        "position_group": position_group,
        "role": role,
        "multi_team_season": multi_team_season,
        "games_played_season_all_teams": games_played_season_all_teams,
        "games_played_with_team": games_played_with_team,
        "meets_min_sample": meets_min_sample,
        "min_sample": {"metric": "skater_toi_seconds", "threshold": 9000, "actual": 9000},
        "confidence": confidence
        if confidence is not None
        else {
            "season": {
                "tier": "established" if meets_min_sample else "insufficient",
                "games_played": games_played_with_team,
            },
            "last10_style": {
                "tier": "established" if role == "skater" else "not_applicable",
                "games_played": games_played_with_team if role == "skater" else 0,
            },
        },
        "last10_window": {
            "games_count": games_played_with_team,
            "start_date": "2026-11-01" if games_played_with_team > 0 else None,
            "end_date": "2026-12-01" if games_played_with_team > 0 else None,
            "is_full_window": games_played_with_team >= 10,
        },
        "last10_totals": totals,
        "season_totals_with_team": totals,
        "last10_games": [],
        "season_games": [],
        "data_source": "fixtures",
        "generated_at": "2026-12-01T00:00:00+00:00",
        "stats": resolved_stats,
        "style": style
        if style is not None
        else {"season": not_applicable_style_entry, "last10": not_applicable_style_entry},
        "headline_form": (
            {
                "stat_key": headline_stat["key"],
                "stat_label": (
                    "Scoring form" if headline_stat["key"] == "points_per_60" else "Save percentage form"
                ),
                "last10": headline_stat["form"]["last10"],
                "season": headline_stat["form"]["season"],
            }
            if headline_stat is not None
            else None
        ),
        "streaks": (
            streaks
            if streaks is not None
            else (ok_streaks_entry if role == "skater" else not_applicable_streaks_entry)
        ),
        "shot_zones": {"status": "not_available_for_league"},
        "shot_summary": {"status": "not_available_for_league"},
        "deployment": {
            "status": "not_available_for_league",
            "games_with_shift_data": None,
            "games_played": None,
            "through_date": None,
            "latest_game_date": None,
            "season": None,
            "last_n": None,
        },
    }


def _write_player(tmp_data_dir: Path, doc: dict[str, Any]) -> None:
    path = player_doc_path("nhl", doc["player_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(doc, f)


class TestPlayerDocFixtureIsValid:
    def test_fixture_factory_produces_a_schema_valid_document(self) -> None:
        # Guards the other tests in this file: if _player_doc/_stat ever
        # drift from the real schema, this fails loudly instead of every
        # other test silently exercising an unrealistic shape.
        validate_document(_player_doc(), "player_metrics.schema.json")


class TestLoadAllPlayers:
    def test_empty_directory_returns_empty_list(self, tmp_data_dir: Path) -> None:
        assert load_all_players("nhl") == []

    def test_loads_and_sorts_by_name(self, tmp_data_dir: Path) -> None:
        _write_player(tmp_data_dir, _player_doc(player_id=2, name="Zach Zebra"))
        _write_player(tmp_data_dir, _player_doc(player_id=1, name="Alex Apple"))
        players = load_all_players("nhl")
        assert [p["name"] for p in players] == ["Alex Apple", "Zach Zebra"]


class TestFindPlayer:
    PLAYERS = [
        _player_doc(player_id=10, name="Kirby Dach"),
        _player_doc(player_id=11, name="Dylan Larkin"),
        _player_doc(player_id=12, name="Dylan Duke"),
    ]

    def test_finds_by_numeric_id(self) -> None:
        assert find_player("10", self.PLAYERS)["name"] == "Kirby Dach"

    def test_finds_by_unique_substring_case_insensitive(self) -> None:
        assert find_player("dach", self.PLAYERS)["name"] == "Kirby Dach"

    def test_unknown_id_raises_not_found(self) -> None:
        with pytest.raises(PlayerNotFoundError):
            find_player("99999", self.PLAYERS)

    def test_unknown_name_raises_not_found(self) -> None:
        with pytest.raises(PlayerNotFoundError):
            find_player("Nobody", self.PLAYERS)

    def test_ambiguous_substring_raises(self) -> None:
        with pytest.raises(AmbiguousPlayerQueryError):
            find_player("Dylan", self.PLAYERS)

    def test_exact_name_match_breaks_a_tie(self) -> None:
        players = [
            _player_doc(player_id=1, name="Dylan Larkin"),
            _player_doc(player_id=2, name="Dylan Larkin Jr"),
        ]
        assert find_player("Dylan Larkin", players)["player_id"] == 1


class TestPercentileTierLabel:
    def test_elite_tier(self) -> None:
        assert percentile_tier_label(95.0) == "elite"

    def test_boundary_is_inclusive(self) -> None:
        assert percentile_tier_label(90.0) == "elite"
        assert percentile_tier_label(89.9) == "above average"

    def test_well_below_average_tier(self) -> None:
        assert percentile_tier_label(2.0) == "well below average"


class TestFormatListTable:
    def test_includes_name_position_team_gp_and_sample_flag(self) -> None:
        players = [
            _player_doc(name="Full Sample", meets_min_sample=True, games_played_with_team=12),
            _player_doc(name="Limited Sample", meets_min_sample=False, games_played_with_team=2),
        ]
        table = format_list_table(players)
        assert "Full Sample" in table
        assert "Limited Sample" in table
        assert "ok" in table
        assert "limited" in table
        assert "12" in table


class TestFormatPlayerDetail:
    def test_shows_season_value_percentile_and_trend(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    season_value=2.5,
                    percentile=80.0,
                    direction="up",
                    direction_label="trending up",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "Points per 60 minutes" in text
        assert "2.5" in text
        assert "80th pct" in text
        assert "above average" in text
        assert "trending up" in text

    def test_multi_team_note_appears_when_traded(self) -> None:
        doc = _player_doc(multi_team_season=True, team="MTL,DET")
        text = format_player_detail(doc)
        assert "traded this season" in text.lower()

    def test_no_multi_team_note_when_not_traded(self) -> None:
        doc = _player_doc(multi_team_season=False)
        text = format_player_detail(doc)
        assert "traded this season" not in text.lower()

    def test_sample_warning_appears_when_below_threshold(self) -> None:
        doc = _player_doc(meets_min_sample=False)
        text = format_player_detail(doc)
        assert "sample warning" in text.lower()

    def test_limited_sample_stat_shows_not_ranked_not_a_percentile(self) -> None:
        doc = _player_doc(
            meets_min_sample=False,
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    status="limited_sample",
                    percentile=None,
                )
            ],
        )
        text = format_player_detail(doc)
        assert "limited sample" in text.lower()

    def test_insufficient_games_trend_shows_plain_language_not_no_clear_change(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    trend_status="insufficient_games",
                    direction=None,
                    direction_label="not enough games yet",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "not enough games yet" in text

    def test_unranked_stat_shows_comparability_not_a_percentile(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "giveaway_takeaway_diff",
                    "Takeaway-giveaway differential",
                    category="puck_management",
                    status="unranked",
                    percentile=None,
                    comparability="scorer_dependent",
                    trend_status="not_applicable",
                    direction=None,
                    direction_label=None,
                )
            ]
        )
        text = format_player_detail(doc)
        assert "scorer_dependent" in text
        assert "pct" not in text.split("Last 10")[0].split("\n")[-1]  # no percentile shown

    def test_caveats_are_listed(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    caveat="Includes power-play time.",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "Caveats:" in text
        assert "Includes power-play time." in text

    def test_career_column_shows_direction_label_and_prior_games(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    career_status="ok",
                    career_direction="up",
                    career_direction_label="above his career norm",
                    prior_games=553,
                )
            ]
        )
        text = format_player_detail(doc)
        assert "Career" in text
        assert "above his career norm" in text
        assert "vs 553 prior games" in text

    def test_career_column_no_prior_seasons(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    career_status="no_prior_seasons",
                    career_direction=None,
                    career_direction_label="no prior NHL seasons",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "no prior NHL seasons" in text

    def test_career_column_not_enough_career_data(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    career_status="not_enough_career_data",
                    career_direction=None,
                    career_direction_label="not enough career data yet",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "not enough career data yet" in text

    def test_career_column_insufficient_power_season_thin(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    career_status="insufficient_power",
                    career_direction=None,
                    career_direction_label="too few events to compare to his career",
                    career_reason="season_thin",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "too few events to compare to his career" in text
        assert "this season's own sample is too thin" in text

    def test_career_column_insufficient_power_career_thin(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    career_status="insufficient_power",
                    career_direction=None,
                    career_direction_label="too few events to compare to his career",
                    career_reason="career_thin",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "career sample too thin for this stat" in text

    def test_career_column_insufficient_power_both_thin(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "points_per_60",
                    "Points per 60 minutes",
                    career_status="insufficient_power",
                    career_direction=None,
                    career_direction_label="too few events to compare to his career",
                    career_reason="both",
                )
            ]
        )
        text = format_player_detail(doc)
        assert "both samples too thin" in text

    def test_career_column_not_applicable_for_puck_management(self) -> None:
        doc = _player_doc(
            stats=[
                _stat(
                    "giveaway_takeaway_diff",
                    "Takeaway-giveaway differential",
                    category="puck_management",
                    status="unranked",
                    percentile=None,
                    comparability="scorer_dependent",
                    trend_status="not_applicable",
                    direction=None,
                    direction_label=None,
                    career_status="not_applicable",
                    career_direction=None,
                    career_direction_label=None,
                )
            ]
        )
        text = format_player_detail(doc)
        assert "n/a" in text


class TestFormatCompareTable:
    def test_shows_both_players_shared_stats(self) -> None:
        a = _player_doc(player_id=1, name="Player A", position_group="forward")
        b = _player_doc(player_id=2, name="Player B", position_group="forward")
        table = format_compare_table(a, b)
        assert "Player A" in table
        assert "Player B" in table
        assert "Points per 60 minutes" in table

    def test_different_position_groups_raises(self) -> None:
        a = _player_doc(player_id=1, name="Forward Guy", position_group="forward")
        b = _player_doc(player_id=2, name="Goalie Guy", position_group="goalie", role="goalie")
        with pytest.raises(ValueError, match="different position pools"):
            format_compare_table(a, b)
