from __future__ import annotations

from pathlib import Path

import pytest

from wingdex_pipeline import io_paths

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "nhl"


@pytest.fixture
def tmp_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Redirect every derived-data output path at the real repo's
    data/ directory to a throwaway tmp_path, so tests never write into
    the actual committed data/ tree. Schema and league-config paths are
    left pointing at the real repo files -- those are committed inputs,
    fine to read in tests.
    """
    monkeypatch.setattr(io_paths, "DATA_DIR", tmp_path)
    return tmp_path
