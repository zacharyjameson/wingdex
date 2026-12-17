from __future__ import annotations

from wingdex_pipeline.metrics.style import (
    ARCHETYPE_BALANCED_PRESENCE,
    ARCHETYPE_CARDIO_MERCHANT,
    ARCHETYPE_DEFENSE_FIRST,
    ARCHETYPE_DEFENSIVE_BLACK_HOLE,
    ARCHETYPE_JUST_PUNCHING_THINGS,
    ARCHETYPE_OFFENSIVE_BLACK_HOLE,
    ARCHETYPE_OFFENSIVE_MENACE,
    ARCHETYPE_OFFENSIVE_MINDED,
    ARCHETYPE_UNDER_THE_RADAR,
    DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING,
    MIN_STYLE_WINDOW_TOI_SECONDS,
    REGULAR_TOI_PERCENTILE_FLOOR,
    STYLE_HIGH_PERCENTILE_THRESHOLD,
    STYLE_MODERATE_PERCENTILE_THRESHOLD,
    STYLE_UNDER_THE_RADAR_CEILING,
    StyleAxes,
    build_skater_style,
    classify_archetype,
    not_applicable_style,
)
from wingdex_pipeline.metrics.trend import ROLLING_WINDOW_GAMES

LABELS = {
    "form": {
        "last10": {
            "on_fire": {"label": "On fire (last 10)", "description": "d"},
            "ice_cold": {"label": "Ice cold (last 10)", "description": "d"},
        },
        "season": {
            "on_fire": {"label": "Hot season", "description": "d"},
            "ice_cold": {"label": "Cold season", "description": "d"},
        },
    },
    "style": {
        "offensive_menace": {"label": "Offensive menace", "description": "d"},
        "defense_first": {"label": "Defense first", "description": "d"},
        "just_punching_things": {"label": "Just punching things", "description": "d"},
        "offensive_black_hole": {"label": "Offensive black hole", "description": "d"},
        "offensive_minded": {"label": "Offensive minded", "description": "d"},
        "cardio_merchant": {"label": "Cardio merchant", "description": "d"},
        "defensive_black_hole": {"label": "Defensive black hole", "description": "d"},
        "under_the_radar": {"label": "Under the radar", "description": "d"},
        "balanced_presence": {"label": "Balanced presence", "description": "d"},
    },
}

# A "neutral" axes baseline -- all four axes sitting below the moderate
# threshold but above the under-the-radar ceiling, so no rule but
# balanced_presence can fire unless a test explicitly overrides one axis.
NEUTRAL = StyleAxes(offense=45, shots=45, hits=45, blocks=45)
LOW = StyleAxes(offense=10, shots=10, hits=10, blocks=10)


def _classify(axes, *, regular_toi=None, relative_plus_minus_per_60=None):
    return classify_archetype(
        axes, regular_toi=regular_toi, relative_plus_minus_per_60=relative_plus_minus_per_60
    )


class TestClassifyArchetypeSingleAxisHighs:
    def test_high_offense_wins_even_with_everything_else_high_too(self) -> None:
        axes = StyleAxes(offense=90, shots=90, hits=90, blocks=90)
        assert _classify(axes) == ARCHETYPE_OFFENSIVE_MENACE

    def test_high_blocks_without_high_offense_is_defense_first(self) -> None:
        axes = StyleAxes(offense=50, shots=50, hits=90, blocks=90)
        # blocks checked before hits in the cascade -- defense_first wins
        # even though hits also clears the high bar.
        assert _classify(axes) == ARCHETYPE_DEFENSE_FIRST

    def test_high_hits_without_high_offense_or_blocks_is_just_punching_things(self) -> None:
        axes = StyleAxes(offense=50, shots=50, hits=90, blocks=50)
        assert _classify(axes) == ARCHETYPE_JUST_PUNCHING_THINGS

    def test_high_threshold_is_inclusive(self) -> None:
        axes = StyleAxes(offense=STYLE_HIGH_PERCENTILE_THRESHOLD, shots=0, hits=0, blocks=0)
        assert _classify(axes) == ARCHETYPE_OFFENSIVE_MENACE


