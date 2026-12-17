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
from dataclasses import dataclass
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
CAREER_TOO_FEW_EVENTS_LABEL = "too few events to compare to his career"
# Distinct from NOT_ENOUGH_CAREER_DATA_LABEL: this means a baseline MAY
# exist, but this run's fetch for a player with no existing on-disk
# baseline failed (an operational API/network failure, not bad data --
# see ensure_career_baselines) -- a different, more honest claim than
# "not enough career data yet" (which says we looked and his career is
# genuinely short) or the generic "no_data" (which doesn't distinguish
# "never attempted" from "tried and failed this run").
CAREER_BASELINE_UNAVAILABLE_LABEL = "career data temporarily unavailable"

# Deliberately separate from trend.py's DIRECTION_LABELS: "trending
# up/down" describes a recent trajectory, which is the wrong framing for
# "where does this season sit relative to his whole career." Like
# trend.py's labels, these describe the NUMBER's position (a higher
# count/rate than his career norm), never a value judgment -- a reader
# who knows GAA is lower-is-better applies that themselves, same
# principle as higher_is_better in player_metrics.py. "puck_management"
# is absent on purpose, same reasoning as trend.py.
CAREER_DIRECTION_LABELS: dict[str, dict[str, str]] = {
    "production": {
        "up": "above his career norm",
        "down": "below his career norm",
        "no_clear_change": "in line with his career norm",
    },
    "goaltending": {
        "up": "above his career norm",
        "down": "below his career norm",
        "no_clear_change": "in line with his career norm",
    },
    "activity": {
        "up": "more active than his career norm",
        "down": "less active than his career norm",
        "no_clear_change": "in line with his career norm",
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
) -> CareerResult:
    """Decide this stat's career-comparison status/direction/label.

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
    if category not in CAREER_DIRECTION_LABELS:
        return CareerResult("not_applicable", None, None)

    if fetch_failed:
        return CareerResult(
            "career_baseline_unavailable", None, CAREER_BASELINE_UNAVAILABLE_LABEL
        )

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

    career_noise = noise_estimate_from_sums(
        baseline["numerator_sum"], baseline["denominator_sum"], spec
    )
    if not career_noise.se:
        return CareerResult("no_data", None, None)

    if not season_noise.has_power or not career_noise.has_power:
        if not season_noise.has_power and not career_noise.has_power:
            reason = "both"
        elif not season_noise.has_power:
            reason = "season_thin"
        else:
            reason = "career_thin"
        return CareerResult("insufficient_power", None, CAREER_TOO_FEW_EVENTS_LABEL, reason)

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

    return CareerResult("ok", direction, CAREER_DIRECTION_LABELS[category][direction])


def _normalize_skater_season_row(summary_row: dict[str, Any], realtime_row: dict[str, Any]) -> dict:
    """One prior season's skater totals, in the same field names
    SKATER_RATE_SPECS already expects (data/schema/game_player_stats.schema.json's
    per-game names) -- so sum_components/ratio_of_sums/noise estimation
    can be reused completely unchanged on a list of these, exactly as
    they already are on a list of per-game rows.
    """
    games_played = summary_row.get("gamesPlayed") or 0
    toi_per_game = summary_row.get("timeOnIcePerGame") or 0.0
    return {
        "season_id": summary_row["seasonId"],
        "games_played": games_played,
        "toi_seconds": round(toi_per_game * games_played),
        "points": summary_row.get("points") or 0,
        "shots_on_goal": summary_row.get("shots") or 0,
        "hits": realtime_row.get("hits") or 0,
        "blocked_shots": realtime_row.get("blockedShots") or 0,
    }


def _normalize_goalie_season_row(row: dict[str, Any]) -> dict:
    return {
        "season_id": row["seasonId"],
        "games_played": row.get("gamesPlayed") or 0,
        # goalie/summary's timeOnIce is already in seconds -- confirmed
        # live, unlike a boxscore's per-game "MM:SS" TOI string.
        "toi_seconds": row.get("timeOnIce") or 0,
        "shots_against": row.get("shotsAgainst") or 0,
        "saves": row.get("saves") or 0,
        "goals_against": row.get("goalsAgainst") or 0,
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
    skater, from two already-fetched stats/rest responses (every
    regular-season row of this player's career, any team, per
    FetchedStatsRows -- see sources/nhl.py).
    """
    summary_rows = [r for r in summary_fetched.rows if str(r["seasonId"]) != current_season]
    realtime_by_season = {r["seasonId"]: r for r in realtime_fetched.rows}

    normalized = []
    for row in sorted(summary_rows, key=lambda r: r["seasonId"]):
        season_id = row["seasonId"]
        realtime_row = realtime_by_season.get(season_id)
        if realtime_row is None:
            raise ValueError(
                f"skater {player_id}: season {season_id} appears in skater/summary but not "
                "skater/realtime -- career baseline would silently drop hits/blocks for that "
                "season. Every live check so far has found these two reports cover the exact "
                "same seasons for a given player; re-probe before trusting this player's data."
            )
        normalized.append(_normalize_skater_season_row(row, realtime_row))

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
        "prior_seasons_included": [r["season_id"] for r in normalized],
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
    summary_rows = [r for r in summary_fetched.rows if str(r["seasonId"]) != current_season]
    normalized = [_normalize_goalie_season_row(r) for r in sorted(summary_rows, key=lambda r: r["seasonId"])]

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
        "prior_seasons_included": [r["season_id"] for r in normalized],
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
    league: str = "nhl",
    current_season: str,
    fetched_at: str,
) -> CareerBaselinesResult:
    """Fetch (or reuse) a career baseline for every given player.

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
    tests/dev against `--source fixtures`) a missing fixture file. That
    must not block every OTHER player's data from publishing, or the
    whole site goes stale over one broken endpoint. So ONLY the fetch
    call itself is caught; the failure is recorded in
    `failed_player_ids` and the loop moves on to the next player.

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
            summary_fetched = source.get_skater_summary_rows_for_player(player_id)
            realtime_fetched = source.get_skater_realtime_rows_for_player(player_id)
        except Exception:
            # Deliberately broad, but deliberately scoped to ONLY this
            # fetch call -- see the "non-blocking vs. fail-closed"
            # section of the docstring above. Anything from here down
            # (build/validate/write) is NOT inside this except clause.
            consecutive_failures += 1
            failed.append(player_id)
            if consecutive_failures >= CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD:
                circuit_open = True
            continue
        doc = build_skater_career_document(
            summary_fetched,
            realtime_fetched,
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
            summary_fetched = source.get_goalie_summary_rows_for_player(player_id)
        except Exception:
            consecutive_failures += 1
            failed.append(player_id)
            if consecutive_failures >= CAREER_FETCH_CIRCUIT_BREAKER_THRESHOLD:
                circuit_open = True
            continue
        doc = build_goalie_career_document(
            summary_fetched,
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


def load_existing_career_baselines(
    league: str = "nhl", *, as_of_season: str
) -> dict[int, dict[str, Any]]:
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
