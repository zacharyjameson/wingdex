"""Team lines and per-player deployment blocks, built by aggregating
real per-game shift documents (metrics/deployment.py's per-game
primitives) across however many games actually have shift data for a
team -- never assumed to be every game the team has played.

**Honesty contract (own this explicitly everywhere a result crosses
into a document the site reads):** the NHL shift-chart API has real,
scattered coverage gaps, and its HTML-report fallback is confirmed
dead (docs/DATA-SOURCES.md 1.10.5) -- a real NHL team can easily have
shift data for well under half its games this season. Every function
here takes an explicit list of games that already have shift data,
never "every game played." `TeamLinesResult`/`PlayerDeploymentBlock`
both carry `games_with_shift_data`/`games_played` so a caller can
render "based on N of M games with shift data" instead of implying
full-season coverage, and `through_date` (the most recent included
game's date) so nothing is presented as "tonight's lines" when the
real data lags by weeks. This module never fills a gap by
interpolating, weighting toward, or assuming a missing game looked
like the ones that do have data -- a game with no shift document is
simply not in the sum, for anyone.

Smoothing (metrics/deployment.py's `smooth_strength_segments`) is
applied once PER GAME, before anything is aggregated across games --
never smoothed across a game boundary, since a line change between two
different games has no meaning to debounce.

**"Last N games" means the last N games WITH shift data, not an
all-or-nothing check against the full schedule** (fixed 2026-12-23 --
see `compute_team_lines_and_deployment`'s own docstring for the real
bug this replaced: requiring the team's actual last N games by
schedule to ALL have shift data, which NHL's scattered coverage gaps
made almost never true). Every scope (season and last_n alike) now
carries its own `since_date`/`through_date` -- the real first/last
game dates actually used -- and the document's top-level
`latest_game_date` is the team's most recently PLAYED game regardless
of shift coverage, so the site can say plainly when even the most
recent available window still runs behind the team's real schedule.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

from wingdex_pipeline.io_paths import games_dir, shifts_dir, shifts_file_path
from wingdex_pipeline.league_config import window_games as league_window_games
from wingdex_pipeline.metrics.deployment import (
    MIN_5V5_TOI_SECONDS_FOR_LINE_ELIGIBILITY,
    StrengthState,
    all_strength_segments,
    best_pk_partner,
    cluster_into_units,
    filter_overlap_to_group,
    own_strength_seconds,
    pairwise_overlap_by_state,
    shift_count_and_total,
    smooth_strength_segments,
    top_linemates,
)
from wingdex_pipeline.models import ShiftInterval

FORWARD_LINE_SIZE = 3
MAX_FORWARD_LINES = 4
DEFENSE_PAIR_SIZE = 2
MAX_DEFENSE_PAIRS = 3

# A full PWHL/NHL power-play unit is usually 5 skaters (a mix of
# forwards and D, not separated by position the way 5v5 lines are --
# PP formations routinely use 4F+1D or 3F+2D), so PP units are
# clustered from one combined pool, not a forward/defense split.
PP_UNIT_SIZE = 5
MAX_PP_UNITS = 2
# A lower bar than the 5v5 line-eligibility floor on purpose: a real PP
# unit's own top player can log well under 10 minutes of PP time across
# even a full season (PP time itself is scarce), so reusing the 5v5
# floor here would exclude every real PP regular. A full minute of
# real PP ice time is "enough to have a real teammate," not a
# statistically rigorous floor -- same spirit as deployment.py's own
# documented floors, not a claim of rigor beyond that.
MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY = 60

# How many same-position-group teammates to show per player (linemates
# bug fix, 2026-12-23): the site shows this as "Linemates" (forwards,
# top 2 other forwards) or "D partner" (defensemen, top partner + any
# secondary pairing) -- 2 for either position group, never 3, per the
# owner's own copy for this feature.
TOP_LINEMATES_LIMIT = 2

# Deployment-card new-insights task (2026-12-23): how far a player's
# own average shift length must differ from his position group's own
# (pooled total-seconds/total-shifts) average, THIS scope, before it
# earns a "longer"/"shorter" label instead of "typical" -- PROPOSED,
# not owner-locked against real data, same status as several other
# not-yet-validated constants in this codebase.
SHIFT_LENGTH_LABEL_THRESHOLD_SECONDS = 5.0


def shift_interval_from_dict(d: dict[str, Any]) -> ShiftInterval:
    """Reconstructs a `ShiftInterval` from the plain dict a
    `GameShiftsDocument` was serialized to on disk -- the inverse of
    `ShiftInterval.to_dict()`.
    """
    return ShiftInterval(
        game_id=d["game_id"],
        period=d["period"],
        team=d["team"],
        is_tracked_team=d["is_tracked_team"],
        player_id=d["player_id"],
        jersey_number=d["jersey_number"],
        start_seconds=d["start_seconds"],
        end_seconds=d["end_seconds"],
        duration_seconds=d["duration_seconds"],
    )


@dataclass(frozen=True)
class AggregatedDeployment:
    """One scope's (season-to-date, or a last-N window) worth of
    deployment data, summed across every game passed in.
    """

    own_seconds: dict[int, dict[StrengthState, int]]
    overlap_5v5: dict[frozenset[int], int]
    overlap_pp: dict[frozenset[int], int]
    overlap_pk: dict[frozenset[int], int]
    shift_counts: dict[int, tuple[int, int]]  # player_id -> (shift_count, total_seconds)
    games_included: int
    game_ids_included: list[int]


def aggregate_games(
    games: list[list[dict[str, Any]]],
    *,
    min_strength_segment_seconds: int,
    position_group_by_player_game: dict[tuple[int, int], str] | None = None,
    group_filter: str | None = None,
) -> AggregatedDeployment:
    """`games` is a list of already-loaded `GameShiftsDocument.shifts`
    lists (plain dicts, as read from disk) -- one entry per game to
    include in this aggregate. Only the TRACKED team's own players are
    tallied individually; the opponent's shifts still feed the
    strength-state sweep (via `all_strength_segments`, which uses
    both sides) but are discarded afterward -- this module never
    computes an opponent's own linemates (see deployment.py's module
    docstring).

    **Position-group filtering (Borgiel bug fix, 2026-12-23):** when
    `group_filter` is given (with `position_group_by_player_game`,
    keyed `(game_id, player_id) -> "forward"|"defense"|"goalie"`), a
    player only enters this aggregate's `own_seconds`/overlap tallies
    for a given game if THAT GAME's own recorded position group matches
    `group_filter` -- never a season-wide/last-write-wins label applied
    blindly to every game. Strength-state reconstruction
    (`all_strength_segments`) still runs on the FULL unfiltered shift
    list first (it needs every skater, both teams, to count who's
    really on the ice), so the segments themselves are always real;
    only the question "which players' own TOI/overlap count toward
    THIS pool" is filtered, and only after that reconstruction. This is
    the fix for a real, observed bug: Casey Borgiel (PWHL, DET) is
    listed as a defenseman (RD) in two games but was used as a forward
    (RW) in a third -- the old code picked ONE position label for her
    entire season (whichever game's `skaters[]` entry the loop visited
    last) and then summed ALL her games' ice time into that one pool,
    so her two real D-games' ice time got misattributed into the
    forward pool (or vice versa), producing a defenseman inside a
    rendered forward line. Filtering per game means each of her games
    contributes to the pool it actually belongs to; see
    `compute_team_lines_and_deployment`'s docstring for how the
    season-long position label shown next to her name is decided
    separately (by majority vote across her own games, not by this
    filter).
    """
    own_seconds: dict[int, dict[str, int]] = {}
    overlap_5v5: dict[frozenset[int], int] = {}
    overlap_pp: dict[frozenset[int], int] = {}
    overlap_pk: dict[frozenset[int], int] = {}
    shift_counts: dict[int, list[int]] = {}
    game_ids: list[int] = []

    for raw_shifts in games:
        shifts = [shift_interval_from_dict(s) for s in raw_shifts]
        if not shifts:
            continue
        game_ids.append(shifts[0].game_id)
        segments = smooth_strength_segments(
            all_strength_segments(shifts), min_segment_seconds=min_strength_segment_seconds
        )
        tracked_ids = sorted({s.player_id for s in shifts if s.is_tracked_team and s.player_id is not None})
        if group_filter is not None:
            game_id = shifts[0].game_id
            tracked_ids = [
                pid
                for pid in tracked_ids
                if position_group_by_player_game is not None
                and position_group_by_player_game.get((game_id, pid)) == group_filter
            ]
        for pid in tracked_ids:
            own = own_strength_seconds(shifts, segments, player_id=pid)
            bucket = own_seconds.setdefault(pid, {"ev": 0, "pp": 0, "pk": 0})
            for state in ("ev", "pp", "pk"):
                bucket[state] += own[state]
            count, total = shift_count_and_total(shifts, player_id=pid)
            counts = shift_counts.setdefault(pid, [0, 0])
            counts[0] += count
            counts[1] += total

        for i, a in enumerate(tracked_ids):
            for b in tracked_ids[i + 1 :]:
                overlap = pairwise_overlap_by_state(shifts, segments, player_a=a, player_b=b)
                key = frozenset((a, b))
                if overlap["ev"]:
                    overlap_5v5[key] = overlap_5v5.get(key, 0) + overlap["ev"]
                if overlap["pp"]:
                    overlap_pp[key] = overlap_pp.get(key, 0) + overlap["pp"]
                if overlap["pk"]:
                    overlap_pk[key] = overlap_pk.get(key, 0) + overlap["pk"]

    return AggregatedDeployment(
        own_seconds=own_seconds,
        overlap_5v5=overlap_5v5,
        overlap_pp=overlap_pp,
        overlap_pk=overlap_pk,
        shift_counts={pid: (c[0], c[1]) for pid, c in shift_counts.items()},
        games_included=len(game_ids),
        game_ids_included=game_ids,
    )


@dataclass(frozen=True)
class TeamLines:
    forward_lines: list[list[int]]  # index 0 = L1, highest 5v5 TOI
    defense_pairs: list[list[int]]  # index 0 = D1
    pp_units: list[list[int]]  # index 0 = PP1


def build_team_lines(
    forward_aggregated: AggregatedDeployment,
    defense_aggregated: AggregatedDeployment,
    pp_aggregated: AggregatedDeployment,
) -> TeamLines:
    """Cluster forwards into trios and defense into pairs from 5v5
    overlap (`cluster_into_units`'s own docstring has the full,
    deterministic algorithm and tie rules); PP units from PP overlap,
    one combined pool. Never clusters from PK overlap into a "line" --
    PK deployment is reported per-player as a single best partner
    (`best_pk_partner`), not a unit, since most teams roll PK skaters
    in overlapping pairs/trios far less rigidly than 5v5 lines or a PP
    unit.

    **Three separate aggregates, not one (Borgiel bug fix, 2026-12-23):**
    `forward_aggregated`/`defense_aggregated` must already be built via
    `aggregate_games`'s own `group_filter="forward"`/`"defense"` (each
    game's own real position group decides eligibility per game, not a
    single season-wide label) -- see that function's docstring for the
    real bug this replaced. `pp_aggregated` is the plain, unfiltered
    aggregate (PP units are deliberately a mixed forward/defense pool,
    same as before). A caller building all three from the SAME games
    with no position mixing at all (e.g. a synthetic all-forward test
    fixture) can just pass the same unfiltered aggregate for all three
    arguments -- filtering with a uniform position group is a no-op.
    """
    forwards_toi = {
        pid: seconds["ev"]
        for pid, seconds in forward_aggregated.own_seconds.items()
        if seconds["ev"] >= MIN_5V5_TOI_SECONDS_FOR_LINE_ELIGIBILITY
    }
    defense_toi = {
        pid: seconds["ev"]
        for pid, seconds in defense_aggregated.own_seconds.items()
        if seconds["ev"] >= MIN_5V5_TOI_SECONDS_FOR_LINE_ELIGIBILITY
    }
    pp_toi = {
        pid: seconds["pp"]
        for pid, seconds in pp_aggregated.own_seconds.items()
        if seconds["pp"] >= MIN_PP_TOI_SECONDS_FOR_UNIT_ELIGIBILITY
    }

    forward_lines = cluster_into_units(
        forward_aggregated.overlap_5v5, forwards_toi, unit_size=FORWARD_LINE_SIZE, max_units=MAX_FORWARD_LINES
    )
    defense_pairs = cluster_into_units(
        defense_aggregated.overlap_5v5, defense_toi, unit_size=DEFENSE_PAIR_SIZE, max_units=MAX_DEFENSE_PAIRS
    )
    pp_units = cluster_into_units(
        pp_aggregated.overlap_pp, pp_toi, unit_size=PP_UNIT_SIZE, max_units=MAX_PP_UNITS
    )
    return TeamLines(forward_lines=forward_lines, defense_pairs=defense_pairs, pp_units=pp_units)


def _role_label(player_id: int, lines: TeamLines) -> str | None:
    for i, line in enumerate(lines.forward_lines):
        if player_id in line:
            return f"L{i + 1}"
    for i, pair in enumerate(lines.defense_pairs):
        if player_id in pair:
            return f"D{i + 1}"
    return None


def _pp_unit_index(player_id: int, lines: TeamLines) -> int | None:
    for i, unit in enumerate(lines.pp_units):
        if player_id in unit:
            return i + 1
    return None


def build_player_deployment_block(
    player_id: int,
    aggregated: AggregatedDeployment,
    lines: TeamLines,
    *,
    position_group_by_player: dict[int, str],
) -> dict[str, Any] | None:
    """One player's deployment block for this scope, or None if this
    player has no own shift data in this scope at all (never a
    zero-filled block pretending to be real).

    **Linemates/PK partner are position-group-scoped** (bug fix,
    2026-12-23, see `filter_overlap_to_group`'s docstring for the real
    bug this replaced): a forward's `top_linemates_5v5` only ever
    contains other forwards, a defenseman's only other defensemen, even
    though `aggregated.overlap_5v5`/`overlap_pk` themselves carry every
    tracked pair regardless of position (PP units deliberately stay
    unfiltered -- `aggregated.overlap_pp`/`lines.pp_units` are never
    touched here, since a real PP unit is a legitimate forward/
    defenseman mix).
    """
    own = aggregated.own_seconds.get(player_id)
    if own is None:
        return None
    total_toi = own["ev"] + own["pp"] + own["pk"]
    shift_count, shift_total_seconds = aggregated.shift_counts.get(player_id, (0, 0))
    games = aggregated.games_included

    own_group_5v5 = filter_overlap_to_group(
        aggregated.overlap_5v5, position_group_by_player, player_id=player_id
    )
    own_group_pk = filter_overlap_to_group(
        aggregated.overlap_pk, position_group_by_player, player_id=player_id
    )
    linemates_5v5 = top_linemates(
        own_group_5v5, player_id=player_id, own_toi_seconds=own["ev"], limit=TOP_LINEMATES_LIMIT
    )
    pk_partner = best_pk_partner(own_group_pk, player_id=player_id)

    return {
        "role": _role_label(player_id, lines),
        "pp_unit": _pp_unit_index(player_id, lines),
        "pk_partner": pk_partner,
        "top_linemates_5v5": linemates_5v5,
        "toi_ev_seconds": own["ev"],
        "toi_pp_seconds": own["pp"],
        "toi_pk_seconds": own["pk"],
        "toi_total_seconds": total_toi,
        "shifts": shift_count,
        "avg_shift_seconds": (shift_total_seconds / shift_count) if shift_count else None,
        "shifts_per_game": (shift_count / games) if games else None,
        "games_with_shift_data": games,
        "game_ids_with_shift_data": aggregated.game_ids_included,
        "special_teams_rank": _special_teams_rank(aggregated, position_group_by_player, player_id=player_id),
        "shift_length_vs_group": _shift_length_vs_group(
            aggregated, position_group_by_player, player_id=player_id
        ),
    }


def _rank_within_group(
    aggregated: AggregatedDeployment,
    position_group_by_player: dict[int, str],
    *,
    player_id: int,
    group: str,
    key: str,
) -> tuple[int | None, int | None]:
    """1-indexed rank (descending, ties broken by player_id for a fully
    deterministic order) of `player_id`'s own `own_seconds[key]` among
    every SAME-position-group teammate with ANY of that key's ice time
    this scope, plus that group's size -- `(None, None)` when this
    player himself has none (no PP/PK role at all this scope, not a
    rank of last).
    """
    own_value = aggregated.own_seconds.get(player_id, {}).get(key, 0)
    if own_value <= 0:
        return None, None
    group_values = [
        (pid, seconds[key])
        for pid, seconds in aggregated.own_seconds.items()
        if position_group_by_player.get(pid) == group and seconds[key] > 0
    ]
    if not group_values:
        return None, None
    ordered = sorted(group_values, key=lambda pair: (-pair[1], pair[0]))
    rank = next(i for i, (pid, _) in enumerate(ordered, start=1) if pid == player_id)
    return rank, len(group_values)


def _special_teams_rank(
    aggregated: AggregatedDeployment, position_group_by_player: dict[int, str], *, player_id: int
) -> dict[str, Any]:
    """Deployment-card new-insights task (2026-12-23): where this
    player's own PP/PK ice time ranks among his SAME position group's
    (forward/defense) teammates this scope -- "4th most PP time among
    forwards," never a cross-position comparison (a defenseman's PP
    time is not compared to a forward's). `status` is `not_applicable`
    only when this player has neither PP nor PK time at all this scope
    (never a forced 'rank 1 of 1').
    """
    group = position_group_by_player.get(player_id)
    pp_rank, pp_group_size = _rank_within_group(
        aggregated, position_group_by_player, player_id=player_id, group=group, key="pp"
    )
    pk_rank, pk_group_size = _rank_within_group(
        aggregated, position_group_by_player, player_id=player_id, group=group, key="pk"
    )
    if pp_rank is None and pk_rank is None:
        return {
            "status": "not_applicable",
            "pp_rank": None,
            "pp_group_size": None,
            "pk_rank": None,
            "pk_group_size": None,
        }
    return {
        "status": "ok",
        "pp_rank": pp_rank,
        "pp_group_size": pp_group_size,
        "pk_rank": pk_rank,
        "pk_group_size": pk_group_size,
    }


def _shift_length_vs_group(
    aggregated: AggregatedDeployment, position_group_by_player: dict[int, str], *, player_id: int
) -> dict[str, Any]:
    """Deployment-card new-insights task (2026-12-23): this player's own
    average shift length against his SAME position group's own pooled
    average (total shift-seconds / total shifts across every group
    teammate with shift data this scope -- a usage-weighted mean, not
    an unweighted average of individual averages, so a handful of
    extra-short-shift call-ups don't swing it as much as the group's
    real aggregate ice time does).
    """
    not_available = {
        "status": "insufficient_data",
        "avg_shift_seconds": None,
        "group_avg_shift_seconds": None,
        "diff_seconds": None,
        "label": None,
    }
    own_count, own_total = aggregated.shift_counts.get(player_id, (0, 0))
    if own_count == 0:
        return not_available
    group = position_group_by_player.get(player_id)
    group_count = 0
    group_total = 0
    for pid, (count, total) in aggregated.shift_counts.items():
        if position_group_by_player.get(pid) == group and count > 0:
            group_count += count
            group_total += total
    if group_count == 0:
        return not_available
    own_avg = own_total / own_count
    group_avg = group_total / group_count
    diff = own_avg - group_avg
    if diff > SHIFT_LENGTH_LABEL_THRESHOLD_SECONDS:
        label = "longer"
    elif diff < -SHIFT_LENGTH_LABEL_THRESHOLD_SECONDS:
        label = "shorter"
    else:
        label = "typical"
    return {
        "status": "ok",
        "avg_shift_seconds": round(own_avg, 1),
        "group_avg_shift_seconds": round(group_avg, 1),
        "diff_seconds": round(diff, 1),
        "label": label,
    }


def _enrich_player_refs(
    entries: list[dict[str, Any]], display_by_player: dict[int, dict[str, str]]
) -> list[dict[str, Any]]:
    """Adds `name`/`position` to a list of `top_linemates`-shaped dicts
    (each already has `player_id`) -- the same "embed display fields
    right in the document" convention team_summary.py's leader entries
    already use, so the site never has to cross-reference a bare id
    against a separate file just to show a name.
    """
    out = []
    for entry in entries:
        display = display_by_player.get(entry["player_id"], {"name": None, "position": None})
        out.append({**entry, **display})
    return out


def _enrich_deployment_block(
    block: dict[str, Any], display_by_player: dict[int, dict[str, str]]
) -> dict[str, Any]:
    enriched = dict(block)
    enriched["top_linemates_5v5"] = _enrich_player_refs(block["top_linemates_5v5"], display_by_player)
    if block["pk_partner"] is not None:
        enriched["pk_partner"] = _enrich_player_refs([block["pk_partner"]], display_by_player)[0]
    return enriched


def load_team_game_docs(league: str, team: str) -> list[dict[str, Any]]:
    """Every already-ingested game document for this team, oldest first
    -- the same `data/<league>/<team>/games/*.json` files
    `ingest_team_games` writes, read back purely for their own
    `game_date`/`skaters` fields (no live call: ingestion already
    happened in an earlier pipeline step).
    """
    directory = games_dir(league, team)
    if not directory.exists():
        return []
    docs = []
    for path in directory.glob("*.json"):
        with path.open("r", encoding="utf-8") as f:
            docs.append(json.load(f))
    docs.sort(key=lambda d: (d["game_date"], d["game_id"]))
    return docs


def position_groups_and_display(
    game_docs: list[dict[str, Any]],
) -> tuple[dict[int, str], dict[int, dict[str, str]], dict[tuple[int, int], str]]:
    """Returns `(position_group_by_player, display_by_player,
    position_group_by_player_game)`.

    **Majority vote, not last-game-wins (Borgiel bug fix, 2026-12-23):**
    the first two are each still ONE value per player for the whole
    scope (used for display, and for `filter_overlap_to_group`'s
    linemate scoping), but are now the player's MOST COMMON position/
    group across the games in scope, ties broken by the most recently
    observed value -- not simply whichever game the loop happened to
    visit last. A real player can change position between games (PWHL
    rosters are small enough that an emergency forward call-up for a
    defenseman, or vice versa, really happens -- Casey Borgiel, DET,
    dressed as a defenseman (RD) in two games and a forward (RW) in a
    third); last-game-wins could silently relabel her for the whole
    season off a single outlier appearance. The third return value is
    the REAL per-game truth (never voted/averaged) -- `aggregate_games`
    uses it via its own `group_filter` to decide, game by game, which
    pool a player's ice time counts toward when CLUSTERING lines (see
    that function's docstring); this is what actually keeps a
    defenseman's D-game ice time out of the forward pool, not the
    majority-vote label, which is display-only.

    **Name disambiguation:** two players can share the same abbreviated
    "F. Last" display name (a real example: Anton Johansson #42 and
    Albert Johansson #20, both "A. Johansson" on the Wings' own D
    corps) -- when a collision is detected across this team's roster,
    every colliding name gets a jersey-number suffix (`"A. Johansson
    (#42)"`), applied once here so it's consistent everywhere a line/
    pair/linemate display name is read, not just within one rendered
    line.
    """
    group_counts: dict[int, Counter[str]] = {}
    display_counts: dict[int, Counter[tuple[str, str]]] = {}
    jersey_by_player: dict[int, int | None] = {}
    last_seen_group: dict[int, str] = {}
    last_seen_display: dict[int, tuple[str, str]] = {}
    position_group_by_player_game: dict[tuple[int, int], str] = {}

    for doc in game_docs:
        game_id = doc["game_id"]
        for skater in doc.get("skaters", []):
            pid = skater["player_id"]
            group = skater["position_group"]
            name = skater["name"]
            position = skater["position"]

            position_group_by_player_game[(game_id, pid)] = group
            group_counts.setdefault(pid, Counter())[group] += 1
            display_counts.setdefault(pid, Counter())[(name, position)] += 1
            jersey_by_player[pid] = skater.get("sweater_number")
            last_seen_group[pid] = group
            last_seen_display[pid] = (name, position)

    position_group_by_player: dict[int, str] = {}
    for pid, counts in group_counts.items():
        max_count = max(counts.values())
        candidates = [g for g, c in counts.items() if c == max_count]
        position_group_by_player[pid] = candidates[0] if len(candidates) == 1 else last_seen_group[pid]

    display_by_player: dict[int, dict[str, str]] = {}
    for pid, counts in display_counts.items():
        max_count = max(counts.values())
        candidates = [d for d, c in counts.items() if c == max_count]
        name, position = candidates[0] if len(candidates) == 1 else last_seen_display[pid]
        display_by_player[pid] = {"name": name, "position": position}

    name_counts = Counter(d["name"] for d in display_by_player.values())
    for pid, d in display_by_player.items():
        if name_counts[d["name"]] > 1:
            jersey = jersey_by_player.get(pid)
            if jersey is not None:
                d["name"] = f"{d['name']} (#{jersey})"

    return position_group_by_player, display_by_player, position_group_by_player_game


@dataclass(frozen=True)
class LinesScope:
    games_with_shift_data: int
    games_played: int
    since_date: str | None
    through_date: str | None
    lines: TeamLines
    deployment_by_player: dict[int, dict[str, Any]]


def _build_scope(
    game_ids: list[int],
    *,
    league: str,
    team: str,
    games_played: int,
    since_date: str | None,
    through_date: str | None,
    position_group_by_player: dict[int, str],
    position_group_by_player_game: dict[tuple[int, int], str],
    display_by_player: dict[int, dict[str, str]],
    min_strength_segment_seconds: int,
) -> LinesScope:
    raw_shift_lists = []
    for game_id in game_ids:
        with shifts_file_path(league, team, game_id).open("r", encoding="utf-8") as f:
            raw_shift_lists.append(json.load(f)["shifts"])
    aggregated = aggregate_games(raw_shift_lists, min_strength_segment_seconds=min_strength_segment_seconds)
    # Position-scoped aggregates for CLUSTERING only (Borgiel bug fix) --
    # deployment/PP below still read the plain `aggregated` above, which
    # carries every player's real total ice time regardless of which
    # position they dressed as in any one game.
    forward_aggregated = aggregate_games(
        raw_shift_lists,
        min_strength_segment_seconds=min_strength_segment_seconds,
        position_group_by_player_game=position_group_by_player_game,
        group_filter="forward",
    )
    defense_aggregated = aggregate_games(
        raw_shift_lists,
        min_strength_segment_seconds=min_strength_segment_seconds,
        position_group_by_player_game=position_group_by_player_game,
        group_filter="defense",
    )
    lines = build_team_lines(forward_aggregated, defense_aggregated, aggregated)
    deployment_by_player = {}
    for player_id in aggregated.own_seconds:
        block = build_player_deployment_block(
            player_id, aggregated, lines, position_group_by_player=position_group_by_player
        )
        if block is not None:
            enriched = _enrich_deployment_block(block, display_by_player)
            # This scope's own date range (season's own span, or this
            # last-N window's real dates) -- see module docstring/
            # docs/METRICS.md for why "last N games" must show the real
            # dates of the games actually used, not just a bare count.
            enriched["since_date"] = since_date
            enriched["through_date"] = through_date
            deployment_by_player[player_id] = enriched
    return LinesScope(
        games_with_shift_data=len(game_ids),
        games_played=games_played,
        since_date=since_date,
        through_date=through_date,
        lines=lines,
        deployment_by_player=deployment_by_player,
    )


def _unit_entries(ids: list[int], display_by_player: dict[int, dict[str, str]]) -> list[dict[str, Any]]:
    return [{"player_id": pid, **display_by_player.get(pid, {"name": None, "position": None})} for pid in ids]


def _scope_document(scope: LinesScope, display_by_player: dict[int, dict[str, str]]) -> dict[str, Any]:
    return {
        "games_with_shift_data": scope.games_with_shift_data,
        "games_played": scope.games_played,
        "since_date": scope.since_date,
        "through_date": scope.through_date,
        "forward_lines": [_unit_entries(line, display_by_player) for line in scope.lines.forward_lines],
        "defense_pairs": [_unit_entries(pair, display_by_player) for pair in scope.lines.defense_pairs],
        "pp_units": [_unit_entries(unit, display_by_player) for unit in scope.lines.pp_units],
    }


@dataclass(frozen=True)
class TeamLinesAndDeployment:
    """`team_lines_document` is exactly what team_summary.py embeds under
    its `lines` key; `deployment_by_player` (keyed by player_id, each
    value `{"season": {...} | None, "last_n": {...} | None}`) is what
    player_metrics.py reads per player to build that player's own
    `deployment` field. Kept as two separate outputs rather than one
    nested structure -- team_summary.json has no business carrying
    every player's full per-player block, and a player doc has no
    business carrying the whole team's line list.
    """

    team_lines_document: dict[str, Any]
    deployment_by_player: dict[int, dict[str, Any]]


def compute_team_lines_and_deployment(
    league: str,
    team: str,
    *,
    min_strength_segment_seconds: int,
    window_games: int | None = None,
) -> TeamLinesAndDeployment:
    """The one orchestration entrypoint -- reads every already-ingested
    game document and shift document for this team from disk (zero live
    calls; shift ingestion itself is ingest.py's job, this only
    aggregates what's already written) and returns season-to-date plus,
    where eligible, a last-N scope.

    Season scope = every game this team has played that ALSO has a
    shift document on disk, in schedule order -- never "every game,"
    since a real team can have shift data for well under half its games
    right now (see module docstring).

    **last_n means the last `window_games` games THAT HAVE SHIFT DATA,
    never an all-or-nothing check against the full schedule.** Earlier
    behavior here required the team's actual last `window_games` games
    BY SCHEDULE to ALL have shift data -- given NHL's real, scattered
    coverage gaps (module docstring), that was almost never true, so
    "last N games" was usually silently unavailable even when plenty of
    recent-ish shift data existed. Fixed: last_n is now the most recent
    `window_games` entries of `season_game_docs` (already schedule-
    ordered and shift-filtered) -- built only when there are MORE shift-
    having games than `window_games` (strictly), so it's a genuine
    subset of season, never a redundant duplicate of it. Below that,
    `last_n` stays None (there's nothing smaller-and-distinct to show).
    Both scopes now carry their own `since_date`/`through_date` (the
    real first/last game dates actually used) so the site can label a
    window honestly -- "last 5 games with shift data, Nov 12 to Dec 3"
    -- rather than a bare game count, and `latest_game_date` (this
    team's most recently PLAYED game, regardless of shift coverage) is
    carried at the top level so the site can flag when even the latest
    available window still runs well behind the team's actual schedule.

    `window_games` defaults to this league's own config/leagues.json
    window_games (NHL 10, PWHL 3 -- `league_config.window_games`, the
    exact same per-league rolling-window size player_metrics.py's
    last10 numbers already use) -- never hardcoded here, and never the
    unrelated ROLLING_WINDOW_GAMES constant in metrics/trend.py (that
    one is NHL-shaped and league-agnostic by accident, not by design).
    """
    window_games = window_games if window_games is not None else league_window_games(league)
    game_docs = load_team_game_docs(league, team)
    games_played = len(game_docs)
    shift_ids = {int(p.stem) for p in shifts_dir(league, team).glob("*.json")}
    position_group_by_player, display_by_player, position_group_by_player_game = position_groups_and_display(
        game_docs
    )
    latest_game_date = game_docs[-1]["game_date"] if game_docs else None

    season_game_docs = [d for d in game_docs if d["game_id"] in shift_ids]
    season_game_ids = [d["game_id"] for d in season_game_docs]
    season_since_date = season_game_docs[0]["game_date"] if season_game_docs else None
    season_through_date = season_game_docs[-1]["game_date"] if season_game_docs else None

    season = _build_scope(
        season_game_ids,
        league=league,
        team=team,
        games_played=games_played,
        since_date=season_since_date,
        through_date=season_through_date,
        position_group_by_player=position_group_by_player,
        position_group_by_player_game=position_group_by_player_game,
        display_by_player=display_by_player,
        min_strength_segment_seconds=min_strength_segment_seconds,
    )

    last_n: LinesScope | None = None
    if len(season_game_docs) > window_games:
        last_n_docs = season_game_docs[-window_games:]
        last_n_ids = [d["game_id"] for d in last_n_docs]
        last_n = _build_scope(
            last_n_ids,
            league=league,
            team=team,
            games_played=games_played,
            since_date=last_n_docs[0]["game_date"],
            through_date=last_n_docs[-1]["game_date"],
            position_group_by_player=position_group_by_player,
            position_group_by_player_game=position_group_by_player_game,
            display_by_player=display_by_player,
            min_strength_segment_seconds=min_strength_segment_seconds,
        )

    team_lines_document = {
        "season": _scope_document(season, display_by_player),
        "last_n": _scope_document(last_n, display_by_player) if last_n is not None else None,
        "window_games": window_games,
        "latest_game_date": latest_game_date,
    }

    deployment_by_player: dict[int, dict[str, Any]] = {}
    for player_id, block in season.deployment_by_player.items():
        deployment_by_player[player_id] = {
            "games_with_shift_data": season.games_with_shift_data,
            "games_played": season.games_played,
            "through_date": season.through_date,
            "latest_game_date": latest_game_date,
            "season": block,
            "last_n": None,
        }
    if last_n is not None:
        for player_id, block in last_n.deployment_by_player.items():
            deployment_by_player.setdefault(
                player_id,
                {
                    "games_with_shift_data": season.games_with_shift_data,
                    "games_played": season.games_played,
                    "through_date": season.through_date,
                    "latest_game_date": latest_game_date,
                    "season": None,
                },
            )
            deployment_by_player[player_id]["last_n"] = block

    return TeamLinesAndDeployment(
        team_lines_document=team_lines_document, deployment_by_player=deployment_by_player
    )