class TestClassifyArchetypeOffensiveBlackHoleAndMinded:
    def test_high_shots_low_points_is_offensive_black_hole(self) -> None:
        axes = StyleAxes(offense=20, shots=85, hits=20, blocks=20)
        assert _classify(axes) == ARCHETYPE_OFFENSIVE_BLACK_HOLE

    def test_high_shots_and_high_points_is_menace_not_black_hole(self) -> None:
        # Good results alongside the volume -- menace is checked first
        # and wins; the black-hole framing only applies when results
        # are genuinely low.
        axes = StyleAxes(offense=85, shots=85, hits=20, blocks=20)
        assert _classify(axes) == ARCHETYPE_OFFENSIVE_MENACE

    def test_high_shots_moderate_points_is_not_black_hole(self) -> None:
        # Points above the "low" ceiling but below the "menace" bar --
        # not a black hole (the ceiling, not the ocean, is the gate).
        axes = StyleAxes(offense=50, shots=85, hits=20, blocks=20)
        assert _classify(axes) != ARCHETYPE_OFFENSIVE_BLACK_HOLE

    def test_moderate_offense_without_black_hole_pattern_is_offensive_minded(self) -> None:
        axes = StyleAxes(
            offense=STYLE_MODERATE_PERCENTILE_THRESHOLD, shots=50, hits=20, blocks=20
        )
        assert _classify(axes) == ARCHETYPE_OFFENSIVE_MINDED

    def test_offense_just_below_moderate_threshold_is_not_offensive_minded(self) -> None:
        axes = StyleAxes(
            offense=STYLE_MODERATE_PERCENTILE_THRESHOLD - 1, shots=50, hits=20, blocks=20
        )
        assert _classify(axes) != ARCHETYPE_OFFENSIVE_MINDED


class TestClassifyArchetypeLowActivityBranch:
    def test_all_low_with_regular_toi_and_neutral_plus_minus_is_cardio_merchant(self) -> None:
        result = _classify(LOW, regular_toi=True, relative_plus_minus_per_60=0.5)
        assert result == ARCHETYPE_CARDIO_MERCHANT

    def test_all_low_with_regular_toi_and_no_plus_minus_data_is_cardio_merchant(self) -> None:
        # Season scope: relative_plus_minus_per_60 is always None (never
        # computed at that scope) -- must still resolve to cardio_merchant,
        # not silently fail or default to black hole.
        result = _classify(LOW, regular_toi=True, relative_plus_minus_per_60=None)
        assert result == ARCHETYPE_CARDIO_MERCHANT

    def test_all_low_with_regular_toi_and_bad_plus_minus_is_defensive_black_hole(self) -> None:
        result = _classify(
            LOW,
            regular_toi=True,
            relative_plus_minus_per_60=DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING,
        )
        assert result == ARCHETYPE_DEFENSIVE_BLACK_HOLE

    def test_bad_plus_minus_threshold_is_inclusive(self) -> None:
        result = _classify(
            LOW,
            regular_toi=True,
            relative_plus_minus_per_60=DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING - 0.001,
        )
        assert result == ARCHETYPE_DEFENSIVE_BLACK_HOLE

    def test_plus_minus_just_above_ceiling_is_cardio_merchant_not_black_hole(self) -> None:
        result = _classify(
            LOW,
            regular_toi=True,
            relative_plus_minus_per_60=DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING + 0.001,
        )
        assert result == ARCHETYPE_CARDIO_MERCHANT

    def test_all_low_without_regular_toi_is_under_the_radar_even_with_bad_plus_minus(self) -> None:
        # A limited/part-time player with a bad relative +/- is still
        # "under the radar", not "defensive black hole" -- black hole
        # requires REGULAR ice time (a player trusted with a normal
        # role, not a healthy scratch candidate).
        result = _classify(
            LOW,
            regular_toi=False,
            relative_plus_minus_per_60=DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING,
        )
        assert result == ARCHETYPE_UNDER_THE_RADAR

    def test_all_low_with_unknown_toi_defaults_to_under_the_radar(self) -> None:
        # regular_toi=None (couldn't be computed) is treated as NOT
        # regular -- the more conservative default.
        result = _classify(LOW, regular_toi=None, relative_plus_minus_per_60=-5.0)
        assert result == ARCHETYPE_UNDER_THE_RADAR

    def test_under_the_radar_ceiling_is_inclusive(self) -> None:
        axes = StyleAxes(
            offense=STYLE_UNDER_THE_RADAR_CEILING,
            shots=STYLE_UNDER_THE_RADAR_CEILING,
            hits=STYLE_UNDER_THE_RADAR_CEILING,
            blocks=STYLE_UNDER_THE_RADAR_CEILING,
        )
        assert _classify(axes, regular_toi=False) == ARCHETYPE_UNDER_THE_RADAR

    def test_one_axis_just_above_ceiling_breaks_the_low_activity_branch(self) -> None:
        axes = StyleAxes(
            offense=STYLE_UNDER_THE_RADAR_CEILING + 1,
            shots=STYLE_UNDER_THE_RADAR_CEILING,
            hits=STYLE_UNDER_THE_RADAR_CEILING,
            blocks=STYLE_UNDER_THE_RADAR_CEILING,
        )
        assert _classify(axes, regular_toi=True) == ARCHETYPE_BALANCED_PRESENCE


