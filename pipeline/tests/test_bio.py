from __future__ import annotations

import json
from pathlib import Path

from wingdex_pipeline.io_paths import bio_doc_path
from wingdex_pipeline.metrics.bio import ensure_nhl_bio, ensure_pwhl_bio
from wingdex_pipeline.models import BioFields
from wingdex_pipeline.sources.nhl import (
    FetchedPlayerLanding,
    FetchedRoster,
    parse_landing_bio,
    parse_roster_bio,
)
from wingdex_pipeline.sources.pwhl import (
    FetchedPlayerProfile,
    _parse_height_to_inches,
    _parse_weight_lb,
    parse_profile_bio,
)


class TestParseRosterBio:
    def test_resolves_every_player_across_all_three_groups(self) -> None:
        fetched = FetchedRoster(
            data={
                "forwards": [{"id": 1, "heightInInches": 73, "weightInPounds": 200, "shootsCatches": "L"}],
                "defensemen": [{"id": 2, "heightInInches": 75, "weightInPounds": 224, "shootsCatches": "L"}],
                "goalies": [{"id": 3, "heightInInches": 75, "weightInPounds": 209, "shootsCatches": "L"}],
            },
            raw_bytes=b"{}",
            source_endpoint="https://api-web.nhle.com/v1/roster/DET/current",
        )
        result = parse_roster_bio(fetched)
        assert result[1] == BioFields(height_in=73, weight_lb=200, shoots_catches="L")
        assert result[2] == BioFields(height_in=75, weight_lb=224, shoots_catches="L")
        assert result[3] == BioFields(height_in=75, weight_lb=209, shoots_catches="L")

    def test_a_player_not_in_the_roster_response_is_simply_absent(self) -> None:
        fetched = FetchedRoster(
            data={"forwards": [], "defensemen": [], "goalies": []}, raw_bytes=b"{}", source_endpoint="x"
        )
        assert parse_roster_bio(fetched) == {}


class TestParseLandingBio:
    def test_reads_bio_fields_off_the_top_level_response(self) -> None:
        fetched = FetchedPlayerLanding(
            data={"heightInInches": 76, "weightInPounds": 221, "shootsCatches": "R"},
            raw_bytes=b"{}",
            source_endpoint="https://api-web.nhle.com/v1/player/8481523/landing",
        )
        assert parse_landing_bio(fetched) == BioFields(height_in=76, weight_lb=221, shoots_catches="R")


class TestParseHeightToInches:
    def test_real_observed_shape(self) -> None:
        assert _parse_height_to_inches("5'2\"") == 62

    def test_missing_or_malformed_is_none_not_a_guess(self) -> None:
        assert _parse_height_to_inches(None) is None
        assert _parse_height_to_inches("") is None
        assert _parse_height_to_inches("tall") is None


class TestParseWeightLb:
    def test_the_zero_sentinel_means_unknown_not_a_real_weight(self) -> None:
        assert _parse_weight_lb("0") is None
        assert _parse_weight_lb(0) is None
        assert _parse_weight_lb(None) is None
        assert _parse_weight_lb("") is None

    def test_a_real_weight_parses_to_int(self) -> None:
        assert _parse_weight_lb("165") == 165


class TestParseProfileBio:
    def test_real_observed_cayla_barnes_shape(self) -> None:
        # Real response, captured live 2026-12-23 (player_id 196).
        fetched = FetchedPlayerProfile(
            data={
                "SiteKit": {
                    "Player": {
                        "height": "5'2\"",
                        "weight": "0",
                        "shoots": "R",
                        "catches": "",
                    }
                }
            },
            raw_bytes=b"{}",
            source_endpoint="https://lscluster.hockeytech.com/feed/index.php",
        )
        assert parse_profile_bio(fetched) == BioFields(height_in=62, weight_lb=None, shoots_catches="R")

    def test_a_goalie_uses_catches_instead_of_shoots(self) -> None:
        fetched = FetchedPlayerProfile(
            data={"SiteKit": {"Player": {"height": "5'9\"", "weight": "150", "shoots": "", "catches": "L"}}},
            raw_bytes=b"{}",
            source_endpoint="x",
        )
        assert parse_profile_bio(fetched) == BioFields(height_in=69, weight_lb=150, shoots_catches="L")

    def test_missing_player_object_resolves_to_all_null_not_a_crash(self) -> None:
        fetched = FetchedPlayerProfile(data={"SiteKit": {}}, raw_bytes=b"{}", source_endpoint="x")
        assert parse_profile_bio(fetched) == BioFields(height_in=None, weight_lb=None, shoots_catches=None)


