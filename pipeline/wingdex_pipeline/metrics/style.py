"""Style archetypes: a plain-language read of WHAT KIND of game a skater
plays, not how good he is at it -- never a quality judgment. See
config/labels.json's descriptions and docs/METRICS.md's "Style archetypes"
section for why, and why the same principle already applies to the raw
hits_per_60/blocked_shots_per_60 stats this reads (an activity
indicator, not a quality ranking -- see config/leagues.json's caveats on
those two stats).

**Two separate reads, not one.** `build_skater_style` returns both a
`season` archetype (this season's all-team totals, the same scope the
season percentile/ranking already uses) and a `last10` archetype (the
rolling window, ranked against the SAME season-long position pool --
there is no separate last-10 league-wide pool, same simplification
metrics/form.py makes and documents).

**Four axes, each a percentile (0-100) within the player's position
pool** (owner-approved 2026-12-17 change -- previously `offense` was an
average of two stats; now it's points_per_60 alone, with shots_per_60
broken out as its own axis so a high-volume/low-results profile is
visible instead of averaged away):
- `offense`: the points_per_60 percentile.
- `shots`: the shots_per_60 percentile.
- `hits`: the hits_per_60 percentile.
- `blocks`: the blocked_shots_per_60 percentile.

All four read stats that are already first-class ranked stats elsewhere
in the player document -- style introduces no new rate computation for
these, only a second percentile lookup for the rolling (last10) read.
Takeaways/giveaways are deliberately never used (scorer-dependent, not
comparable across arenas -- see docs/METRICS.md).

**Two more inputs, used only for the ordering logic below, not
exposed as a fifth "axis" (the owner asked for exactly four axis bars):**
- `toi_percentile`: this player's TOI-per-game, ranked against his
  position's TOI-per-game distribution -- "does he play regular minutes,
  or a limited/part-time role." Season: `toi_seconds / games_played`
  from the league-wide peer table. Last10: `window TOI / rolling games
  count`, ranked against the SAME season-long TOI-per-game pool (same
  simplification as the four axes above).
- `relative_plus_minus_per_60` (LAST10 ONLY): this player's own
  plus/minus per 60 over his rolling window, MINUS his own TEAMMATES'
  (every other DET skater who played in those same games, pooled by
  ratio-of-sums, never averaged-of-rates -- see metrics/rates.py's core
  rule) plus/minus per 60 over that identical set of games. Comparing
  against teammates over the EXACT SAME games controls for how the team
  as a whole did over that stretch, isolating whether this player's
  on-ice results were worse than his own team's during it. Never
  computed at the season scope -- the owner scoped this to last10 only.

**The nine-archetype rule, in priority order (first match wins).
LOCKED 2026-12-17** for every threshold except one (see the owner's
review notes -- checked against a real live pull: the full real
league-wide skater peer table, 828 skaters, and all of DET's real
finished games this season):

1. `offensive_menace` -- offense >= STYLE_HIGH_PERCENTILE_THRESHOLD.
2. `defense_first` -- (offense didn't qualify) blocks >= STYLE_HIGH_PERCENTILE_THRESHOLD.
3. `just_punching_things` -- (neither above qualified) hits >= STYLE_HIGH_PERCENTILE_THRESHOLD.
4. `offensive_black_hole` -- (no single axis cleared the high bar) shots
   >= STYLE_HIGH_PERCENTILE_THRESHOLD AND offense <= STYLE_UNDER_THE_RADAR_CEILING
   -- shoots a lot, scores little.
5. `offensive_minded` -- offense >= STYLE_MODERATE_PERCENTILE_THRESHOLD
   (leans offensive without clearing the full "menace" bar, and isn't a
   black hole).
6. Low-activity branch -- offense, shots, hits, AND blocks all <=
   STYLE_UNDER_THE_RADAR_CEILING:
   a. `defensive_black_hole` (LAST10 ONLY) -- regular TOI (toi_percentile
      >= REGULAR_TOI_PERCENTILE_FLOOR) AND relative_plus_minus_per_60 <=
      DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING. The SAME
      low-activity profile with a neutral or positive relative
      plus/minus is `cardio_merchant` instead -- a milder read, not a
      black hole.
   b. `cardio_merchant` -- regular TOI, otherwise (season scope always
      lands here instead of 6a, since there is no season-scope black
      hole check).
   c. `under_the_radar` -- NOT regular TOI (a limited/part-time role,
      not just a quiet one).
7. `balanced_presence` -- everything else (no axis stands out high or
   low, and activity isn't uniformly low either).

`"Defense first"` is the one and only label for a shot-blocking-heavy
profile -- a near-synonym "Defensive minded" was considered and
rejected on purpose, to avoid two labels for the same thing.
`"Defensive pylon"` (a genuinely weak defensive player, not just a quiet
one) is NOT implemented -- it would need on-ice/shift data this pipeline
doesn't have; see docs/ROADMAP.md.

**One threshold remains PROVISIONAL, not locked:**
`DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING`. The real DET pull
only produced two real examples of this archetype firing all season
(one player, two of his real last-10 windows) -- real, so the mechanism
isn't dead on arrival, but one team's roster is too small a sample to
trust -1.0 goals/60 with any confidence. Do not treat this one constant
as final; it needs a check against other teams' real data before public
launch, which has NOT been done (no further live pulls were made after
the initial 2026-12-17 budget). See config/labels.json's
`defensive_black_hole` description, which says the same thing in the
site-facing text.

Goalies never get a style read (these axes are skater-specific) --
`build_goalie_style` always returns `not_applicable` for both windows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.labels_config import style_label
from wingdex_pipeline.metrics.form import MIN_FORM_WINDOW_TOI_SECONDS
from wingdex_pipeline.metrics.percentiles import percentile_rank
from wingdex_pipeline.metrics.rates import SKATER_RATE_SPECS, ratio_of_sums
from wingdex_pipeline.metrics.trend import ROLLING_WINDOW_GAMES

# LOCKED 2026-12-17 (owner-approved, checked against a real live pull --
# see the module docstring): the high/low percentile bars every other
# archetype uses.
STYLE_HIGH_PERCENTILE_THRESHOLD = 70
STYLE_UNDER_THE_RADAR_CEILING = 40
# LOCKED 2026-12-17. "Leans offensive" without clearing the full
# offensive_menace bar, and without being a shots-without-results
# offensive_black_hole.
STYLE_MODERATE_PERCENTILE_THRESHOLD = 55
# LOCKED 2026-12-17. "Regular" ice time, for distinguishing
# cardio_merchant/defensive_black_hole (plays normal minutes, just quiet
# box score / bad on-ice results) from under_the_radar (a limited,
# part-time role).
REGULAR_TOI_PERCENTILE_FLOOR = 40
# STILL PROVISIONAL -- NOT locked (owner-approved 2026-12-17: keep this
# one open pending a check against other teams' real data before public
# launch; do not treat it as final). Goals/60, relative to teammates
# over the identical games -- how far below his own team's on-ice
# results he has to be, over a last-10 window, to be called a defensive
# black hole rather than a cardio merchant. A raw, interpretable rate
# (not a percentile, since there's no natural "pool" for a team-relative
# number) -- see docs/METRICS.md for why +/- is noisy and team-dependent in
# the first place, and why one team's real data (two real firings all
# season) wasn't enough to validate this number with confidence.
DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING = -1.0

# Last-10 style reuses form's window-TOI floor (6000s) -- both are
# "does this last-10 window represent enough real ice time to trust a
# read off it at all" checks, and there's no reason for style to use a
# different bar than form does for the same question.
MIN_STYLE_WINDOW_TOI_SECONDS = MIN_FORM_WINDOW_TOI_SECONDS

ARCHETYPE_OFFENSIVE_MENACE = "offensive_menace"
ARCHETYPE_DEFENSE_FIRST = "defense_first"
ARCHETYPE_JUST_PUNCHING_THINGS = "just_punching_things"
ARCHETYPE_OFFENSIVE_BLACK_HOLE = "offensive_black_hole"
ARCHETYPE_OFFENSIVE_MINDED = "offensive_minded"
ARCHETYPE_CARDIO_MERCHANT = "cardio_merchant"
ARCHETYPE_DEFENSIVE_BLACK_HOLE = "defensive_black_hole"
ARCHETYPE_UNDER_THE_RADAR = "under_the_radar"
ARCHETYPE_BALANCED_PRESENCE = "balanced_presence"

STYLE_SEASON_ARCHETYPES = frozenset(
    {
        ARCHETYPE_OFFENSIVE_MENACE,
        ARCHETYPE_DEFENSE_FIRST,
        ARCHETYPE_JUST_PUNCHING_THINGS,
        ARCHETYPE_OFFENSIVE_BLACK_HOLE,
        ARCHETYPE_OFFENSIVE_MINDED,
        ARCHETYPE_CARDIO_MERCHANT,
        ARCHETYPE_UNDER_THE_RADAR,
        ARCHETYPE_BALANCED_PRESENCE,
    }
)
# last10 can be any season archetype PLUS defensive_black_hole.
STYLE_LAST10_ARCHETYPES = STYLE_SEASON_ARCHETYPES | {ARCHETYPE_DEFENSIVE_BLACK_HOLE}

StyleStatus = str
# "ok" | "limited_sample" | "insufficient_games" | "insufficient_window_toi"
# | "no_data" | "not_applicable"

PLUS_MINUS_SPEC_NUMERATOR_FIELD = "plus_minus"


@dataclass(frozen=True)
class StyleAxes:
    offense: float | None
    shots: float | None
    hits: float | None
    blocks: float | None


_NOT_APPLICABLE_AXES = StyleAxes(None, None, None, None)


def _percentile_or_none(value: float | None, pool: list[float]) -> float | None:
    # All four axis stats are higher_is_better (points/shots/hits/blocks
    # per config/leagues.json), so no direction flip is ever needed here,
    # unlike player_metrics.py's season percentile for a lower-is-better
    # stat like GAA.
    if value is None or not pool:
        return None
    return percentile_rank(value, pool)


def classify_archetype(
    axes: StyleAxes,
    *,
    regular_toi: bool | None,
    relative_plus_minus_per_60: float | None,
) -> str | None:
    """Pure rule cascade over already-computed percentile axes -- see
    the module docstring for the full reasoning and priority order.
    `relative_plus_minus_per_60` is None for the season scope (never
    computed there) or when last10 data isn't available -- either way,
    the defensive_black_hole branch simply can't fire and the low-activity
    population falls through to cardio_merchant/under_the_radar based on
    `regular_toi` alone. `regular_toi=None` (couldn't be computed) is
    treated as NOT regular, the more conservative default.
    """
    if axes.offense is None or axes.shots is None or axes.hits is None or axes.blocks is None:
        return None

    if axes.offense >= STYLE_HIGH_PERCENTILE_THRESHOLD:
        return ARCHETYPE_OFFENSIVE_MENACE
    if axes.blocks >= STYLE_HIGH_PERCENTILE_THRESHOLD:
        return ARCHETYPE_DEFENSE_FIRST
    if axes.hits >= STYLE_HIGH_PERCENTILE_THRESHOLD:
        return ARCHETYPE_JUST_PUNCHING_THINGS
    if axes.shots >= STYLE_HIGH_PERCENTILE_THRESHOLD and axes.offense <= STYLE_UNDER_THE_RADAR_CEILING:
        return ARCHETYPE_OFFENSIVE_BLACK_HOLE
    if axes.offense >= STYLE_MODERATE_PERCENTILE_THRESHOLD:
        return ARCHETYPE_OFFENSIVE_MINDED

    all_low = (
        axes.offense <= STYLE_UNDER_THE_RADAR_CEILING
        and axes.shots <= STYLE_UNDER_THE_RADAR_CEILING
        and axes.hits <= STYLE_UNDER_THE_RADAR_CEILING
        and axes.blocks <= STYLE_UNDER_THE_RADAR_CEILING
    )
    if all_low:
        if regular_toi:
            if (
                relative_plus_minus_per_60 is not None
                and relative_plus_minus_per_60 <= DEFENSIVE_BLACK_HOLE_RELATIVE_PLUS_MINUS_CEILING
            ):
                return ARCHETYPE_DEFENSIVE_BLACK_HOLE
            return ARCHETYPE_CARDIO_MERCHANT
        return ARCHETYPE_UNDER_THE_RADAR

    return ARCHETYPE_BALANCED_PRESENCE


def _style_entry(
    status: StyleStatus,
    archetype: str | None,
    axes: StyleAxes,
    *,
    toi_percentile: float | None,
    relative_plus_minus_per_60: float | None,
    labels_config: dict[str, Any],
) -> dict:
    return {
        "status": status,
        "archetype": archetype,
        "label": style_label(archetype, labels_config),
        "axes": {"offense": axes.offense, "shots": axes.shots, "hits": axes.hits, "blocks": axes.blocks},
        "toi_percentile": toi_percentile,
        "relative_plus_minus_per_60": relative_plus_minus_per_60,
    }


def _team_relative_plus_minus_per_60(
    player_id: int,
    rolling_games: list[dict[str, Any]],
    game_docs_by_id: dict[int, dict[str, Any]],
) -> float | None:
    """This player's own plus/minus per 60 over `rolling_games`, minus
    every OTHER DET skater's pooled (ratio-of-sums, never
    averaged-of-rates) plus/minus per 60 over the identical set of
    games. None if either side has no ice time to divide by, or if a
    needed game document isn't available (e.g. a boxscore that was
    never ingested).
    """
    game_ids = {g["game_id"] for g in rolling_games if g.get("game_id") is not None}
    if not game_ids:
        return None

    player_pm = sum(g.get("plus_minus") or 0 for g in rolling_games)
    player_toi = sum(g.get("toi_seconds") or 0 for g in rolling_games)

    teammate_pm = 0
    teammate_toi = 0
    for game_id in game_ids:
        doc = game_docs_by_id.get(game_id)
        if doc is None:
            continue
        for row in doc.get("skaters", []):
            if row.get("player_id") == player_id:
                continue
            teammate_pm += row.get("plus_minus") or 0
            teammate_toi += row.get("toi_seconds") or 0

    if player_toi <= 0 or teammate_toi <= 0:
        return None

    player_rate = player_pm / player_toi * 3600.0
    teammate_rate = teammate_pm / teammate_toi * 3600.0
    return round(player_rate - teammate_rate, 3)


def build_skater_style(
    *,
    peer_row: dict[str, Any],
    pools: dict[str, list[float]],
    rolling_games: list[dict[str, Any]],
    meets_min_sample: bool,
    player_id: int,
    game_docs_by_id: dict[int, dict[str, Any]],
    labels_config: dict[str, Any],
) -> dict[str, dict]:
    """{"season": style_entry, "last10": style_entry} for one skater.

    `peer_row` must carry points_per_60/shots_per_60/hits_per_60/
    blocked_shots_per_60/toi_seconds/games_played (every skater peer row
    does -- see models.SkaterSeasonPeer). `pools` must carry the four
    rate-stat keys PLUS `"toi_per_game"` -- the same `forward_pools`/
    `defense_pools` dicts player_metrics.py already builds for season
    ranking, with one extra derived pool added for the TOI-per-game
    check (see player_metrics.py's `_with_toi_per_game`).
    """
    season_axes = StyleAxes(
        offense=_percentile_or_none(peer_row.get("points_per_60"), pools.get("points_per_60", [])),
        shots=_percentile_or_none(peer_row.get("shots_per_60"), pools.get("shots_per_60", [])),
        hits=_percentile_or_none(peer_row.get("hits_per_60"), pools.get("hits_per_60", [])),
        blocks=_percentile_or_none(
            peer_row.get("blocked_shots_per_60"), pools.get("blocked_shots_per_60", [])
        ),
    )
    season_games_played = peer_row.get("games_played") or 0
    season_toi_per_game = (
        peer_row["toi_seconds"] / season_games_played if season_games_played > 0 else None
    )
    season_toi_percentile = _percentile_or_none(season_toi_per_game, pools.get("toi_per_game", []))
    season_regular_toi = (
        season_toi_percentile is not None and season_toi_percentile >= REGULAR_TOI_PERCENTILE_FLOOR
    )

    if not meets_min_sample:
        season_status: StyleStatus = "limited_sample"
    elif None in (season_axes.offense, season_axes.shots, season_axes.hits, season_axes.blocks):
        season_status = "no_data"
    else:
        season_status = "ok"
    season_archetype = (
        classify_archetype(season_axes, regular_toi=season_regular_toi, relative_plus_minus_per_60=None)
        if season_status == "ok"
        else None
    )

    points_rolling = ratio_of_sums(rolling_games, SKATER_RATE_SPECS["points_per_60"])
    shots_rolling = ratio_of_sums(rolling_games, SKATER_RATE_SPECS["shots_per_60"])
    hits_rolling = ratio_of_sums(rolling_games, SKATER_RATE_SPECS["hits_per_60"])
    blocks_rolling = ratio_of_sums(rolling_games, SKATER_RATE_SPECS["blocked_shots_per_60"])
    last10_axes = StyleAxes(
        offense=_percentile_or_none(points_rolling, pools.get("points_per_60", [])),
        shots=_percentile_or_none(shots_rolling, pools.get("shots_per_60", [])),
        hits=_percentile_or_none(hits_rolling, pools.get("hits_per_60", [])),
        blocks=_percentile_or_none(blocks_rolling, pools.get("blocked_shots_per_60", [])),
    )
    window_toi_seconds = sum(g.get("toi_seconds") or 0 for g in rolling_games)
    rolling_games_count = len(rolling_games)
    last10_toi_per_game = (
        window_toi_seconds / rolling_games_count if rolling_games_count > 0 else None
    )
    last10_toi_percentile = _percentile_or_none(last10_toi_per_game, pools.get("toi_per_game", []))
    last10_regular_toi = (
        last10_toi_percentile is not None and last10_toi_percentile >= REGULAR_TOI_PERCENTILE_FLOOR
    )

    if rolling_games_count < ROLLING_WINDOW_GAMES:
        last10_status: StyleStatus = "insufficient_games"
    elif window_toi_seconds < MIN_STYLE_WINDOW_TOI_SECONDS:
        last10_status = "insufficient_window_toi"
    elif None in (last10_axes.offense, last10_axes.shots, last10_axes.hits, last10_axes.blocks):
        last10_status = "no_data"
    else:
        last10_status = "ok"

    relative_plus_minus = (
        _team_relative_plus_minus_per_60(player_id, rolling_games, game_docs_by_id)
        if last10_status == "ok"
        else None
    )
    last10_archetype = (
        classify_archetype(
            last10_axes,
            regular_toi=last10_regular_toi,
            relative_plus_minus_per_60=relative_plus_minus,
        )
        if last10_status == "ok"
        else None
    )

    return {
        "season": _style_entry(
            season_status,
            season_archetype,
            season_axes,
            toi_percentile=season_toi_percentile,
            relative_plus_minus_per_60=None,
            labels_config=labels_config,
        ),
        "last10": _style_entry(
            last10_status,
            last10_archetype,
            last10_axes,
            toi_percentile=last10_toi_percentile,
            relative_plus_minus_per_60=relative_plus_minus,
            labels_config=labels_config,
        ),
    }


def not_applicable_style(labels_config: dict[str, Any]) -> dict[str, dict]:
    """Goalies (and any future non-skater role) never get a style read
    -- these axes are skater-specific by construction."""
    entry = _style_entry(
        "not_applicable",
        None,
        _NOT_APPLICABLE_AXES,
        toi_percentile=None,
        relative_plus_minus_per_60=None,
        labels_config=labels_config,
    )
    return {"season": entry, "last10": entry}


def not_available_for_league_style(labels_config: dict[str, Any]) -> dict[str, dict]:
    """A skater in a league whose `capabilities.style` is False never
    gets a style read -- no current league (Phase C gave PWHL real
    per-game skater TOI, and with it style=True) -- distinct from
    `not_applicable_style` (a goalie never gets one, period, in ANY
    league): this is "not available for this league yet," an honest,
    explicit status rather than a silently missing section or a generic
    `no_data` that would look like an accidental gap. See
    config/leagues.json's per-league capabilities.
    """
    entry = _style_entry(
        "not_available_for_league",
        None,
        _NOT_APPLICABLE_AXES,
        toi_percentile=None,
        relative_plus_minus_per_60=None,
        labels_config=labels_config,
    )
    return {"season": entry, "last10": entry}
