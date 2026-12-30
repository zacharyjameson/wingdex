"""Central place for where things live on disk, relative to the repo root.

Keeping this in one module means every other module agrees on where the
repo root is, and tests can monkeypatch REPO_ROOT to point at a temp
directory instead of guessing path depth in multiple places.
"""

from __future__ import annotations

from pathlib import Path

# pipeline/wingdex_pipeline/io_paths.py -> repo root is two levels up.
REPO_ROOT = Path(__file__).resolve().parents[2]

CONFIG_DIR = REPO_ROOT / "config"
DATA_DIR = REPO_ROOT / "data"
SCHEMA_DIR = DATA_DIR / "schema"
LEAGUES_CONFIG_PATH = CONFIG_DIR / "leagues.json"
LABELS_CONFIG_PATH = CONFIG_DIR / "labels.json"
CONTACT_CONFIG_PATH = CONFIG_DIR / "contact.json"


def league_capabilities_output_path() -> Path:
    return DATA_DIR / "league_capabilities.json"


def labels_output_path() -> Path:
    return DATA_DIR / "labels.json"


def games_dir(league: str, team: str) -> Path:
    return DATA_DIR / league / team.lower() / "games"


def game_file_path(league: str, team: str, game_id: int) -> Path:
    return games_dir(league, team) / f"{game_id}.json"


def shots_dir(league: str, team: str) -> Path:
    return DATA_DIR / league / team.lower() / "shots"


def shots_file_path(league: str, team: str, game_id: int) -> Path:
    return shots_dir(league, team) / f"{game_id}.json"


def shifts_dir(league: str, team: str) -> Path:
    return DATA_DIR / league / team.lower() / "shifts"


def shifts_file_path(league: str, team: str, game_id: int) -> Path:
    return shifts_dir(league, team) / f"{game_id}.json"


def peers_dir(league: str) -> Path:
    return DATA_DIR / league / "peers"


def skater_peers_path(league: str, season: str) -> Path:
    return peers_dir(league) / f"skaters-{season}.json"


def goalie_peers_path(league: str, season: str) -> Path:
    return peers_dir(league) / f"goalies-{season}.json"


def players_dir(league: str) -> Path:
    return DATA_DIR / league / "players"


def player_doc_path(league: str, player_id: int) -> Path:
    return players_dir(league) / f"{player_id}.json"


def bio_dir(league: str) -> Path:
    """Bio (height/weight/shoots-catches) task (2026-12-23): unlike
    career baselines, a player's height/weight/handedness essentially
    never changes once captured, so this directory is NOT season-keyed
    the way career_dir is -- a file here is write-once, never refetched
    (see metrics/bio.py), until a schema-shape bump requires rewriting
    it (same bridge-or-rebuild convention as every other data/ file).
    """
    return DATA_DIR / league / "bio"


def bio_doc_path(league: str, player_id: int) -> Path:
    return bio_dir(league) / f"{player_id}.json"


def career_dir(league: str, as_of_season: str) -> Path:
    """Career baseline files are immutable only WITHIN a season: once
    the in-progress season completes, it becomes a prior season and
    every baseline that excluded it is stale (see metrics/career.py).
    Keying the directory by the season a baseline was built "as of"
    makes that rollover automatic -- a new season simply has no
    directory yet, so ensure_career_baselines rebuilds from scratch
    rather than silently reusing last season's numbers.
    """
    return DATA_DIR / league / "career" / as_of_season


def career_doc_path(league: str, as_of_season: str, player_id: int) -> Path:
    return career_dir(league, as_of_season) / f"{player_id}.json"


def team_summary_path(league: str, team: str) -> Path:
    """The home page's team-overview document (2026-12-17, replaces the
    hand-maintained data/lines.yml): leaders and form-tag highlights,
    computed entirely from data this pipeline already writes. Lives
    alongside games_dir, not under players_dir -- it's a team-level
    document, not a per-player one.
    """
    return DATA_DIR / league / team.lower() / "team_summary.json"


def team_record_path(league: str, team: str) -> Path:
    """The team home page's data: league standings (full table + this
    team's own rank context), league-wide team-rate-stat ranks where the
    league's own feed supports them, this team's own recent results and
    upcoming schedule. Separate document from team_summary.json (which is
    player-leader/form-highlight data) -- see metrics/team_record.py.
    """
    return DATA_DIR / league / team.lower() / "team_record.json"
