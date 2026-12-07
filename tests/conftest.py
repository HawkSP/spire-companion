"""Shared test setup.

The tests run against the bundled demo run (demo/), never your own save. Tests that need game data (cards, enemies,
events) are marked `game`: they run on a PC with Slay the Spire 2 installed and are skipped everywhere else, including
on GitHub. Set STS2_NO_GAME=1 to skip them on purpose (that is what GitHub's checks see).
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["STS2_DEMO"] = "1"             # demo/current_run.save and demo/history, not your saves
os.environ.setdefault("STS_ENGINE", "cpython")

import sts_paths  # noqa: E402

if os.environ.get("STS2_NO_GAME"):
    sts_paths.find_game_dir = lambda: None


def _game_data():
    if os.environ.get("STS2_NO_GAME") or not sts_paths.find_game_dir():
        return None
    try:
        import sts_gamedata as G
        return G.load(lambda *a: None)
    except Exception:
        return None


_GD = _game_data()


def pytest_collection_modifyitems(config, items):
    if _GD:
        return
    skip = pytest.mark.skip(reason="needs Slay the Spire 2 installed")
    for item in items:
        if "game" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def gd():
    return _GD


@pytest.fixture
def fast(monkeypatch):
    """Few fights and the quickest bot, so a simulation test takes seconds. Your settings file is not touched."""
    import sts_config as CFG
    monkeypatch.setattr(CFG, "precision", lambda: 0.05)
    monkeypatch.setattr(CFG, "beam", lambda: 0)
    monkeypatch.setattr(CFG, "screening", lambda: True)
    monkeypatch.setattr(CFG, "threads", lambda: 2)


@pytest.fixture(scope="session")
def demo_save():
    import sts_save_reader as R
    return R.load_save(R.find_current_save())


def pytest_sessionfinish(session, exitstatus):
    try:
        import sts_pool
        sts_pool.shutdown()
    except Exception:
        pass