class TestClassifyArchetypeBalancedAndMissing:
    def test_middling_everywhere_is_balanced_presence(self) -> None:
        assert _classify(NEUTRAL) == ARCHETYPE_BALANCED_PRESENCE

    def test_missing_axis_returns_none(self) -> None:
        assert _classify(StyleAxes(None, 50, 50, 50)) is None
        assert _classify(StyleAxes(50, None, 50, 50)) is None
        assert _classify(StyleAxes(50, 50, None, 50)) is None
        assert _classify(StyleAxes(50, 50, 50, None)) is None


def _peer_row(**overrides) -> dict:
    row = {
        "points_per_60": 2.0,
        "shots_per_60": 8.0,
        "hits_per_60": 4.0,
        "blocked_shots_per_60": 2.0,
        "toi_seconds": 60000,
        "games_played": 40,
    }
    row.update(overrides)
    return row


def _pools(**overrides) -> dict:
    pools = {
        "points_per_60": [1.0, 2.0, 3.0, 4.0, 5.0],
        "shots_per_60": [4.0, 6.0, 8.0, 10.0, 12.0],
        "hits_per_60": [1.0, 2.0, 3.0, 4.0, 5.0],
        "blocked_shots_per_60": [0.5, 1.0, 1.5, 2.0, 2.5],
        "toi_per_game": [1000.0, 1200.0, 1400.0, 1600.0, 1800.0],
    }
    pools.update(overrides)
    return pools


def _game(game_id: int = 1, **overrides) -> dict:
    row = {
        "game_id": game_id,
        "points": 1,
        "shots_on_goal": 4,
        "hits": 2,
        "blocked_shots": 1,
        "plus_minus": 0,
        "toi_seconds": 1500,
    }
    row.update(overrides)
    return row


