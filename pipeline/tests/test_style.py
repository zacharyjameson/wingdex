from __future__ import annotations

from wingdex_pipeline.metrics.confidence import (
    TIER_EARLY_READ,
    TIER_ESTABLISHED,
    TIER_INSUFFICIENT,
    TIER_SETTLING,
)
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


def _build_style(
    *,
    peer_row=None,
    pools=None,
    rolling_games=(),
    season_tier=TIER_ESTABLISHED,
    window_tier=TIER_ESTABLISHED,
    prior_rates=None,
    early_pools=None,
    k_denominator_units=None,
    player_id=1,
    game_docs_by_id=None,
):
    """Thin wrapper around build_skater_style with sensible defaults for
    the pre-existing (non-shrinkage) tests below: season_tier/window_tier
    default to "established" (the exact pre-shrinkage path), and the
    three shrinkage inputs default to empty (no prior/early pool for any
    stat) -- which is exactly correct for an established-tier player
    (the established path never looks at them) and, applied to a
    below-threshold player, correctly reports "no real estimate
    available" rather than fabricating one. See TestEarlyReadStyle for
    the shrinkage-enabled path.
    """
    return build_skater_style(
        peer_row=peer_row if peer_row is not None else _peer_row(),
        pools=pools if pools is not None else _pools(),
        rolling_games=list(rolling_games),
        season_tier=season_tier,
        window_tier=window_tier,
        prior_rates=prior_rates if prior_rates is not None else {},
        early_pools=early_pools if early_pools is not None else {},
        k_denominator_units=k_denominator_units if k_denominator_units is not None else {},
        player_id=player_id,
        game_docs_by_id=game_docs_by_id if game_docs_by_id is not None else {},
        labels_config=LABELS,
    )


