"""Career baseline: a player's ratio-of-sums rate across every PRIOR,
completed NHL regular season (never the season currently in progress),
used as a long-run comparison point for "is this season above or below
his own career norm" -- a different question from the rolling-10-games
trend (metrics/trend.py), which asks "has this player's own recent play
moved relative to his own season so far."

**Why this reuses metrics/trend.py's noise machinery almost unchanged.**
"This season vs. career" is structurally the same problem as "last 10
games vs. season": a smaller/noisier sample compared against a bigger
one, using the same Poisson/binomial small-sample models (see trend.py's
module docstring for why those models fit). The one real difference:
the rolling-vs-season comparison treats the season side's own noise as
negligible (a deliberate simplification, since the season is normally
*much* bigger than a 10-game window). That simplification does not hold
here -- a player's CURRENT season (the smaller side of this comparison)
can itself be a fairly small sample relative to his career, so both
sides' standard errors are computed and combined:

    combined_se = sqrt(season_se**2 + career_se**2)

This is the standard formula for the standard error of a *difference*
between two independent estimates (Var(A - B) = Var(A) + Var(B) for
independent A, B). Both sides also get the SAME "enough raw events to
have any power" gate trend.py uses (`insufficient_power`) -- meeting the
career minimum-sample thresholds below guarantees enough GAMES, but a
long, quiet career can still have very few actual events of a specific
kind (a real example: a physical, low-event-rate forward can rack up
100+ career games with single-digit career points), so the event-count
floor is checked on both sides independently, not assumed from the
games/TOI/shots-against minimums alone.

**Minimum sample for a career baseline to be used at all.** Below these,
the baseline exists (if we have ANY prior-season data) but is not
considered reliable enough to compare against -- status
`not_enough_career_data`. A true rookie (zero prior regular-season rows
at all, not just a thin number of them) gets `no_prior_seasons` instead,
a distinct status: "never played before" is a different, more certain
fact than "played, but not enough of a sample yet."

**Immutable only WITHIN a season, not forever.** A completed prior
season's totals never change, but which seasons count as "prior" does:
once the season currently in progress finishes, it becomes a prior
season and every baseline that excluded it (see `current_season`
below) is stale. Career files are therefore written to
`data/<league>/career/<as_of_season>/<player_id>.json` --
`io_paths.career_dir`/`career_doc_path` key the whole directory by the
season a baseline was built "as of." At season rollover, the new
season simply has no directory yet, so `ensure_career_baselines`
rebuilds every player from scratch under the new season's directory
rather than reusing a stale file; last season's directory is left on
disk (regenerable, gitignored, never committed) rather than deleted,
in case anything still wants to look at it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from wingdex_pipeline.io_paths import career_dir, career_doc_path
from wingdex_pipeline.metrics.rates import (
    GOALIE_RATE_SPECS,
    SKATER_RATE_SPECS,
    RatioStatSpec,
    ratio_of_sums,
    sum_components,
)
from wingdex_pipeline.metrics.trend import (
    NOISE_THRESHOLD_SE_MULTIPLIER,
    NoiseEstimate,
    noise_estimate_from_sums,
)
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION
from wingdex_pipeline.sources.nhl import FetchedStatsRows, NHLSource

# Owner-approved (see Phase 2b/2c plan decisions): skaters need BOTH a
# meaningful number of prior games AND a meaningful amount of prior ice
# time; goalies are gated on shots faced, the actual denominator of the
# stat we're comparing (save percentage), not on games or TOI.
CAREER_MIN_PRIOR_GAMES = 82
CAREER_MIN_PRIOR_TOI_SECONDS = 60_000
CAREER_MIN_PRIOR_SHOTS_AGAINST = 1_000

# The first-ever NHL regular season -- confirmed live 2026-12-18 (see
# docs/DATA-SOURCES.md 1.9.3): this exact lower bound, in this exact
# season-id encoding, was accepted (not rejected) by the name-filtered
# career query. Used as the permanent lower bound for every career
# fetch, regardless of current_season.
CAREER_SEASON_LO = "19171918"


def previous_season_id(season: str) -> str:
    """ "20262027" -> "20252026": the season immediately before `season`,
    in the same 8-digit two-year-span encoding this pipeline and the
    NHL API use throughout. Used as the UPPER bound of a career fetch --
    confirmed live 2026-12-18 that the career query must exclude the
    in-progress season by bounding `seasonId<=` at the season before it,
    never the in-progress season itself (same prior-seasons-only
    invariant this module has always enforced, now enforced by the query
    itself rather than by post-filtering rows after the fact).
    """
    if len(season) != 8 or not season.isdigit():
        raise ValueError(f"not an 8-digit season id: {season!r}")
    start_year, end_year = int(season[:4]), int(season[4:])
    if end_year != start_year + 1:
        raise ValueError(f"not a valid two-consecutive-year season id: {season!r}")
    return f"{start_year - 1}{end_year - 1}"


class NameFilterMismatchError(Exception):
    """Raised when a name-filtered career fetch (see sources/nhl.py's
    `build_name_filtered_career_url`) returns at least one row, but NONE
    of them carry the `playerId` we meant to fetch. `likeIgnoreCase
    "%name%"` is a substring match on a non-unique field -- this is the
    real safety net against it silently matching a different player, or
    matching nobody at all despite the name string being correct (e.g. a
    stale/mismatched name in our own peer table). Caught by
    `ensure_career_baselines`'s existing fetch-failure handling --
    treated exactly like any other operational fetch failure: non-
    blocking, counted toward the circuit breaker, never written as a
    baseline. See the README's "name-filter risk" note.
    """


def _matching_rows(rows: list[dict[str, Any]], player_id: int) -> list[dict[str, Any]]:
    """Every row in `rows` whose own `playerId` field equals `player_id`
    -- the check that makes the name filter safe to use at all (see
    NameFilterMismatchError). Rows for OTHER players that the
    `likeIgnoreCase` substring also happened to match are silently
    ignored here, not an error by themselves -- only "our player's row
    is entirely absent from a non-empty response" is.
    """
    return [r for r in rows if r.get("playerId") == player_id]


# How many consecutive per-player career fetches may fail in a row
# before ensure_career_baselines stops attempting any further NEW
# fetches for the rest of this call (see its docstring for the full
# non-blocking/fail-closed design and the real incident, docs/
# DATA-SOURCES.md 1.9.3, it's modeled on). Separate from, and in
# addition to, http.RateLimitedSession's own lower-level circuit
# breaker (DEFAULT_MAX_CONSECUTIVE_FAILURES): that one only trips on
# retryable 429/5xx/connection failures, while the real 2026-12-17
# failure (a non-retryable 400) raises immediately without ever
# touching it -- so without a breaker at THIS level, a systemically
# broken career endpoint would still cost one live call per new player
# every single run.
CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD = 3

CareerStatus = str  # "ok" | "no_prior_seasons" | "not_enough_career_data"
CareerComparisonStatus = str
# "ok" | "no_prior_seasons" | "not_enough_career_data" | "insufficient_power"
# | "no_data" | "not_applicable" | "career_baseline_unavailable"

NO_PRIOR_SEASONS_LABEL = "no prior NHL seasons"
NOT_ENOUGH_CAREER_DATA_LABEL = "not enough career data yet"
# Distinct from NOT_ENOUGH_CAREER_DATA_LABEL: this means a baseline MAY
# exist, but this run's fetch for a player with no existing on-disk
# baseline failed (an operational API/network failure, not bad data --
# see ensure_career_baselines) -- a different, more honest claim than
# "not enough career data yet" (which says we looked and his career is
# genuinely short) or the generic "no_data" (which doesn't distinguish
# "never attempted" from "tried and failed this run").
CAREER_BASELINE_UNAVAILABLE_LABEL = "career data temporarily unavailable"

# Pronoun fix (2026-12-23): the PWHL (Detroit Clutch) is a women's
# league -- a hardcoded "his" here was wrong for it. This dict/function
# is currently DORMANT for the PWHL in practice (capabilities.career is
# still False there, so classify_career_direction below is never called
# for a PWHL player yet -- see player_metrics.py's career_ok branch),
# but fixed here too so the bug doesn't resurface the moment PWHL career
# support ships.
_POSSESSIVE_PRONOUN: dict[str, str] = {"nhl": "his", "pwhl": "her"}


def _possessive(league: str) -> str:
    return _POSSESSIVE_PRONOUN.get(league, "his")


def career_too_few_events_label(league: str) -> str:
    return f"too few events to compare to {_possessive(league)} career"


# Deliberately separate from trend.py's DIRECTION_LABELS: "trending
# up/down" describes a recent trajectory, which is the wrong framing for
# "where does this season sit relative to his whole career." Like
# trend.py's labels, these describe the NUMBER's position (a higher
# count/rate than his career norm), never a value judgment -- a reader
# who knows GAA is lower-is-better applies that themselves, same
# principle as higher_is_better in player_metrics.py. "puck_management"
# is absent on purpose, same reasoning as trend.py.
def career_direction_labels(league: str) -> dict[str, dict[str, str]]:
    his = _possessive(league)
    return {
        "production": {
            "up": f"above {his} career norm",
            "down": f"below {his} career norm",
            "no_clear_change": f"in line with {his} career norm",
        },
        "goaltending": {
            "up": f"above {his} career norm",
            "down": f"below {his} career norm",
            "no_clear_change": f"in line with {his} career norm",
        },
        "activity": {
            "up": f"more active than {his} career norm",
            "down": f"less active than {his} career norm",
            "no_clear_change": f"in line with {his} career norm",
        },
    }


@dataclass(frozen=True)
class CareerResult:
    """What classify_career_direction decided, and why a direction might
    be absent -- mirrors trend.py's TrendResult. `not_applicable` (never
    evaluated for this category), `career_baseline_unavailable` (this
    player has no existing baseline AND this run's fetch for him failed
    -- an operational failure, not bad data; see ensure_career_baselines),
    `no_data` (missing/degenerate inputs despite a baseline being
    available), `no_prior_seasons` / `not_enough_career_data` (a baseline
    exists but isn't usable yet -- see the module docstring),
    `insufficient_power` (enough prior seasons and enough current-season
    games, but too few raw events on one side to say anything -- see
    `reason`), or `ok` (direction is one of "up"/"down"/"no_clear_change").

    `reason` is only set when `status == "insufficient_power"`: which
    side of the comparison was too thin to have any power --
    `"season_thin"` (this season's own sample), `"career_thin"` (the
    career baseline's, for this specific stat), or `"both"`. None for
    every other status.
    """

    status: CareerComparisonStatus
    direction: str | None
    direction_label: str | None
    reason: str | None = None


def classify_career_direction(
    *,
    category: str,
    stat_key: str,
    spec: RatioStatSpec | None,
    season_value: float | None,
    season_noise: NoiseEstimate | None,
    career_doc: dict[str, Any] | None,
    fetch_failed: bool = False,
    league: str = "nhl",
) -> CareerResult:
    """Decide this stat's career-comparison status/direction/label.

    `league` picks the right pronoun ("his" for the NHL, "her" for the
    PWHL) in the direction/insufficient-power labels below -- see
    career_direction_labels/career_too_few_events_label and the pronoun-
    fix note on _POSSESSIVE_PRONOUN above. Defaults to "nhl" only for
    backward compatibility with existing callers/tests that don't pass
    it; every real call site should pass the actual league.

    `season_value` / `season_noise` are this season's OWN value and
    noise estimate -- player_metrics.py passes the same
    season-with-this-team value and a freshly computed
    `rolling_window_noise_estimate(season_games, spec)`, deliberately
    reusing trend.py's rolling-window noise function on the full season
    window instead of just the last 10 games (see module docstring on
    why the season side's noise can't be ignored here).

    `career_doc` is the player's stored data/<league>/career/{id}.json
    document (or None if one was never fetched -- treated as `no_data`,
    distinct from a fetched document that says `no_prior_seasons`).

    `fetch_failed` is True only when this specific player has NO usable
    baseline (no existing on-disk file, old or current season) AND this
    run's attempt to fetch one failed for an operational reason -- see
    ensure_career_baselines' CareerBaselinesResult.failed_player_ids.
    When True, every category-applicable stat gets
    `career_baseline_unavailable` regardless of `career_doc` (which will
    be None in this case anyway, since a failed fetch never produces a
    document). This check comes before the `career_doc is None` check
    below on purpose, so the two "no data" cases stay distinguishable in
    the output: "never had a baseline to begin with this run" is not the
    same claim as "tried and failed this run."
    """
    direction_labels = career_direction_labels(league)
    if category not in direction_labels:
        return CareerResult("not_applicable", None, None)

    if fetch_failed:
        return CareerResult("career_baseline_unavailable", None, CAREER_BASELINE_UNAVAILABLE_LABEL)

    if career_doc is None:
        return CareerResult("no_data", None, None)

    career_status: CareerStatus = career_doc["status"]
    if career_status == "no_prior_seasons":
        return CareerResult("no_prior_seasons", None, NO_PRIOR_SEASONS_LABEL)
    if career_status == "not_enough_career_data":
        return CareerResult("not_enough_career_data", None, NOT_ENOUGH_CAREER_DATA_LABEL)

    baseline = career_doc["baselines"].get(stat_key)
    if (
        spec is None
        or baseline is None
        or baseline["value"] is None
        or season_value is None
        or season_noise is None
        or not season_noise.se
    ):
        return CareerResult("no_data", None, None)

    career_noise = noise_estimate_from_sums(baseline["numerator_sum"], baseline["denominator_sum"], spec)
    if not career_noise.se:
        return CareerResult("no_data", None, None)

    if not season_noise.has_power or not career_noise.has_power:
        if not season_noise.has_power and not career_noise.has_power:
            reason = "both"
        elif not season_noise.has_power:
            reason = "season_thin"
        else:
            reason = "career_thin"
        return CareerResult("insufficient_power", None, career_too_few_events_label(league), reason)

    combined_se = (season_noise.se**2 + career_noise.se**2) ** 0.5
    gap = season_value - baseline["value"]
    threshold = combined_se * NOISE_THRESHOLD_SE_MULTIPLIER

    direction: str
    if gap > threshold:
        direction = "up"
    elif gap < -threshold:
        direction = "down"
    else:
        direction = "no_clear_change"

    return CareerResult("ok", direction, direction_labels[category][direction])


def _sum_skater_summary_rows(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Sum of every already-playerId-matched skater/summary row's
    relevant fields. Normally exactly one row (isAggregate=true with a
    season range confirmed live to collapse a whole career -- every
    season, every team -- into one row, not one row per season), but
    summed rather than assumed-singular so a defensive, never-observed
    multi-row case (see NameFilterMismatchError's docstring on why rows
    are filtered to our playerId at all) still combines correctly
    without double-counting, same ratio-of-sums spirit as the rest of
    this module.
    """
    games_played = sum(r.get("gamesPlayed") or 0 for r in rows)
    toi_seconds = sum(round((r.get("timeOnIcePerGame") or 0.0) * (r.get("gamesPlayed") or 0)) for r in rows)
    return {
        "games_played": games_played,
        "toi_seconds": toi_seconds,
        "points": sum(r.get("points") or 0 for r in rows),
        "shots_on_goal": sum(r.get("shots") or 0 for r in rows),
    }


def _sum_skater_realtime_rows(rows: list[dict[str, Any]]) -> dict[str, float]:
    return {
        "hits": sum(r.get("hits") or 0 for r in rows),
        "blocked_shots": sum(r.get("blockedShots") or 0 for r in rows),
    }


def _sum_goalie_summary_rows(rows: list[dict[str, Any]]) -> dict[str, float]:
    return {
        "games_played": sum(r.get("gamesPlayed") or 0 for r in rows),
        # goalie/summary's timeOnIce is already in seconds -- confirmed
        # live, unlike a boxscore's per-game "MM:SS" TOI string. Also
        # confirmed live (round 3, docs/DATA-SOURCES.md 1.9.3) to
        # already be a TOTAL across the whole queried range under
        # isAggregate=true, not a per-game average the way skater/
        # summary's timeOnIcePerGame is -- no games_played multiplication
        # needed here, unlike _sum_skater_summary_rows above.
        "toi_seconds": sum(r.get("timeOnIce") or 0 for r in rows),
        "shots_against": sum(r.get("shotsAgainst") or 0 for r in rows),
        "saves": sum(r.get("saves") or 0 for r in rows),
        "goals_against": sum(r.get("goalsAgainst") or 0 for r in rows),
    }


def _hash(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def _baselines_from_specs(
    rows: list[dict[str, Any]], specs: dict[str, RatioStatSpec]
) -> dict[str, dict[str, float | None]]:
    """{stat_key: {"value": ..., "numerator_sum": ..., "denominator_sum":
    ...}} for every spec, so a career baseline file is self-contained
    enough to recompute its own noise estimate later (see
    classify_career_direction) without needing the per-season rows this
    was built from all over again.
    """
    baselines: dict[str, dict[str, float | None]] = {}
    for key, spec in specs.items():
        numerator_sum, denominator_sum = sum_components(rows, spec)
        baselines[key] = {
            "value": ratio_of_sums(rows, spec),
            "numerator_sum": numerator_sum,
            "denominator_sum": denominator_sum,
        }
    return baselines


def build_skater_career_document(
    summary_fetched: FetchedStatsRows,
    realtime_fetched: FetchedStatsRows,
    *,
    league: str,
    player_id: int,
    current_season: str,
    fetched_at: str,
) -> dict[str, Any]:
    """Build (but do not write) the career baseline document for one
    skater, from two already-fetched, already-playerId-matched
    stats/rest responses (see `ensure_career_baselines`'s `_matching_rows`
    call -- `summary_fetched.rows`/`realtime_fetched.rows` here are
    already filtered down to rows whose own `playerId` equals
    `player_id`; this function never sees another player's row).
    `summary_fetched.rows` is normally exactly one row (isAggregate=true
    with a season range collapses a whole matching career into one row,
    confirmed live -- see docs/DATA-SOURCES.md 1.9.3), but summed via
    `_sum_skater_summary_rows`/`_sum_skater_realtime_rows` rather than
    assumed-singular, so a defensive multi-row case still combines
    correctly without double-counting.
    """
    season_lo = CAREER_SEASON_LO
    season_hi = previous_season_id(current_season)

    summary_rows = summary_fetched.rows
    realtime_rows = realtime_fetched.rows

    if not summary_rows:
        normalized: list[dict[str, Any]] = []
    else:
        if not realtime_rows:
            raise ValueError(
                f"skater {player_id}: matched in skater/summary but not skater/realtime -- "
                "career baseline would silently drop hits/blocks. Every live check so far has "
                "found these two reports cover the exact same players; re-probe before "
                "trusting this player's data."
            )
        summary_totals = _sum_skater_summary_rows(summary_rows)
        realtime_totals = _sum_skater_realtime_rows(realtime_rows)
        normalized = [
            {
                "games_played": summary_totals["games_played"],
                "toi_seconds": summary_totals["toi_seconds"],
                "points": summary_totals["points"],
                "shots_on_goal": summary_totals["shots_on_goal"],
                "hits": realtime_totals["hits"],
                "blocked_shots": realtime_totals["blocked_shots"],
                # See metrics/rates.py's SKATER_RATE_SPECS: game_count is
                # the per-game stats' denominator, summed the same
                # ratio-of-sums way toi_seconds already is.
                "game_count": summary_totals["games_played"],
            }
        ]

    prior_games = sum(r["games_played"] for r in normalized)
    prior_toi_seconds = sum(r["toi_seconds"] for r in normalized)

    if not normalized:
        status: CareerStatus = "no_prior_seasons"
    elif prior_games < CAREER_MIN_PRIOR_GAMES or prior_toi_seconds < CAREER_MIN_PRIOR_TOI_SECONDS:
        status = "not_enough_career_data"
    else:
        status = "ok"

    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "player_id": player_id,
        "role": "skater",
        "current_season_excluded": current_season,
        # [season_lo, season_hi] query bound, NOT an enumerated list of
        # seasons actually played -- see career_baseline.schema.json's
        # prior_seasons_included description and schema_version.py's
        # 2026-12-18 bump for why this field's MEANING changed.
        "prior_seasons_included": [int(season_lo), int(season_hi)] if normalized else [],
        "status": status,
        "prior_games": prior_games,
        "prior_toi_seconds": prior_toi_seconds,
        "prior_shots_against": None,
        "baselines": _baselines_from_specs(normalized, SKATER_RATE_SPECS),
        "sources": [
            {
                "report": "skater_summary",
                "source_endpoint": summary_fetched.source_endpoint,
                "fetched_at": fetched_at,
                "raw_response_hash": _hash(summary_fetched.raw_bytes),
            },
            {
                "report": "skater_realtime",
                "source_endpoint": realtime_fetched.source_endpoint,
                "fetched_at": fetched_at,
                "raw_response_hash": _hash(realtime_fetched.raw_bytes),
            },
        ],
        "generated_at": fetched_at,
    }


def build_goalie_career_document(
    summary_fetched: FetchedStatsRows,
    *,
    league: str,
    player_id: int,
    current_season: str,
    fetched_at: str,
) -> dict[str, Any]:
    """Build (but do not write) the career baseline document for one
    goalie, from an already-fetched, already-playerId-matched
    goalie/summary response (see build_skater_career_document's
    docstring -- same contract: `summary_fetched.rows` is already
    filtered to `player_id`).
    """
    season_lo = CAREER_SEASON_LO
    season_hi = previous_season_id(current_season)

    summary_rows = summary_fetched.rows
    if not summary_rows:
        normalized: list[dict[str, Any]] = []
    else:
        totals = _sum_goalie_summary_rows(summary_rows)
        normalized = [
            {
                "games_played": totals["games_played"],
                "toi_seconds": totals["toi_seconds"],
                "shots_against": totals["shots_against"],
                "saves": totals["saves"],
                "goals_against": totals["goals_against"],
            }
        ]

    prior_games = sum(r["games_played"] for r in normalized)
    prior_toi_seconds = sum(r["toi_seconds"] for r in normalized)
    prior_shots_against = sum(r["shots_against"] for r in normalized)

    if not normalized:
        status: CareerStatus = "no_prior_seasons"
    elif prior_shots_against < CAREER_MIN_PRIOR_SHOTS_AGAINST:
        status = "not_enough_career_data"
    else:
        status = "ok"

    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "player_id": player_id,
        "role": "goalie",
        "current_season_excluded": current_season,
        "prior_seasons_included": [int(season_lo), int(season_hi)] if normalized else [],
        "status": status,
        "prior_games": prior_games,
        "prior_toi_seconds": prior_toi_seconds,
        "prior_shots_against": prior_shots_against,
        "baselines": _baselines_from_specs(normalized, GOALIE_RATE_SPECS),
        "sources": [
            {
                "report": "goalie_summary",
                "source_endpoint": summary_fetched.source_endpoint,
                "fetched_at": fetched_at,
                "raw_response_hash": _hash(summary_fetched.raw_bytes),
            }
        ],
        "generated_at": fetched_at,
    }


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")


@dataclass(frozen=True)
class CareerBaselinesResult:
    """`docs`: {player_id: career_document} for every player who has a
    usable baseline -- freshly fetched this run, or already on disk
    (current season, current schema_version) from an earlier run this
    season. `failed_player_ids`: every player who has NO usable baseline
    at all (no existing file) AND whose fetch failed this run for an
    operational reason -- see ensure_career_baselines' docstring. A
    player who already has a good file is NEVER in this list, even if
    this run's fetch attempt for some OTHER player failed -- an
    already-written baseline is never touched, let alone invalidated, by
    a different player's failure.
    """

    docs: dict[int, dict[str, Any]]
    failed_player_ids: list[int]


def _existing_baseline_if_current(path: Path) -> dict[str, Any] | None:
    """The file at `path` if it exists AND matches
    CURRENT_SCHEMA_VERSION, else None. A stale-version file (written
    before a breaking shape change -- see wingdex_pipeline/schema_version.py)
    is treated exactly like a missing file: refetched below, not reused.
    This is the one place in the pipeline where an on-disk file's own
    content, not just its path, decides whether a fetch is skipped.
    """
    if not path.exists():
        return None
    existing = _read_json(path)
    if existing.get("schema_version") != CURRENT_SCHEMA_VERSION:
        return None
    return existing


def ensure_career_baselines(
    source: NHLSource,
    *,
    skater_player_ids: list[int],
    goalie_player_ids: list[int],
    name_by_player_id: dict[int, str],
    league: str = "nhl",
    current_season: str,
    fetched_at: str,
) -> CareerBaselinesResult:
    """Fetch (or reuse) a career baseline for every given player.

    `name_by_player_id` must have an entry for every id in
    `skater_player_ids`/`goalie_player_ids` -- the career fetch is now
    NAME-filtered, not playerId-filtered (see docs/DATA-SOURCES.md
    1.9.3), so a name is required to make the call at all. Callers
    should pull this from the already-fetched league peer table (its
    `name` field is the API's own `skaterFullName`/`goalieFullName`
    verbatim -- see peers.py), NOT from a per-game boxscore row (whose
    `name` field is an ABBREVIATED "F. Last" form, confirmed the wrong
    thing to filter by -- see player_metrics.py's call site). A missing
    entry raises `KeyError` immediately (fail closed -- this is a data-
    integrity bug in the caller, not an operational fetch failure).

    Idempotent and cheap to call every run, same as ingest.py's
    per-game idempotency: a player who already has a current-schema
    data/<league>/career/{current_season}/{id}.json file is loaded from
    disk and NEVER refetched -- a career baseline is immutable WITHIN a
    season (prior, already-completed seasons don't change while
    `current_season` is still in progress), so there is no "stale career
    file" the way there can be a stale peer table, other than a shape
    change (see `_existing_baseline_if_current`). New players (first
    game with this team, or a first-ever NHL callup) cost exactly one
    fetch per season. When `current_season` itself rolls over (last
    season's games are done, a new season id shows up), the directory
    for the new season simply doesn't exist yet, so every player is
    rebuilt from scratch under it -- see career_dir's docstring.

    **Non-blocking against fetch failures, fail-closed against bad data
    (owner-approved design, modeled on the real 2026-12-17 incident --
    see docs/DATA-SOURCES.md 1.9.3).** A per-player fetch
    (`source.get_*_rows_for_player`) can fail for a purely operational
    reason -- the live API rejecting requests, a connection error,
    http.py's own circuit breaker or call budget tripping, or (in
    tests/dev against `--source fixtures`) a missing fixture file. Also
    treated as this same kind of failure: a non-empty response whose
    rows don't contain our `playerId` at all (`NameFilterMismatchError`
    -- the `likeIgnoreCase "%name%"` substring match found nobody, or
    found someone else, not our player; see `_matching_rows`). None of
    this must block every OTHER player's data from publishing, or the
    whole site goes stale over one broken endpoint or one bad name
    match. So ONLY the fetch-and-match step is caught; the failure is
    recorded in `failed_player_ids` and the loop moves on to the next
    player.

    Everything AFTER a successful fetch -- building the document
    (`build_*_career_document`, which can itself raise, e.g. if two
    reports disagree about which seasons a player has) and validating it
    against the schema -- is deliberately left OUTSIDE that catch. That
    is "we got a response, but it's wrong/changed/corrupt," a different
    class of problem that must still fail closed (propagate, abort the
    run). Only "couldn't get the data" degrades gracefully; "got bad
    data" never does.

    A circuit breaker (`CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD`
    consecutive fetch failures, shared across skaters and goalies since
    they usually share a root cause -- the same host/report family) stops
    this function from attempting any further NEW fetches for the rest of
    this call once it's clear something is systematically broken, not
    just one unlucky player -- every remaining player without an
    existing file is marked failed without spending a live call on them.
    """
    docs: dict[int, dict[str, Any]] = {}
    failed: list[int] = []
    consecutive_failures = 0
    circuit_open = False
    season_lo = CAREER_SEASON_LO
    season_hi = previous_season_id(current_season)

    for player_id in skater_player_ids:
        path = career_doc_path(league, current_season, player_id)
        existing = _existing_baseline_if_current(path)
        if existing is not None:
            docs[player_id] = existing
            continue
        if circuit_open:
            failed.append(player_id)
            continue
        try:
            name = name_by_player_id[player_id]
            summary_fetched = source.get_skater_summary_rows_for_player(
                player_id, name, season_lo=season_lo, season_hi=season_hi
            )
            summary_matched = _matching_rows(summary_fetched.rows, player_id)
            if summary_fetched.rows and not summary_matched:
                raise NameFilterMismatchError(
                    f"skater {player_id} ({name!r}): skater/summary returned rows but none "
                    f"matched this playerId (got playerIds: "
                    f"{[r.get('playerId') for r in summary_fetched.rows]})"
                )
            realtime_fetched = source.get_skater_realtime_rows_for_player(
                player_id, name, season_lo=season_lo, season_hi=season_hi
            )
            realtime_matched = _matching_rows(realtime_fetched.rows, player_id)
            if realtime_fetched.rows and not realtime_matched:
                raise NameFilterMismatchError(
                    f"skater {player_id} ({name!r}): skater/realtime returned rows but none "
                    f"matched this playerId (got playerIds: "
                    f"{[r.get('playerId') for r in realtime_fetched.rows]})"
                )
        except Exception:
            # Deliberately broad, but deliberately scoped to ONLY this
            # fetch-and-match step -- see the "non-blocking vs.
            # fail-closed" section of the docstring above. Anything
            # from here down (build/validate/write) is NOT inside this
            # except clause.
            consecutive_failures += 1
            failed.append(player_id)
            if consecutive_failures >= CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD:
                circuit_open = True
            continue
        doc = build_skater_career_document(
            replace(summary_fetched, rows=summary_matched),
            replace(realtime_fetched, rows=realtime_matched),
            league=league,
            player_id=player_id,
            current_season=current_season,
            fetched_at=fetched_at,
        )
        validate_document(doc, "career_baseline.schema.json")
        _write_json(path, doc)
        docs[player_id] = doc
        consecutive_failures = 0

    for player_id in goalie_player_ids:
        path = career_doc_path(league, current_season, player_id)
        existing = _existing_baseline_if_current(path)
        if existing is not None:
            docs[player_id] = existing
            continue
        if circuit_open:
            failed.append(player_id)
            continue
        try:
            name = name_by_player_id[player_id]
            summary_fetched = source.get_goalie_summary_rows_for_player(
                player_id, name, season_lo=season_lo, season_hi=season_hi
            )
            summary_matched = _matching_rows(summary_fetched.rows, player_id)
            if summary_fetched.rows and not summary_matched:
                raise NameFilterMismatchError(
                    f"goalie {player_id} ({name!r}): goalie/summary returned rows but none "
                    f"matched this playerId (got playerIds: "
                    f"{[r.get('playerId') for r in summary_fetched.rows]})"
                )
        except Exception:
            consecutive_failures += 1
            failed.append(player_id)
            if consecutive_failures >= CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD:
                circuit_open = True
            continue
        doc = build_goalie_career_document(
            replace(summary_fetched, rows=summary_matched),
            league=league,
            player_id=player_id,
            current_season=current_season,
            fetched_at=fetched_at,
        )
        validate_document(doc, "career_baseline.schema.json")
        _write_json(path, doc)
        docs[player_id] = doc
        consecutive_failures = 0

    return CareerBaselinesResult(docs=docs, failed_player_ids=failed)


def load_existing_career_baselines(league: str = "nhl", *, as_of_season: str) -> dict[int, dict[str, Any]]:
    """Every already-written career document for the given season, for
    callers (e.g. the inspect CLI) that only want to read, never fetch.
    `as_of_season` must be given explicitly -- there's no single
    "latest" career directory to default to once a season rolls over
    and an older season's directory is still sitting on disk.
    """
    directory = career_dir(league, as_of_season)
    if not directory.exists():
        return {}
    docs: dict[int, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        doc = _read_json(path)
        docs[doc["player_id"]] = doc
    return docs
