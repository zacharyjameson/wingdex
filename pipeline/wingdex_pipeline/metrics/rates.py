"""Ratio-of-sums rate math, used for both the rolling (last-10-games) and
season-with-this-team windows that player_metrics.py computes from a
player's own per-game rows.

**The one rule that matters here: a rate over a window of games is
always `sum(numerator) / sum(denominator)`, never the average of each
game's own per-game rate.** Averaging per-game rates lets a single
low-ice-time game swing the result just as much as a full 20-minute game
-- which is backwards, since a low-TOI game is exactly where a per-game
rate is noisiest (a lucky bounce in 3 minutes of ice time produces a
wild per-60 number that a 20-minute game would never produce from the
same bounce). Summing numerator and denominator across the whole window
*before* dividing weights every minute (or every shot, for goalies)
equally, which is also how the season-long rates in peers.py were built
in Phase 1 -- this module keeps the rolling window consistent with that.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

SECONDS_PER_HOUR = 3600.0


@dataclass(frozen=True)
class RatioStatSpec:
    key: str
    numerator_fields: tuple[str, ...]
    denominator_field: str
    scale: float
    # Which small-sample noise model fits this stat, for
    # metrics/trend.py's rolling-window noise estimate: "poisson" for a
    # count of comparatively rare events (points, shots, hits+blocks,
    # goals against) over an exposure like TOI; "binomial" for a
    # hit-or-miss proportion (save percentage) over a number of
    # attempts. See metrics/trend.py's module docstring for why these
    # are different and need different formulas.
    noise_model: str = "poisson"


def sum_components(games: Sequence[dict[str, Any]], spec: RatioStatSpec) -> tuple[float, float]:
    """(sum of numerator fields, sum of denominator field) across
    `games`, with missing fields treated as zero contribution. The raw
    building block `ratio_of_sums` divides, and that
    `metrics/trend.py`'s noise estimators need directly (a Poisson/
    binomial standard error is computed from the raw counts, not from
    the already-divided rate).
    """
    numerator_sum = 0.0
    denominator_sum = 0.0
    for game in games:
        numerator_sum += sum(game.get(f) or 0 for f in spec.numerator_fields)
        denominator_sum += game.get(spec.denominator_field) or 0
    return numerator_sum, denominator_sum


def ratio_of_sums(games: Sequence[dict[str, Any]], spec: RatioStatSpec) -> float | None:
    """sum(numerator fields) / sum(denominator field) * scale, over `games`.

    None for an empty window, or if the summed denominator is zero or
    negative (e.g. a player with no recorded ice time in the window) --
    never divides by zero, and never silently reports a rate computed
    from nothing.
    """
    if not games:
        return None
    numerator_sum, denominator_sum = sum_components(games, spec)
    if denominator_sum <= 0:
        return None
    return round(numerator_sum / denominator_sum * spec.scale, 3)


def raw_sum(games: Sequence[dict[str, Any]], field: str) -> int | None:
    """Plain sum of one integer field across games, e.g. total takeaways
    over a window. None for an empty window, or if any game in the window
    is missing the field outright (a league/granularity gap, not a zero).
    """
    if not games:
        return None
    values = [game.get(field) for game in games]
    if any(v is None for v in values):
        return None
    return sum(values)


def giveaway_takeaway_diff_sum(games: Sequence[dict[str, Any]]) -> int | None:
    """Raw takeaways-minus-giveaways differential over a window. Not a
    rate (no ratio-of-sums here, there's no natural denominator) and
    never ranked -- see config/leagues.json's giveaway_takeaway_diff
    stat definition (rankable: false, scorer_dependent).
    """
    takeaways = raw_sum(games, "takeaways")
    giveaways = raw_sum(games, "giveaways")
    if takeaways is None or giveaways is None:
        return None
    return takeaways - giveaways


# Per-game field names here match the Phase 1 per-game schema exactly
# (data/schema/game_player_stats.schema.json skater_game_stat /
# goalie_game_stat) -- these specs operate directly on rows read from
# data/nhl/<team>/games/*.json.
SKATER_RATE_SPECS: dict[str, RatioStatSpec] = {
    "points_per_60": RatioStatSpec("points_per_60", ("points",), "toi_seconds", SECONDS_PER_HOUR),
    "shots_per_60": RatioStatSpec("shots_per_60", ("shots_on_goal",), "toi_seconds", SECONDS_PER_HOUR),
    # Two separately-ranked activity stats (owner-approved 2026-12-17
    # change), not one combined hits+blocks number -- "hits a lot" and
    # "blocks a lot" are different roles (a physical forward vs. a
    # shot-blocking defenseman) that a combined stat blurs together. See
    # config/leagues.json's caveats for each: hit counts are recorded by
    # an in-arena scorer and vary building to building; blocked-shot
    # counts partly reflect how much a player's own team spends
    # defending, not just his own willingness to block pucks.
    "hits_per_60": RatioStatSpec("hits_per_60", ("hits",), "toi_seconds", SECONDS_PER_HOUR),
    "blocked_shots_per_60": RatioStatSpec(
        "blocked_shots_per_60", ("blocked_shots",), "toi_seconds", SECONDS_PER_HOUR
    ),
    # Per-game counterparts (owner-approved 2026-12-17): same ratio-of-sums
    # machinery, same Poisson noise model, but GAMES as the exposure
    # instead of TOI seconds -- "how many of this event per game dressed,"
    # not "per minute played." `game_count` is not a field the raw
    # per-game schema carries; collect_player_game_rows annotates each
    # per-game row with `game_count: 1` specifically so this spec can sum
    # it like any other denominator field (sum of 1s over N games = N),
    # and metrics/career.py's per-season rows carry `game_count:
    # games_played` for the same reason (one row = one season there, not
    # one game). scale=1.0: a per-game rate needs no unit conversion, same
    # as save_pct's ratio below.
    "points_per_game": RatioStatSpec("points_per_game", ("points",), "game_count", 1.0),
    "shots_per_game": RatioStatSpec("shots_per_game", ("shots_on_goal",), "game_count", 1.0),
    "hits_per_game": RatioStatSpec("hits_per_game", ("hits",), "game_count", 1.0),
    "blocked_shots_per_game": RatioStatSpec(
        "blocked_shots_per_game", ("blocked_shots",), "game_count", 1.0
    ),
    # Added for PWHL (Phase B), which has no per-60 stats at all -- goals
    # and assists per game are tracked as their own separately-ranked
    # stats there (unlike NHL, which only breaks out points/shots/hits/
    # blocks per game). Harmless to define for every league: a league
    # whose config doesn't list these as stat_definitions simply never
    # reads them.
    "goals_per_game": RatioStatSpec("goals_per_game", ("goals",), "game_count", 1.0),
    "assists_per_game": RatioStatSpec("assists_per_game", ("assists",), "game_count", 1.0),
}

GOALIE_RATE_SPECS: dict[str, RatioStatSpec] = {
    # save_pct's "rate" is just saves/shots faced -- no time scaling, and
    # it's a hit-or-miss proportion (binomial), not a count of rare
    # events -- see RatioStatSpec.noise_model.
    "save_pct": RatioStatSpec(
        "save_pct", ("saves",), "shots_against", 1.0, noise_model="binomial"
    ),
    # GAA is already "goals per 60 minutes" by definition.
    "gaa": RatioStatSpec("gaa", ("goals_against",), "toi_seconds", SECONDS_PER_HOUR),
}

# Early-read shrinkage (metrics/shrinkage.py) needs a stat's raw
# numerator/denominator SUMS, not just its already-divided rate -- but
# the two places that number lives for RANKING (as opposed to the
# per-game trend window above) are both single SEASON-AGGREGATE rows,
# not a list of per-game dicts:
#
# - A skater/goalie's own season_value for ranking comes from the
#   league-wide peer table (peers.py -- "points"/"shots"/"toi_seconds"/
#   etc. as one already-summed season total per player, see
#   skater_season_peer.schema.json / goalie_season_peer.schema.json),
#   NOT from summing this team's own per-game files (that's the
#   DET-only `season_games`/season_with_team_value used for the trend
#   baseline above -- a different scope, see player_metrics.py's module
#   docstring "Two different seasons").
# - The position-pool PRIOR mean used as the shrinkage target is a mean
#   *across* peer rows, each already a season aggregate.
#
# These specs mirror SKATER_RATE_SPECS/GOALIE_RATE_SPECS exactly (same
# keys, same scale, same noise_model) but name the PEER ROW's own field
# names (e.g. "shots", not "shots_on_goal"; "games_played", not
# "game_count") instead of the per-game schema's. `sum_components`
# (and therefore `rates.sum_components`/metrics/shrinkage.py) is reused
# unchanged by calling it with a one-item list containing just the peer
# row -- summing a single season-aggregate dict's own fields returns
# exactly that row's own totals, the same function working on a
# "window" of one season instead of N games.
PEER_RATE_SPECS: dict[str, RatioStatSpec] = {
    "points_per_60": RatioStatSpec("points_per_60", ("points",), "toi_seconds", SECONDS_PER_HOUR),
    "shots_per_60": RatioStatSpec("shots_per_60", ("shots",), "toi_seconds", SECONDS_PER_HOUR),
    "hits_per_60": RatioStatSpec("hits_per_60", ("hits",), "toi_seconds", SECONDS_PER_HOUR),
    "blocked_shots_per_60": RatioStatSpec(
        "blocked_shots_per_60", ("blocked_shots",), "toi_seconds", SECONDS_PER_HOUR
    ),
    "points_per_game": RatioStatSpec("points_per_game", ("points",), "games_played", 1.0),
    "shots_per_game": RatioStatSpec("shots_per_game", ("shots",), "games_played", 1.0),
    "hits_per_game": RatioStatSpec("hits_per_game", ("hits",), "games_played", 1.0),
    "blocked_shots_per_game": RatioStatSpec(
        "blocked_shots_per_game", ("blocked_shots",), "games_played", 1.0
    ),
    "goals_per_game": RatioStatSpec("goals_per_game", ("goals",), "games_played", 1.0),
    "assists_per_game": RatioStatSpec("assists_per_game", ("assists",), "games_played", 1.0),
}

GOALIE_PEER_RATE_SPECS: dict[str, RatioStatSpec] = {
    "save_pct": RatioStatSpec(
        "save_pct", ("saves",), "shots_against", 1.0, noise_model="binomial"
    ),
    "gaa": RatioStatSpec("gaa", ("goals_against",), "toi_seconds", SECONDS_PER_HOUR),
}
