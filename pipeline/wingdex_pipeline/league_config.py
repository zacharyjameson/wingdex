"""Loads config/leagues.json -- the hand-maintained, per-league capability
and stat-menu descriptor (see change #5 from the owner's Phase 0 review:
stat availability must be league-driven config, not hardcoded to the NHL
menu, so PWHL/Clutch support can be added later by editing data, not
restructuring code).

The pipeline validates this file against its own schema and republishes it
verbatim to data/league_capabilities.json so the site can read the same
stat metadata (labels, categories, caveats, rankable/comparability flags)
without duplicating it in TypeScript.
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any

from wingdex_pipeline.io_paths import LEAGUES_CONFIG_PATH, league_capabilities_output_path
from wingdex_pipeline.schema_validate import validate_document


class UnknownPositionCodeError(Exception):
    """A position code showed up that isn't in any configured group for
    this league. Raised loudly rather than silently dropping the player
    or guessing -- a new position code is exactly the kind of thing an
    unofficial API can change without notice."""


@cache
def load_leagues_config() -> dict[str, Any]:
    with LEAGUES_CONFIG_PATH.open("r", encoding="utf-8") as f:
        config = json.load(f)
    validate_document(config, "league_capabilities.schema.json")
    return config


def project_slug() -> str:
    """The one project-wide (not per-league) identity slug
    (`config/leagues.json`'s top-level `project_slug`) -- the repo name
    and GitHub Pages URL path, always this value regardless of which
    league's on-page `brand` (see `brand()` below) is showing. Also the
    source of `http.py`'s honest User-Agent product token -- see that
    module's `_build_user_agent`.
    """
    return load_leagues_config()["project_slug"]


def brand(league: str) -> dict[str, Any]:
    """This league's own on-page site brand (`config/leagues.json`'s
    per-league `brand` block: `name`/`wordmark`/`tagline`) -- two-brand-
    config task (2027-01-01). Distinct from `league_entry(league)
    ["display_name"]` (the league's own real name, e.g. "National Hockey
    League") and from `project_slug()` above (the repo/URL identity,
    never league-specific). Read by the site's own `brandFor()` for the
    header wordmark, every page's `<title>`, the meta description, and
    the footer.
    """
    return league_entry(league)["brand"]


def league_entry(league: str) -> dict[str, Any]:
    config = load_leagues_config()
    try:
        return config["leagues"][league]
    except KeyError as exc:
        raise KeyError(f"Unknown league {league!r}; known leagues: {sorted(config['leagues'])}") from exc


def position_group_for(league: str, position_code: str) -> str:
    """Map a raw position code (e.g. NHL 'C', 'D'; PWHL 'LW', 'RD') to one
    of 'forward', 'defense', 'goalie' using this league's config.
    """
    groups = league_entry(league)["position_groups"]
    for group_name, codes in groups.items():
        if position_code in codes:
            return group_name
    raise UnknownPositionCodeError(
        f"Position code {position_code!r} is not configured for league "
        f"{league!r} (groups: {groups}). Add it to config/leagues.json "
        f"after confirming it against a real API response."
    )


def min_sample(league: str) -> dict[str, Any]:
    return league_entry(league)["min_sample"]


def early_read_config(league: str) -> dict[str, Any]:
    """This league's `early_read` block (`config/leagues.json`): the
    small exposure floor below which a rankable stat shows no
    percentile at all, and the fraction of the role's established
    threshold that separates the "early_read" confidence tier from
    "settling" -- see `metrics/confidence.py`. PROPOSED, not yet
    owner-locked against real data (see that key's own `_comment`).
    """
    return league_entry(league)["early_read"]


def shot_zones_config(league: str) -> dict[str, Any]:
    """This league's `shot_zones` block (`config/leagues.json`): the
    ordered zone map (first match wins) and the goalie zone-insight
    noise gate -- see `metrics/shots.py`. PROPOSED, not yet
    owner-locked against real data (see that key's own
    `coordinate_system_note`).
    """
    return league_entry(league)["shot_zones"]


def capabilities(league: str) -> dict[str, bool]:
    return league_entry(league)["capabilities"]


def stat_definitions(league: str) -> list[dict[str, Any]]:
    return league_entry(league)["stat_definitions"]


def league_team_count(league: str) -> int:
    """Team-data task (2026-12-30): how many teams this league's own
    standings should report -- used by completeness.py's
    check_team_record_completeness so a standings table that's missing
    a team (a parsing bug, a partial fetch) fails loudly instead of
    silently publishing a short table.
    """
    return league_entry(league)["league_team_count"]


def team_vitals_stats(league: str) -> list[dict[str, Any]]:
    """Team-data task (2026-12-30): this league's team-vitals stat
    definitions (key/label/higher_is_better/format), empty for a league
    whose feed doesn't support team-level rate stats at all (PWHL, as
    of this writing -- see config/leagues.json's own comment)."""
    return league_entry(league).get("team_vitals_stats", [])


def streak_form_config(league: str) -> dict[str, Any]:
    """Phase A: this league's `streak_form` thresholds (show_streak_min_games/
    on_fire_min_streak_games/require_multipoint_game_in_streak) -- see
    metrics/streaks.py and metrics/form.py.
    """
    return league_entry(league)["streak_form"]


def games_per_season(league: str) -> int:
    """Scheduled regular-season games for this league
    (`config/leagues.json`'s `games_per_season`, NHL 82 / PWHL 30) --
    used only to scale a shorter-season league's season-exposure
    'established' confidence-tier boundaries against NHL's own
    (tier-scaling task, 2026-12-23): see `min_sample`'s and
    `line_effectiveness_config`'s own PWHL notes, and
    docs/METRICS.md's 'Confidence tiers scaled to season length'
    section. Not used for anything window-scoped (last10 style/form) --
    those stay deliberately unscaled, per that section's own reasoning.
    """
    return league_entry(league)["games_per_season"]


def window_games(league: str) -> int:
    """The rolling-window size (games) used for every "last N games"
    trend/form/style/game-log view for this league -- NHL 10, PWHL 3
    (Phase B: PWHL plays far less often, so a shorter window still reads
    as "recent"). Sourced from config so no module hardcodes "10".
    """
    return league_entry(league)["window_games"]


def rate_form_supported(league: str) -> bool:
    """Whether the rate-based (percentile + trend-noise-cleared gap)
    path to a last10 "on fire"/"ice cold" form tag is evaluated for this
    league (`config/leagues.json`'s `capabilities.rate_form`) -- True
    for NHL and, as of Phase C (real per-game skater TOI via PWHL's
    `gameshifts` view), PWHL too. See `metrics/form.py`'s
    `classify_last10_form`'s `rate_form_supported` parameter.
    """
    return bool(capabilities(league)["rate_form"])


def style_supported(league: str) -> bool:
    """Whether skater style archetypes are computed for this league
    (`config/leagues.json`'s `capabilities.style`) -- both depend on
    per-60 rate stats, which require per-game skater ice time. True for
    NHL and, as of Phase C, PWHL. See `metrics/style.py`'s
    `build_skater_style`/`not_available_for_league_style`.
    """
    return bool(capabilities(league)["style"])


def career_supported(league: str) -> bool:
    """Whether a career baseline (and season-vs-career form) is
    available for this league at all (`config/leagues.json`'s
    `capabilities.career`) -- True for NHL; still False for PWHL, which
    has no career-history endpoint wired up this version (Phase C only
    unlocked per-game skater TOI, not a career endpoint -- see
    docs/DATA-SOURCES.md 2.11.3/2.11.4 for the one that exists but isn't
    wired in yet). See `metrics/career.py` and
    `metrics/form.py`'s `classify_season_form`'s `career_supported`
    parameter.
    """
    return bool(capabilities(league)["career"])


def deployment_supported(league: str) -> bool:
    """Whether deployment/linemates (Phase 3) is available for this
    league (`config/leagues.json`'s `capabilities.deployment`) -- True
    for NHL and PWHL, both of which now have real per-game shift
    intervals (ingest_team_shifts / parse_game_shift_intervals).
    """
    return bool(capabilities(league)["deployment"])


def line_effectiveness_supported(league: str) -> bool:
    """Whether forward-trio effectiveness ranking (most/least effective
    line of the season) is available for this league
    (`config/leagues.json`'s `capabilities.line_effectiveness`) -- True
    for both NHL and PWHL as of 2026-12-23 (PWHL Phase 1+2 shot-event
    task): PWHL now has real shot events ingested (`capabilities.
    shot_events`), so its forward trios can be attributed shot
    attempts the same way NHL's are. PWHL still has no zone/orientation
    derivation though (`capabilities.shot_location` is false there),
    so every PWHL trio's slot_for/slot_against metrics are omitted
    (null, never zero) -- see `metrics/line_effectiveness.py`'s
    `zone_data_available` param.
    """
    return bool(capabilities(league)["line_effectiveness"])


def line_effectiveness_config(league: str) -> dict[str, Any]:
    """This league's `line_effectiveness` block (`config/leagues.json`):
    the shared-5v5-minutes floor/established tier, the shrinkage prior
    strength, and the style-label threshold -- see
    `metrics/line_effectiveness.py`. PROPOSED, not yet owner-locked
    against real data (see that key's own `_comment`).
    """
    return league_entry(league)["line_effectiveness"]


def on_ice_impact_config(league: str) -> dict[str, Any]:
    """This league's `on_ice_impact` block (`config/leagues.json`): the
    floor/established bar for a single player's own 5v5 on-ice minutes
    -- see `metrics/impact.py`. PROPOSED, not yet owner-locked against
    real data (see that key's own `_comment`).
    """
    return league_entry(league)["on_ice_impact"]


def min_strength_segment_seconds(league: str) -> int:
    """The majority-vote window (seconds) `metrics.deployment.
    smooth_strength_segments` uses to smooth the raw per-second EV/PP/PK
    read before any aggregate is computed from it
    (`config/leagues.json`'s `deployment.min_strength_segment_seconds`
    -- see that key's own note for the real-data reasoning and honest
    limits). Same value for both leagues by design.
    """
    return league_entry(league)["deployment"]["min_strength_segment_seconds"]


def team_summary_min_games_played(league: str) -> int:
    """The minimum games-played floor for a skater to appear on a
    home-page season-total leader list (config/leagues.json's
    `team_summary.min_games_played_for_leaders`) -- see that key's own
    note for why this doesn't apply to the goalie save-percentage list
    (which uses the existing shots-against floor instead).
    """
    return league_entry(league)["team_summary"]["min_games_played_for_leaders"]


def publish_league_capabilities() -> None:
    """Copy config/leagues.json (hand-maintained) to data/league_capabilities.json
    (pipeline-published) after validating it, so the site can read stat
    labels/categories/caveats/rankable flags without ever reading config/
    directly -- the site only reads data/, per the project's pipeline/site
    boundary contract.
    """
    config = load_leagues_config()  # already validates
    output_path = league_capabilities_output_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
        f.write("\n")
