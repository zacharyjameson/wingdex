"""Builds the league-wide position-peer tables.

Source of truth (keep this comment and docs/DATA-SOURCES.md / README in
sync -- this is the explicit statement the owner asked for in change #6):

  - Skaters come from TWO NHL stats-host reports, merged by playerId:
      * `skater/summary`  -- goals/assists/points/shots/faceoff%/TOI-per-game
      * `skater/realtime` -- hits/blocked shots/giveaways/takeaways
  - Goalies come from ONE report: `goalie/summary`.

That's 3 report types, each paginated at 100 rows/call (skater reports
need ~9 calls each for ~826 league skaters this season; goalies fit in 1
call for ~81 goalies). Total: roughly 19 HTTP calls per pipeline run for
the *entire league*, once per run, regardless of how many Red Wings games
need ingesting that night. This is deliberately cheap -- see
docs/DATA-SOURCES.md section 1.5 for the pagination quirk that makes this
necessary (the API caps `limit` at 100 regardless of what's requested).

Quirk worth flagging again here: `teamAbbrevs` can be a comma-separated
string for a player traded mid-season (e.g. "NYR,DET"). We store it as-is
rather than guessing which team "counts" -- Phase 2's ranking logic will
need to decide how to treat traded players explicitly, not have that
decision made silently here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from wingdex_pipeline.io_paths import goalie_peers_path, skater_peers_path
from wingdex_pipeline.league_config import min_sample, position_group_for
from wingdex_pipeline.models import GoalieSeasonPeer, SkaterSeasonPeer, per_60
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION
from wingdex_pipeline.sources.nhl import NHLSource


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def merge_skater_peers(
    summary_rows: list[dict[str, Any]],
    realtime_rows: list[dict[str, Any]],
    *,
    league: str,
) -> list[SkaterSeasonPeer]:
    realtime_by_player_id = {row["playerId"]: row for row in realtime_rows}
    peers: list[SkaterSeasonPeer] = []

    for summary in summary_rows:
        player_id = summary["playerId"]
        realtime = realtime_by_player_id.get(player_id, {})

        games_played = summary["gamesPlayed"]
        toi_per_game = summary.get("timeOnIcePerGame")
        toi_seconds = round(toi_per_game * games_played) if toi_per_game else 0

        points = summary["points"]
        shots = summary["shots"]
        hits = realtime.get("hits")
        blocked_shots = realtime.get("blockedShots")
        giveaways = realtime.get("giveaways")
        takeaways = realtime.get("takeaways")

        takeaway_giveaway_diff = (
            takeaways - giveaways
            if takeaways is not None and giveaways is not None
            else None
        )

        position = summary["positionCode"]
        peers.append(
            SkaterSeasonPeer(
                player_id=player_id,
                name=summary["skaterFullName"],
                team=summary["teamAbbrevs"],
                position=position,
                position_group=position_group_for(league, position),
                games_played=games_played,
                toi_seconds=toi_seconds,
                goals=summary["goals"],
                assists=summary["assists"],
                points=points,
                shots=shots,
                hits=hits,
                blocked_shots=blocked_shots,
                giveaways=giveaways,
                takeaways=takeaways,
                faceoff_win_pct=summary.get("faceoffWinPct"),
                points_per_60=per_60(points, toi_seconds),
                shots_per_60=per_60(shots, toi_seconds),
                # Split into two separately-ranked activity stats on
                # purpose (owner-approved 2026-12-17 change) rather than
                # one combined hits+blocks number -- "hits a lot" and
                # "blocks a lot" are different roles (physical forward
                # vs. shot-blocking defenseman) that a combined stat
                # blurs together. Computed via the same per_60() helper
                # and the same toi_seconds denominator as every other
                # rate here, NOT the API's own hitsPer60/blockedShotsPer60
                # fields (skater/realtime provides those -- see
                # docs/DATA-SOURCES.md 1.5 -- but using them would mix a
                # different TOI source into one rate and our own into the
                # others; consistency wins over a free field).
                hits_per_60=per_60(hits, toi_seconds),
                blocked_shots_per_60=per_60(blocked_shots, toi_seconds),
                takeaway_giveaway_diff=takeaway_giveaway_diff,
            )
        )
    return peers


def parse_goalie_peers(goalie_rows: list[dict[str, Any]]) -> list[GoalieSeasonPeer]:
    peers: list[GoalieSeasonPeer] = []
    for row in goalie_rows:
        toi_seconds_raw = row.get("timeOnIce")
        peers.append(
            GoalieSeasonPeer(
                player_id=row["playerId"],
                name=row["goalieFullName"],
                team=row["teamAbbrevs"],
                games_played=row["gamesPlayed"],
                wins=row["wins"],
                losses=row["losses"],
                ot_losses=row.get("otLosses"),
                shots_against=row["shotsAgainst"],
                saves=row["saves"],
                goals_against=row["goalsAgainst"],
                save_pct=row.get("savePct"),
                gaa=row.get("goalsAgainstAverage"),
                shutouts=row["shutouts"],
                toi_seconds=round(toi_seconds_raw) if toi_seconds_raw else 0,
            )
        )
    return peers


def build_skater_peer_document(
    *,
    league: str,
    season: str,
    min_toi_seconds: int | None,
    peers: list[SkaterSeasonPeer],
    generated_at: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "season": season,
        "generated_at": generated_at or now_iso(),
        "min_sample": {"skater_toi_seconds": min_toi_seconds},
        "players": [p.to_dict() for p in peers],
    }


def build_goalie_peer_document(
    *,
    league: str,
    season: str,
    min_shots_against: int | None,
    peers: list[GoalieSeasonPeer],
    generated_at: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "league": league,
        "season": season,
        "generated_at": generated_at or now_iso(),
        "min_sample": {"goalie_shots_against": min_shots_against},
        "players": [p.to_dict() for p in peers],
    }


@dataclass(frozen=True)
class PeersResult:
    season: str
    skater_count: int
    goalie_count: int


def refresh_league_peers(source: NHLSource, *, season: str, league: str = "nhl") -> PeersResult:
    """Fetch, merge, validate, and write both peer tables for one league.

    Always refetches and overwrites (unlike per-game ingestion, which
    skips games it's already written) -- season totals for every player
    in the league change every night there are games, so there's no
    "already up to date" shortcut here. This is still cheap: see the
    module docstring for the call-count accounting.
    """
    summary_rows = source.get_skater_summary_rows(season)
    realtime_rows = source.get_skater_realtime_rows(season)
    goalie_rows = source.get_goalie_summary_rows(season)

    skater_peers = merge_skater_peers(summary_rows, realtime_rows, league=league)
    goalie_peers = parse_goalie_peers(goalie_rows)

    samples = min_sample(league)
    generated_at = now_iso()

    skater_doc = build_skater_peer_document(
        league=league,
        season=season,
        min_toi_seconds=samples.get("skater_toi_seconds"),
        peers=skater_peers,
        generated_at=generated_at,
    )
    goalie_doc = build_goalie_peer_document(
        league=league,
        season=season,
        min_shots_against=samples.get("goalie_shots_against"),
        peers=goalie_peers,
        generated_at=generated_at,
    )

    validate_document(skater_doc, "skater_season_peer.schema.json")
    validate_document(goalie_doc, "goalie_season_peer.schema.json")

    _write_json(skater_peers_path(league, season), skater_doc)
    _write_json(goalie_peers_path(league, season), goalie_doc)

    return PeersResult(
        season=season, skater_count=len(skater_peers), goalie_count=len(goalie_peers)
    )


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")
