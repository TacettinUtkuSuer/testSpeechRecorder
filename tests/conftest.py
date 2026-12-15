import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("TESTLOGLAYICI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TESTLOGLAYICI_RECORD_DIR", str(tmp_path / "kayitlar"))
    monkeypatch.setenv("TESTLOGLAYICI_FAKE_AUDIO", "1")
    yield tmp_path
