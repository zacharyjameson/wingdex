from __future__ import annotations

import pytest

from wingdex_pipeline.league_config import (
    UnknownPositionCodeError,
    capabilities,
    load_leagues_config,
    min_sample,
    position_group_for,
    stat_definitions,
)


def test_config_loads_and_validates() -> None:
    config = load_leagues_config()
    assert "nhl" in config["leagues"]
    assert "pwhl" in config["leagues"]


@pytest.mark.parametrize(
    ("code", "expected_group"),
    [("C", "forward"), ("L", "forward"), ("R", "forward"), ("D", "defense"), ("G", "goalie")],
)
def test_nhl_position_group_mapping(code: str, expected_group: str) -> None:
    assert position_group_for("nhl", code) == expected_group


@pytest.mark.parametrize(
    ("code", "expected_group"),
    [("C", "forward"), ("LW", "forward"), ("RW", "forward"), ("LD", "defense"), ("RD", "defense")],
)
def test_pwhl_position_group_mapping(code: str, expected_group: str) -> None:
    assert position_group_for("pwhl", code) == expected_group


def test_unknown_position_code_raises() -> None:
    with pytest.raises(UnknownPositionCodeError):
        position_group_for("nhl", "WING")  # not a real NHL position code


def test_unknown_league_raises_key_error() -> None:
    with pytest.raises(KeyError):
        position_group_for("khl", "C")


def test_nhl_skater_toi_minimum_is_150_minutes_in_seconds() -> None:
    # 150 minutes, per the owner's review: an exposure floor, not a GP
    # floor. See config/leagues.json for the full justification.
    assert min_sample("nhl")["skater_toi_seconds"] == 150 * 60


def test_nhl_goalie_shots_against_minimum() -> None:
    assert min_sample("nhl")["goalie_shots_against"] == 250


def test_pwhl_skater_toi_minimum_is_null_because_unavailable() -> None:
    # Confirmed during Phase 0 probing: PWHL has no per-game skater TOI.
    assert min_sample("pwhl")["skater_toi_seconds"] is None


def test_giveaway_takeaway_stat_is_not_rankable_and_flagged_scorer_dependent() -> None:
    defs = {d["key"]: d for d in stat_definitions("nhl")}
    gt = defs["giveaway_takeaway_diff"]
    assert gt["rankable"] is False
    assert gt["comparability"] == "scorer_dependent"


def test_hits_and_blocked_shots_stats_are_flagged_activity_not_production() -> None:
    # Split into two separately-ranked stats (2026-12-17 change) rather
    # than one combined hits_blocks_per_60 -- "hits a lot" and "blocks a
    # lot" are different roles a combined number blurred together.
    defs = {d["key"]: d for d in stat_definitions("nhl")}
    hits = defs["hits_per_60"]
    blocks = defs["blocked_shots_per_60"]
    assert hits["category"] == "activity"
    assert hits["rankable"] is True  # rankable as activity, not as "quality"
    assert "scorer" in hits["caveat"]
    assert blocks["category"] == "activity"
    assert blocks["rankable"] is True
    assert "team" in blocks["caveat"]


def test_save_pct_is_headline_and_gaa_is_secondary() -> None:
    defs = {d["key"]: d for d in stat_definitions("nhl")}
    assert defs["save_pct"]["headline"] is True
    assert defs["gaa"]["headline"] is False
    assert "team's defense" in defs["gaa"]["caveat"]


def test_points_per_60_caveat_mentions_power_play() -> None:
    defs = {d["key"]: d for d in stat_definitions("nhl")}
    caveat = defs["points_per_60"]["caveat"]
    assert "power-play" in caveat or "power play" in caveat


def test_nhl_capabilities_true_for_toi_and_giveaways() -> None:
    caps = capabilities("nhl")
    assert caps["skater_game_level_toi"] is True
    assert caps["skater_game_level_giveaways_takeaways"] is True


def test_pwhl_capabilities_false_for_toi_and_giveaways() -> None:
    caps = capabilities("pwhl")
    assert caps["skater_game_level_toi"] is False
    assert caps["skater_game_level_giveaways_takeaways"] is False


def test_pwhl_has_no_stat_definitions_yet() -> None:
    # No PWHL ingestion pipeline exists yet -- out of scope for v1 beyond
    # the Phase 0 probe. The capability model should still be queryable
    # without erroring.
    assert stat_definitions("pwhl") == []
