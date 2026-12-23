"""Bio (height/weight/handedness) task, 2026-12-23: a player's static
physical bio -- height, weight, shoots/catches -- shown in the player-
page hero strip ("6'0\" - 185 lb - Shoots L"). Unlike a career baseline,
these values essentially never change once a player is in the league, so
a file here is write-once: `ensure_*_bio` never refetches a player who
already has a `data/<league>/bio/<player_id>.json` file on disk,
regardless of its age (no season-keying, no staleness check -- see
io_paths.bio_dir's own docstring).

**NHL**: one `roster/{team}/current` call resolves bio for every
tracked player still on the CURRENT roster (the normal case). Any
tracked player no longer on it (traded/waived/retired since) needs a
per-player `player/{id}/landing` fallback call, capped at
`NHL_MAX_LANDING_CALLS_PER_RUN` per run -- a small, permanent ongoing
cap (not just a one-off session budget), since new "off-roster" players
should be rare and trickle in slowly, never in a burst big enough to
need an unbounded fetch.

**PWHL**: no roster-level bio fetch exists on this feed (confirmed live
2026-12-23 -- see docs/DATA-SOURCES.md 2.16) -- every tracked player
needs her own `view=player&category=profile` call, capped at
`PWHL_MAX_PROFILE_CALLS_PER_RUN` per run. With a full roster only
fetched a few players at a time, a real team's bio coverage converges
over several nightly runs, not instantly -- exactly the same pattern as
NHL's landing fallback, just for every tracked player instead of a
handful of off-roster ones.

**Non-blocking against fetch failures** (same owner-approved design as
metrics/career.py's `ensure_career_baselines`): a per-player bio fetch
that fails for an operational reason (live API hiccup, missing fixture
in `--source fixtures`) never blocks any other player's data -- the
pipeline just tries that player again next run. A player with no bio
on file at all gets `height_in`/`weight_lb`/`shoots_catches` all `null`
in their player doc, a normal and expected state early on, never a
build failure.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from wingdex_pipeline.io_paths import bio_doc_path
from wingdex_pipeline.models import BioFields
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION
from wingdex_pipeline.sources.nhl import NHLSource, parse_landing_bio, parse_roster_bio
from wingdex_pipeline.sources.pwhl import PWHLSource, parse_profile_bio

# Permanent, ongoing per-run caps -- not a one-off session budget. See
# module docstring for why a small, steady trickle is the right shape
# for this fetch, not an unbounded one-time backfill.
NHL_MAX_LANDING_CALLS_PER_RUN = 7
PWHL_MAX_PROFILE_CALLS_PER_RUN = 3


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")


def _bio_document(
    *, league: str, player_id: int, bio: BioFields, source: str, fetched_at: str
) -> dict[str, Any]:
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "player_id": player_id,
        "height_in": bio.height_in,
        "weight_lb": bio.weight_lb,
        "shoots_catches": bio.shoots_catches,
        "source": source,
        "fetched_at": fetched_at,
    }


def _load_existing_bio(league: str, player_id: int) -> BioFields | None:
    path = bio_doc_path(league, player_id)
    if not path.exists():
        return None
    doc = _read_json(path)
    return BioFields(
        height_in=doc.get("height_in"),
        weight_lb=doc.get("weight_lb"),
        shoots_catches=doc.get("shoots_catches"),
    )


def ensure_nhl_bio(
    source: NHLSource,
    *,
    team: str,
    tracked_player_ids: list[int],
    fetched_at: str,
    max_landing_calls: int = NHL_MAX_LANDING_CALLS_PER_RUN,
) -> dict[int, BioFields]:
    """Returns {player_id: BioFields} for every id in `tracked_player_ids`
    -- `BioFields(None, None, None)` for anyone genuinely unresolved
    (not yet fetched, or a fetch failure this run). Writes a bio file
    for every player newly resolved this run (roster or landing); never
    rewrites a player who already has one on disk.
    """
    result: dict[int, BioFields] = {}
    still_missing: list[int] = []
    for player_id in tracked_player_ids:
        existing = _load_existing_bio("nhl", player_id)
        if existing is not None:
            result[player_id] = existing
        else:
            still_missing.append(player_id)

    if still_missing:
        # One roster call resolves bio for every tracked player still on
        # the current roster, regardless of how many that is -- this is
        # NOT the per-player capped call, so it's never skipped/limited.
        # Non-blocking against an operational fetch failure, same carve-
        # out as career.py's own fetches (see module docstring) -- a
        # broken roster call shouldn't take down the whole player-
        # metrics build, it just leaves everyone to the landing fallback.
        try:
            roster_bio = parse_roster_bio(source.get_roster(team))
        except Exception:  # noqa: BLE001 -- operational fetch failure, non-blocking
            roster_bio = {}
        for player_id in list(still_missing):
            bio = roster_bio.get(player_id)
            if bio is not None:
                result[player_id] = bio
                _write_json(
                    bio_doc_path("nhl", player_id),
                    _bio_document(
                        league="nhl", player_id=player_id, bio=bio, source="roster", fetched_at=fetched_at
                    ),
                )
                still_missing.remove(player_id)

    landing_calls_made = 0
    for player_id in list(still_missing):
        if landing_calls_made >= max_landing_calls:
            break
        try:
            landing = source.get_player_landing(player_id)
        except Exception:  # noqa: BLE001 -- operational fetch failure, non-blocking (see module docstring)
            continue
        landing_calls_made += 1
        bio = parse_landing_bio(landing)
        result[player_id] = bio
        _write_json(
            bio_doc_path("nhl", player_id),
            _bio_document(
                league="nhl", player_id=player_id, bio=bio, source="landing", fetched_at=fetched_at
            ),
        )
        still_missing.remove(player_id)

    for player_id in still_missing:
        result[player_id] = BioFields(height_in=None, weight_lb=None, shoots_catches=None)

    return result


def ensure_pwhl_bio(
    source: PWHLSource,
    *,
    tracked_player_ids: list[int],
    fetched_at: str,
    max_profile_calls: int = PWHL_MAX_PROFILE_CALLS_PER_RUN,
) -> dict[int, BioFields]:
    """Same contract as `ensure_nhl_bio`, but every tracked player (not
    just an off-roster handful) needs her own per-player `profile` call
    -- see module docstring for why this converges over several runs
    rather than all at once.
    """
    result: dict[int, BioFields] = {}
    still_missing: list[int] = []
    for player_id in tracked_player_ids:
        existing = _load_existing_bio("pwhl", player_id)
        if existing is not None:
            result[player_id] = existing
        else:
            still_missing.append(player_id)

    profile_calls_made = 0
    for player_id in list(still_missing):
        if profile_calls_made >= max_profile_calls:
            break
        try:
            profile = source.get_player_profile(str(player_id))
        except Exception:  # noqa: BLE001 -- operational fetch failure, non-blocking (see module docstring)
            continue
        profile_calls_made += 1
        bio = parse_profile_bio(profile)
        result[player_id] = bio
        _write_json(
            bio_doc_path("pwhl", player_id),
            _bio_document(
                league="pwhl", player_id=player_id, bio=bio, source="profile", fetched_at=fetched_at
            ),
        )
        still_missing.remove(player_id)

    for player_id in still_missing:
        result[player_id] = BioFields(height_in=None, weight_lb=None, shoots_catches=None)

    return result
