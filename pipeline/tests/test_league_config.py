from __future__ import annotations

import pytest

from wingdex_pipeline.league_config import (
    UnknownPositionCodeError,
    brand,
    capabilities,
    load_leagues_config,
    min_sample,
    position_group_for,
    project_slug,
    stat_definitions,
)


def test_config_loads_and_validates() -> None:
    config = load_leagues_config()
    assert "nhl" in config["leagues"]
    assert "pwhl" in config["leagues"]


class TestProjectSlugAndBrand:
    """Two-brand-config task (2027-01-01): config/leagues.json's
    project-wide project_slug (repo/URL identity, never league-
    specific) and each league's own on-page brand block (distinct from
    display_name, the league's real name)."""

    def test_project_slug_is_wingdex(self) -> None:
        assert project_slug() == "wingdex"

    def test_nhl_brand_is_wingdex(self) -> None:
        nhl_brand = brand("nhl")
        assert nhl_brand["name"] == "Wingdex"
        assert nhl_brand["wordmark"] == "Wingdex"
        assert nhl_brand["tagline"]

    def test_pwhl_brand_is_clutchstack(self) -> None:
        pwhl_brand = brand("pwhl")
        assert pwhl_brand["name"] == "ClutchStack"
        assert pwhl_brand["wordmark"] == "ClutchStack"
        assert pwhl_brand["tagline"]

    def test_the_two_brands_are_distinct(self) -> None:
        assert brand("nhl")["name"] != brand("pwhl")["name"]

    def test_project_slug_stays_the_same_regardless_of_league_brand(self) -> None:
        # The repo/URL identity never varies by league, unlike brand.
        assert project_slug() == "wingdex"
        assert brand("nhl")["name"] != project_slug()
        assert brand("pwhl")["name"] != project_slug()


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


def test_pwhl_skater_toi_minimum_is_season_length_scaled() -> None:
    # Tier-scaling task (2026-12-23): PWHL's established-tier TOI floor
    # used to reuse NHL's exact 9000s (150 min) -- see
    # config/leagues.json's pwhl.min_sample.skater_toi_seconds_note for
    # the superseded reasoning. It's now scaled by games_per_season
    # (round(9000 * 30/82) = 3300s), strictly below NHL's own number.
    assert min_sample("pwhl")["skater_toi_seconds"] == 3300
    assert min_sample("pwhl")["skater_toi_seconds"] < min_sample("nhl")["skater_toi_seconds"]


def test_pwhl_goalie_shots_against_minimum_is_season_length_scaled() -> None:
    assert min_sample("pwhl")["goalie_shots_against"] == 90
    assert min_sample("pwhl")["goalie_shots_against"] < min_sample("nhl")["goalie_shots_against"]


def test_games_per_season() -> None:
    from wingdex_pipeline.league_config import games_per_season

    assert games_per_season("nhl") == 82
    assert games_per_season("pwhl") == 30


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


def test_pwhl_capabilities_false_for_giveaways_only() -> None:
    # Phase C: skater_game_level_toi flipped true (gameshifts, docs/
    # DATA-SOURCES.md 2.11.1) -- giveaways/takeaways remain unavailable
    # (no endpoint found for that at all, any phase).
    caps = capabilities("pwhl")
    assert caps["skater_game_level_toi"] is True
    assert caps["skater_game_level_giveaways_takeaways"] is False


def test_pwhl_has_per_game_and_per_60_stat_definitions() -> None:
    # Phase C: PWHL now has real per-game skater TOI (gameshifts), so
    # it gets per-60 stat_definitions too, same as NHL -- see
    # config/leagues.json's pwhl.stat_definitions and
    # pwhl.capabilities.rate_form/style. Career stays unavailable
    # (capabilities.career: false).
    defs = stat_definitions("pwhl")
    assert defs
    keys = {sd["key"] for sd in defs}
    assert "points_per_game" in keys
    assert "points_per_60" in keys
    assert "save_pct" in keys
    assert any(key.endswith("_per_60") for key in keys)