class TestEnsureNhlBio:
    def test_resolves_from_roster_and_writes_a_file(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_roster(self, team: str) -> FetchedRoster:
                return FetchedRoster(
                    data={
                        "forwards": [
                            {"id": 100, "heightInInches": 73, "weightInPounds": 200, "shootsCatches": "L"}
                        ],
                        "defensemen": [],
                        "goalies": [],
                    },
                    raw_bytes=b"{}",
                    source_endpoint="https://api-web.nhle.com/v1/roster/DET/current",
                )

            def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
                raise AssertionError("should never be called -- roster already resolved this player")

        result = ensure_nhl_bio(
            StubSource(), team="DET", tracked_player_ids=[100], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[100] == BioFields(height_in=73, weight_lb=200, shoots_catches="L")
        assert bio_doc_path("nhl", 100).exists()

    def test_a_roster_fetch_failure_is_non_blocking_and_falls_back_to_landing(
        self, tmp_data_dir: Path
    ) -> None:
        class StubSource:
            def get_roster(self, team: str) -> FetchedRoster:
                raise RuntimeError("simulated operational failure")

            def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
                assert player_id == 500
                return FetchedPlayerLanding(
                    data={"heightInInches": 71, "weightInPounds": 190, "shootsCatches": "R"},
                    raw_bytes=b"{}",
                    source_endpoint="https://api-web.nhle.com/v1/player/500/landing",
                )

        result = ensure_nhl_bio(
            StubSource(), team="DET", tracked_player_ids=[500], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[500] == BioFields(height_in=71, weight_lb=190, shoots_catches="R")

    def test_a_player_missing_from_roster_falls_back_to_landing(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_roster(self, team: str) -> FetchedRoster:
                return FetchedRoster(
                    data={"forwards": [], "defensemen": [], "goalies": []},
                    raw_bytes=b"{}",
                    source_endpoint="x",
                )

            def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
                assert player_id == 200
                return FetchedPlayerLanding(
                    data={"heightInInches": 70, "weightInPounds": 180, "shootsCatches": "R"},
                    raw_bytes=b"{}",
                    source_endpoint="https://api-web.nhle.com/v1/player/200/landing",
                )

        result = ensure_nhl_bio(
            StubSource(), team="DET", tracked_player_ids=[200], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[200] == BioFields(height_in=70, weight_lb=180, shoots_catches="R")
        assert bio_doc_path("nhl", 200).exists()

    def test_landing_fallback_respects_the_per_run_call_cap(self, tmp_data_dir: Path) -> None:
        calls = []

        class StubSource:
            def get_roster(self, team: str) -> FetchedRoster:
                return FetchedRoster(
                    data={"forwards": [], "defensemen": [], "goalies": []},
                    raw_bytes=b"{}",
                    source_endpoint="x",
                )

            def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
                calls.append(player_id)
                return FetchedPlayerLanding(
                    data={"heightInInches": 70, "weightInPounds": 180, "shootsCatches": "R"},
                    raw_bytes=b"{}",
                    source_endpoint="x",
                )

        result = ensure_nhl_bio(
            StubSource(),
            team="DET",
            tracked_player_ids=[1, 2, 3],
            fetched_at="2026-12-23T00:00:00+00:00",
            max_landing_calls=2,
        )
        assert len(calls) == 2
        resolved = [pid for pid, bio in result.items() if bio.height_in is not None]
        unresolved = [pid for pid, bio in result.items() if bio.height_in is None]
        assert len(resolved) == 2
        assert len(unresolved) == 1
        assert result[unresolved[0]] == BioFields(height_in=None, weight_lb=None, shoots_catches=None)

    def test_an_existing_bio_file_is_never_refetched(self, tmp_data_dir: Path) -> None:
        path = bio_doc_path("nhl", 300)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(
                {
                    "schema_version": 21,
                    "league": "nhl",
                    "player_id": 300,
                    "height_in": 74,
                    "weight_lb": 210,
                    "shoots_catches": "L",
                    "source": "roster",
                    "fetched_at": "2026-01-01T00:00:00+00:00",
                },
                f,
            )

        class ExplodingSource:
            def get_roster(self, team: str) -> FetchedRoster:
                raise AssertionError("should never be called for an already-fetched player")

            def get_player_landing(self, player_id: int) -> FetchedPlayerLanding:
                raise AssertionError("should never be called for an already-fetched player")

        result = ensure_nhl_bio(
            ExplodingSource(), team="DET", tracked_player_ids=[300], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[300] == BioFields(height_in=74, weight_lb=210, shoots_catches="L")


class TestEnsurePwhlBio:
    def test_resolves_from_profile_and_writes_a_file(self, tmp_data_dir: Path) -> None:
        class StubSource:
            def get_player_profile(self, player_id: str) -> FetchedPlayerProfile:
                assert player_id == "196"
                return FetchedPlayerProfile(
                    data={
                        "SiteKit": {
                            "Player": {"height": "5'2\"", "weight": "0", "shoots": "R", "catches": ""}
                        }
                    },
                    raw_bytes=b"{}",
                    source_endpoint="x",
                )

        result = ensure_pwhl_bio(
            StubSource(), tracked_player_ids=[196], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[196] == BioFields(height_in=62, weight_lb=None, shoots_catches="R")
        assert bio_doc_path("pwhl", 196).exists()

    def test_profile_fetch_respects_the_per_run_call_cap(self, tmp_data_dir: Path) -> None:
        calls = []

        class StubSource:
            def get_player_profile(self, player_id: str) -> FetchedPlayerProfile:
                calls.append(player_id)
                return FetchedPlayerProfile(
                    data={
                        "SiteKit": {
                            "Player": {"height": "5'9\"", "weight": "150", "shoots": "R", "catches": ""}
                        }
                    },
                    raw_bytes=b"{}",
                    source_endpoint="x",
                )

        result = ensure_pwhl_bio(
            StubSource(),
            tracked_player_ids=[1, 2, 3, 4],
            fetched_at="2026-12-23T00:00:00+00:00",
            max_profile_calls=3,
        )
        assert len(calls) == 3
        unresolved = [pid for pid, bio in result.items() if bio.height_in is None]
        assert len(unresolved) == 1

    def test_a_fetch_failure_is_non_blocking(self, tmp_data_dir: Path) -> None:
        class ExplodingSource:
            def get_player_profile(self, player_id: str) -> FetchedPlayerProfile:
                raise RuntimeError("simulated operational failure")

        result = ensure_pwhl_bio(
            ExplodingSource(), tracked_player_ids=[196], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[196] == BioFields(height_in=None, weight_lb=None, shoots_catches=None)
        assert not bio_doc_path("pwhl", 196).exists()

    def test_an_existing_bio_file_is_never_refetched(self, tmp_data_dir: Path) -> None:
        path = bio_doc_path("pwhl", 400)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(
                {
                    "schema_version": 21,
                    "league": "pwhl",
                    "player_id": 400,
                    "height_in": 65,
                    "weight_lb": 160,
                    "shoots_catches": "L",
                    "source": "profile",
                    "fetched_at": "2026-01-01T00:00:00+00:00",
                },
                f,
            )

        class ExplodingSource:
            def get_player_profile(self, player_id: str) -> FetchedPlayerProfile:
                raise AssertionError("should never be called for an already-fetched player")

        result = ensure_pwhl_bio(
            ExplodingSource(), tracked_player_ids=[400], fetched_at="2026-12-23T00:00:00+00:00"
        )
        assert result[400] == BioFields(height_in=65, weight_lb=160, shoots_catches="L")