class TestBuildSkaterStyle:
    def test_season_entry_is_ok_and_labeled_when_sample_and_data_are_present(self) -> None:
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=[],
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["season"]["status"] == "ok"
        assert style["season"]["archetype"] is not None
        assert style["season"]["label"] == LABELS["style"][style["season"]["archetype"]]["label"]
        assert style["season"]["axes"]["offense"] is not None
        assert style["season"]["relative_plus_minus_per_60"] is None  # never computed at season scope

    def test_season_entry_is_limited_sample_when_player_does_not_meet_min_sample(self) -> None:
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=[],
            meets_min_sample=False,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["season"]["status"] == "limited_sample"
        assert style["season"]["archetype"] is None
        assert style["season"]["label"] is None

    def test_season_entry_is_no_data_when_a_pool_is_empty(self) -> None:
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(hits_per_60=[]),
            rolling_games=[],
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["season"]["status"] == "no_data"
        assert style["season"]["archetype"] is None

    def test_last10_entry_is_insufficient_games_below_rolling_window_size(self) -> None:
        games = [_game(i) for i in range(ROLLING_WINDOW_GAMES - 1)]
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=games,
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["last10"]["status"] == "insufficient_games"
        assert style["last10"]["archetype"] is None

    def test_last10_entry_is_insufficient_window_toi_with_full_games_but_low_toi(self) -> None:
        low_toi_per_game = (MIN_STYLE_WINDOW_TOI_SECONDS - 1) // ROLLING_WINDOW_GAMES
        games = [_game(i, toi_seconds=low_toi_per_game) for i in range(ROLLING_WINDOW_GAMES)]
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=games,
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["last10"]["status"] == "insufficient_window_toi"
        assert style["last10"]["archetype"] is None

    def test_last10_entry_is_ok_with_a_full_qualifying_window(self) -> None:
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi) for i in range(ROLLING_WINDOW_GAMES)]
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=games,
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["last10"]["status"] == "ok"
        assert style["last10"]["archetype"] is not None

    def test_last10_does_not_require_meets_min_sample(self) -> None:
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi) for i in range(ROLLING_WINDOW_GAMES)]
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=games,
            meets_min_sample=False,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["season"]["status"] == "limited_sample"
        assert style["last10"]["status"] == "ok"

    def test_relative_plus_minus_excludes_the_player_himself(self) -> None:
        # Player 1 and player 2 both appear in the same games; player 1
        # is on a bad stretch (-2 per game at 1500s TOI), player 2 is
        # neutral. Player 1's relative +/- must be computed against
        # player 2 ONLY, not diluted by his own (bad) number.
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi, plus_minus=-2) for i in range(ROLLING_WINDOW_GAMES)]
        game_docs_by_id = {
            i: {
                "game_id": i,
                "skaters": [
                    {"player_id": 1, "plus_minus": -2, "toi_seconds": per_game_toi},
                    {"player_id": 2, "plus_minus": 0, "toi_seconds": per_game_toi},
                ],
            }
            for i in range(ROLLING_WINDOW_GAMES)
        }
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=games,
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id=game_docs_by_id,
            labels_config=LABELS,
        )
        # player rate: -2/(per_game_toi/3600)*... computed via sum: -2*10 pm over 10*per_game_toi secs
        player_rate = (-2 * ROLLING_WINDOW_GAMES) / (per_game_toi * ROLLING_WINDOW_GAMES) * 3600.0
        teammate_rate = 0.0
        expected = round(player_rate - teammate_rate, 3)
        assert style["last10"]["relative_plus_minus_per_60"] == expected

    def test_relative_plus_minus_is_none_without_game_docs(self) -> None:
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi) for i in range(ROLLING_WINDOW_GAMES)]
        style = build_skater_style(
            peer_row=_peer_row(),
            pools=_pools(),
            rolling_games=games,
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},  # no teammate data available at all
            labels_config=LABELS,
        )
        assert style["last10"]["relative_plus_minus_per_60"] is None


class TestRegularToiPercentile:
    def test_season_toi_percentile_reflects_the_toi_per_game_pool(self) -> None:
        # toi_seconds/games_played = 60000/40 = 1500, which sits in the
        # middle of the _pools() toi_per_game pool.
        style = build_skater_style(
            peer_row=_peer_row(toi_seconds=60000, games_played=40),
            pools=_pools(),
            rolling_games=[],
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["season"]["toi_percentile"] is not None

    def test_low_toi_per_game_gives_low_toi_percentile(self) -> None:
        style = build_skater_style(
            peer_row=_peer_row(toi_seconds=20000, games_played=40),  # 500s/game -- very low
            pools=_pools(),
            rolling_games=[],
            meets_min_sample=True,
            player_id=1,
            game_docs_by_id={},
            labels_config=LABELS,
        )
        assert style["season"]["toi_percentile"] < REGULAR_TOI_PERCENTILE_FLOOR


class TestNotApplicableStyle:
    def test_both_windows_are_not_applicable_with_null_archetype_and_axes(self) -> None:
        style = not_applicable_style(LABELS)
        for window in ("season", "last10"):
            assert style[window]["status"] == "not_applicable"
            assert style[window]["archetype"] is None
            assert style[window]["label"] is None
            assert style[window]["axes"] == {
                "offense": None,
                "shots": None,
                "hits": None,
                "blocks": None,
            }
            assert style[window]["toi_percentile"] is None
            assert style[window]["relative_plus_minus_per_60"] is None
