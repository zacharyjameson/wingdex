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
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from wingdex_pipeline.io_paths import goalie_peers_path, skater_peers_path
from wingdex_pipeline.league_config import min_sample, position_group_for
from wingdex_pipeline.models import GoalieSeasonPeer, SkaterSeasonPeer, parse_mmss_to_seconds, per_60
from wingdex_pipeline.schema_validate import validate_document
from wingdex_pipeline.schema_version import CURRENT_SCHEMA_VERSION
from wingdex_pipeline.sources.nhl import NHLSource
from wingdex_pipeline.sources.pwhl import LEAGUE as PWHL_LEAGUE
from wingdex_pipeline.sources.pwhl import (
    PWHLSource,
    _skater_peer_position_group_or_none,
)


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def league_peer_table_is_stale(
    league: str, season: str, *, max_days: int | None, now: datetime | None = None
) -> bool:
    """Gate-staleness task (2026-12-30): has it been too long since the
    league-wide peer table (this file's own `refresh_league_peers`/
    `refresh_pwhl_league_peers`) was last actually refreshed?

    Both leagues' nightly gate (cli.py's `run`/`run_pwhl`) decides
    light-vs-full pass purely from the TRACKED TEAM's own schedule (a
    newly-finished Detroit/Clutch game, or an NHL game still awaiting
    shift data) -- see that module's own docstring. That's correct for
    "is there new Detroit/Clutch data to compute," but the league-wide
    peer table (used for EVERY player's percentile rank against his
    position pool, not just Detroit's own players) is only ever
    refreshed during a FULL pass. If Detroit/Clutch goes several real
    days without playing (a bye week, an All-Star break) while the rest
    of the league keeps playing, a light-pass-only stretch would leave
    every position-pool percentile silently stale relative to the rest
    of the league, even though Detroit's own numbers are current. This
    function is the check that forces a full pass anyway once too much
    real time has passed, regardless of whether Detroit itself played.

    Deliberately reuses the peer file's own `generated_at` timestamp as
    "when was the league-wide table last actually refreshed" rather
    than inventing a new marker file -- `refresh_league_peers`/
    `refresh_pwhl_league_peers` are the ONLY code that ever writes it,
    and a light pass skips them entirely, so this timestamp is already
    an exact, durable record of the thing this function needs to know.

    `max_days=None` disables this entirely (always returns `False`,
    i.e. "not stale") -- the default for any caller that doesn't pass
    it, preserving the original gate-only-on-new-games behavior. A
    missing peer file (never successfully run a full pass at all, e.g.
    a brand-new season or a fresh checkout) is treated as maximally
    stale (`True`) -- there's nothing to be fresh relative to yet.
    """
    if max_days is None:
        return False
    path = skater_peers_path(league, season)
    if not path.exists():
        return True
    with path.open("r", encoding="utf-8") as f:
        doc = json.load(f)
    generated_at = datetime.fromisoformat(doc["generated_at"])
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    reference = now if now is not None else datetime.now(UTC)
    return (reference - generated_at) >= timedelta(days=max_days)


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
            takeaways - giveaways if takeaways is not None and giveaways is not None else None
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

    return PeersResult(season=season, skater_count=len(skater_peers), goalie_count=len(goalie_peers))


def _write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(document, f, indent=2)
        f.write("\n")


def _pwhl_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    return int(value)


def _pwhl_float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def merge_pwhl_skater_peers(rows: list[dict[str, Any]]) -> list[SkaterSeasonPeer]:
    """League-wide skater season peers from a single
    `?feed=statviewfeed&view=players&position=skaters` pull (docs/
    DATA-SOURCES.md 2.6) -- one call, one report, unlike the NHL's two-
    report merge (peers.py's own `merge_skater_peers`), since this
    report already carries everything PWHL exposes per skater in one
    row. Fields arrive as STRINGS (confirmed, docs/DATA-SOURCES.md 2.6)
    -- coerced here.

    **Per-60 fields (Phase C):** `points_per_60`/`shots_per_60`/
    `hits_per_60`/`blocked_shots_per_60` are now computed from this same
    row's own `ice_time_minutes_seconds` -- the league-wide SEASON
    aggregate TOI, which this report has always carried
    (`capabilities.season_aggregate_toi` was already true before Phase
    C; see docs/DATA-SOURCES.md 2.6/2.9). Earlier versions of this
    function left these `None` on the (overly broad) reasoning that
    "PWHL has no per-game skater TOI, so no per-60 at all" -- true for
    the GAME-level rolling-window rate (`ratio_of_sums` over
    `rolling_games` in metrics/player_metrics.py/style.py, which does
    need PER-GAME TOI from `gameshifts`, see sources/pwhl.py), but this
    SEASON-level rate only ever needed the season aggregate TOI this
    report already had -- there was no real blocker for it before Phase
    C, just an unnecessarily conservative v1 cut. `takeaway_giveaway_diff`
    stays `None` -- giveaways/takeaways are confirmed absent from this
    feed entirely (docs/DATA-SOURCES.md 2.4/2.6), unrelated to the TOI
    question.

    A row whose `position` code this league's config can't classify
    (confirmed live: exactly one bare "F" row leaguewide, docs/
    DATA-SOURCES.md 2.9.3) is skipped with a loud, visible print --
    never silently dropped, and never allowed to fail the WHOLE league
    pull over one ambiguous bench player elsewhere in the league.
    """
    peers: list[SkaterSeasonPeer] = []
    for row in rows:
        position = row["position"]
        position_group = _skater_peer_position_group_or_none(position)
        if position_group is None:
            print(
                f"[wingdex-pipeline] WARNING: skipping PWHL skater peer row with unclassifiable "
                f"position {position!r} (player_id={row.get('player_id')}, name={row.get('name')!r}) "
                "-- see sources/pwhl.py and docs/DATA-SOURCES.md 2.9.3."
            )
            continue
        games_played = _pwhl_int(row.get("games_played"))
        faceoff_attempts = _pwhl_int(row.get("faceoff_attempts"))
        faceoff_wins = _pwhl_int(row.get("faceoff_wins"))
        toi_seconds = parse_mmss_to_seconds(row.get("ice_time_minutes_seconds")) or 0
        goals = _pwhl_int(row.get("goals"))
        assists = _pwhl_int(row.get("assists"))
        points = _pwhl_int(row.get("points"))
        shots = _pwhl_int(row.get("shots"))
        hits = _pwhl_int(row.get("hits"))
        blocked_shots = _pwhl_int(row.get("shots_blocked_by_player"))
        peers.append(
            SkaterSeasonPeer(
                player_id=_pwhl_int(row["player_id"]),
                name=row["name"],
                team=row["team_code"],
                position=position,
                position_group=position_group,
                games_played=games_played,
                toi_seconds=toi_seconds,
                goals=goals,
                assists=assists,
                points=points,
                shots=shots,
                hits=hits,
                blocked_shots=blocked_shots,
                # Confirmed absent from this feed entirely -- see
                # docs/DATA-SOURCES.md 2.4/2.6.
                giveaways=None,
                takeaways=None,
                faceoff_win_pct=(faceoff_wins / faceoff_attempts) if faceoff_attempts > 0 else None,
                # Season-level per-60 (Phase C) -- see function docstring.
                points_per_60=per_60(points, toi_seconds),
                shots_per_60=per_60(shots, toi_seconds),
                hits_per_60=per_60(hits, toi_seconds),
                blocked_shots_per_60=per_60(blocked_shots, toi_seconds),
                # Still None -- no giveaways/takeaways data at all to
                # difference, unrelated to the TOI question.
                takeaway_giveaway_diff=None,
            )
        )
    return peers