class TestBuildSkaterStyle:
    def test_season_entry_is_ok_and_labeled_when_sample_and_data_are_present(self) -> None:
        style = _build_style(season_tier=TIER_ESTABLISHED)
        assert style["season"]["status"] == "ok"
        assert style["season"]["confidence_tier"] == "established"
        assert style["season"]["archetype"] is not None
        assert style["season"]["label"] == LABELS["style"][style["season"]["archetype"]]["label"]
        assert style["season"]["axes"]["offense"] is not None
        assert style["season"]["relative_plus_minus_per_60"] is None  # never computed at season scope

    def test_season_entry_is_limited_sample_when_below_the_early_read_floor(self) -> None:
        style = _build_style(season_tier=TIER_INSUFFICIENT)
        assert style["season"]["status"] == "limited_sample"
        assert style["season"]["confidence_tier"] == "insufficient"
        assert style["season"]["archetype"] is None
        assert style["season"]["label"] is None

    def test_season_entry_is_no_data_when_a_pool_is_empty(self) -> None:
        style = _build_style(pools=_pools(hits_per_60=[]), season_tier=TIER_ESTABLISHED)
        assert style["season"]["status"] == "no_data"
        assert style["season"]["archetype"] is None

    def test_last10_entry_is_insufficient_games_with_zero_games(self) -> None:
        # Removed 2026-12-22: style no longer requires a FULL rolling
        # window before it will say anything (it's descriptive, not a
        # change claim -- see metrics/style.py's module docstring on
        # early-read shrinkage). Zero games in the window is the only
        # remaining "insufficient_games" case.
        style = _build_style(rolling_games=[], window_tier=TIER_ESTABLISHED)
        assert style["last10"]["status"] == "insufficient_games"
        assert style["last10"]["archetype"] is None

    def test_last10_entry_is_insufficient_window_toi_below_the_early_read_floor(self) -> None:
        games = [_game(i, toi_seconds=50) for i in range(2)]
        style = _build_style(rolling_games=games, window_tier=TIER_INSUFFICIENT)
        assert style["last10"]["status"] == "insufficient_window_toi"
        assert style["last10"]["confidence_tier"] == "insufficient"
        assert style["last10"]["archetype"] is None

    def test_last10_entry_is_ok_with_a_full_qualifying_window(self) -> None:
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi) for i in range(ROLLING_WINDOW_GAMES)]
        style = _build_style(rolling_games=games, window_tier=TIER_ESTABLISHED)
        assert style["last10"]["status"] == "ok"
        assert style["last10"]["confidence_tier"] == "established"
        assert style["last10"]["archetype"] is not None

    def test_last10_tier_is_independent_of_season_tier(self) -> None:
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi) for i in range(ROLLING_WINDOW_GAMES)]
        style = _build_style(rolling_games=games, season_tier=TIER_INSUFFICIENT, window_tier=TIER_ESTABLISHED)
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
        style = _build_style(
            rolling_games=games, window_tier=TIER_ESTABLISHED, game_docs_by_id=game_docs_by_id
        )
        # player rate: -2/(per_game_toi/3600)*... computed via sum: -2*10 pm over 10*per_game_toi secs
        player_rate = (-2 * ROLLING_WINDOW_GAMES) / (per_game_toi * ROLLING_WINDOW_GAMES) * 3600.0
        teammate_rate = 0.0
        expected = round(player_rate - teammate_rate, 3)
        assert style["last10"]["relative_plus_minus_per_60"] == expected

    def test_relative_plus_minus_is_none_without_game_docs(self) -> None:
        per_game_toi = (MIN_STYLE_WINDOW_TOI_SECONDS // ROLLING_WINDOW_GAMES) + 100
        games = [_game(i, toi_seconds=per_game_toi) for i in range(ROLLING_WINDOW_GAMES)]
        style = _build_style(rolling_games=games, window_tier=TIER_ESTABLISHED)  # no teammate data available
        assert style["last10"]["relative_plus_minus_per_60"] is None


class TestEarlyReadStyle:
    """The actual point of this feature: a style read from game 1 on,
    via a shrunk percentile, below the established bar -- see
    metrics/style.py's module docstring and metrics/shrinkage.py.
    """

    def test_season_style_is_ok_with_shrinkage_even_below_established_threshold(self) -> None:
        # A high-offense peer row (points_per_60=5.0, near the top of
        # the pool) with a shrinkage prior pulling toward the pool mean
        # (3.0) and a real early-read pool to rank against -- enough to
        # produce a genuine "ok" style read at the "early_read" tier,
        # not a bare limited_sample.
        prior_rates = {
            "points_per_60": 3.0,
            "shots_per_60": 8.0,
            "hits_per_60": 3.0,
            "blocked_shots_per_60": 1.5,
        }
        early_pools = {
            "points_per_60": [1.0, 2.0, 3.0, 4.0, 5.0],
            "shots_per_60": [4.0, 6.0, 8.0, 10.0, 12.0],
            "hits_per_60": [1.0, 2.0, 3.0, 4.0, 5.0],
            "blocked_shots_per_60": [0.5, 1.0, 1.5, 2.0, 2.5],
        }
        k_units = {
            "points_per_60": 120.0 * 60.0,
            "shots_per_60": 20.0 * 60.0,
            "hits_per_60": 40.0 * 60.0,
            "blocked_shots_per_60": 50.0 * 60.0,
        }
        peer_row = _peer_row(
            points_per_60=5.0, toi_seconds=1200, games_played=1
        )  # one game played, tiny TOI
        style = _build_style(
            peer_row=peer_row,
            season_tier=TIER_EARLY_READ,
            prior_rates=prior_rates,
            early_pools=early_pools,
            k_denominator_units=k_units,
        )
        assert style["season"]["status"] == "ok"
        assert style["season"]["confidence_tier"] == "early_read"
        assert style["season"]["archetype"] is not None
        # The shrunk percentile should sit somewhere between "no signal
        # at all" (50, the prior) and the raw rank -- never outside
        # [0, 100].
        assert 0 <= style["season"]["axes"]["offense"] <= 100

    def test_last10_style_is_ok_with_shrinkage_from_a_single_game(self) -> None:
        prior_rates = {
            "points_per_60": 3.0,
            "shots_per_60": 8.0,
            "hits_per_60": 3.0,
            "blocked_shots_per_60": 1.5,
        }
        early_pools = {
            "points_per_60": [1.0, 2.0, 3.0, 4.0, 5.0],
            "shots_per_60": [4.0, 6.0, 8.0, 10.0, 12.0],
            "hits_per_60": [1.0, 2.0, 3.0, 4.0, 5.0],
            "blocked_shots_per_60": [0.5, 1.0, 1.5, 2.0, 2.5],
        }
        k_units = {
            "points_per_60": 120.0 * 60.0,
            "shots_per_60": 20.0 * 60.0,
            "hits_per_60": 40.0 * 60.0,
            "blocked_shots_per_60": 50.0 * 60.0,
        }
        games = [_game(1, points=2, toi_seconds=900)]  # one game, 15 minutes
        style = _build_style(
            rolling_games=games,
            window_tier=TIER_SETTLING,
            prior_rates=prior_rates,
            early_pools=early_pools,
            k_denominator_units=k_units,
        )
        assert style["last10"]["status"] == "ok"
        assert style["last10"]["confidence_tier"] == "settling"
        assert style["last10"]["archetype"] is not None


class TestRegularToiPercentile:
    def test_season_toi_percentile_reflects_the_toi_per_game_pool(self) -> None:
        # toi_seconds/games_played = 60000/40 = 1500, which sits in the
        # middle of the _pools() toi_per_game pool.
        style = _build_style(peer_row=_peer_row(toi_seconds=60000, games_played=40))
        assert style["season"]["toi_percentile"] is not None

    def test_low_toi_per_game_gives_low_toi_percentile(self) -> None:
        style = _build_style(peer_row=_peer_row(toi_seconds=20000, games_played=40))  # 500s/game -- very low
        assert style["season"]["toi_percentile"] < REGULAR_TOI_PERCENTILE_FLOOR

    def test_toi_percentile_is_never_shrunk_even_at_the_early_read_tier(self) -> None:
        # toi_per_game is deliberately excluded from shrinkage (no
        # shrinkage_k was requested for it) -- passing a prior/early
        # pool for the four AXIS stats only (never "toi_per_game")
        # must not change this at all; the raw toi_per_game value is
        # still ranked against the raw, established-only pool,
        # regardless of confidence tier.
        prior_rates = {"points_per_60": 3.0}
        style = _build_style(
            peer_row=_peer_row(toi_seconds=60000, games_played=40),
            season_tier=TIER_EARLY_READ,
            prior_rates=prior_rates,
        )
        assert style["season"]["toi_percentile"] is not None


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