def parse_pwhl_goalie_peers(rows: list[dict[str, Any]]) -> list[GoalieSeasonPeer]:
    """League-wide goalie season peers from
    `?feed=statviewfeed&view=players&position=goalies` (docs/
    DATA-SOURCES.md 2.7) -- one call, fields as STRINGS, coerced here.
    Unlike skaters, PWHL goalies DO carry real season TOI
    (`minutes_played`, "MM:SS" total -- reusing `parse_mmss_to_seconds`,
    which handles minutes > 59 fine).
    """
    peers: list[GoalieSeasonPeer] = []
    for row in rows:
        peers.append(
            GoalieSeasonPeer(
                player_id=_pwhl_int(row["player_id"]),
                name=row["name"],
                team=row["team_code"],
                games_played=_pwhl_int(row.get("games_played")),
                wins=_pwhl_int(row.get("wins")),
                losses=_pwhl_int(row.get("losses")),
                ot_losses=_pwhl_int(row.get("ot_losses")),
                shots_against=_pwhl_int(row.get("shots")),
                saves=_pwhl_int(row.get("saves")),
                goals_against=_pwhl_int(row.get("goals_against")),
                save_pct=_pwhl_float_or_none(row.get("save_percentage")),
                gaa=_pwhl_float_or_none(row.get("goals_against_average")),
                shutouts=_pwhl_int(row.get("shutouts")),
                toi_seconds=parse_mmss_to_seconds(row.get("minutes_played")) or 0,
            )
        )
    return peers


def refresh_pwhl_league_peers(source: PWHLSource, *, season_id: str) -> PeersResult:
    """PWHL counterpart of `refresh_league_peers` -- 2 live calls total
    (one skater report, one goalie report; see docs/DATA-SOURCES.md 2.6/
    2.7), vs. the NHL's ~19 (its reports are paginated at 100 rows/call;
    PWHL's `limit=500` returns the whole league in one call each, no
    pagination needed). Shares `build_skater_peer_document`/
    `build_goalie_peer_document`/validation/write with the NHL path --
    only the fetch + row-parsing above is league-specific.
    """
    skater_rows = source.get_skater_season_rows(season_id).rows
    goalie_rows = source.get_goalie_season_rows(season_id).rows

    skater_peers = merge_pwhl_skater_peers(skater_rows)
    goalie_peers = parse_pwhl_goalie_peers(goalie_rows)

    samples = min_sample(PWHL_LEAGUE)
    generated_at = now_iso()

    skater_doc = build_skater_peer_document(
        league=PWHL_LEAGUE,
        season=season_id,
        min_toi_seconds=samples.get("skater_toi_seconds"),
        peers=skater_peers,
        generated_at=generated_at,
    )
    goalie_doc = build_goalie_peer_document(
        league=PWHL_LEAGUE,
        season=season_id,
        min_shots_against=samples.get("goalie_shots_against"),
        peers=goalie_peers,
        generated_at=generated_at,
    )

    validate_document(skater_doc, "skater_season_peer.schema.json")
    validate_document(goalie_doc, "goalie_season_peer.schema.json")

    _write_json(skater_peers_path(PWHL_LEAGUE, season_id), skater_doc)
    _write_json(goalie_peers_path(PWHL_LEAGUE, season_id), goalie_doc)

    return PeersResult(season=season_id, skater_count=len(skater_peers), goalie_count=len(goalie_peers))
