from pathlib import Path

import pytest

from hoopstats.config import Settings
from hoopstats.errors import Invalid


def test_settings_defaults(monkeypatch):
    for name in ("HOOPSTATS_DATA_DIR", "HOOPSTATS_TRACK_FPS", "HOOPSTATS_TRACK_BATCH_SIZE"):
        monkeypatch.delenv(name, raising=False)
    s = Settings.from_env()
    assert s.data_dir == Path("data")
    assert s.track_fps == 10.0 and s.track_batch_size == 8


def test_settings_env_overrides(monkeypatch):
    monkeypatch.setenv("HOOPSTATS_DATA_DIR", "/tmp/hs")
    monkeypatch.setenv("HOOPSTATS_TRACK_FPS", "5")
    monkeypatch.setenv("HOOPSTATS_TRACK_BATCH_SIZE", "16")
    s = Settings.from_env()
    assert s.data_dir == Path("/tmp/hs") and s.track_fps == 5.0 and s.track_batch_size == 16


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "abc"])
def test_settings_rejects_bad_track_fps(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_TRACK_FPS", value)
    with pytest.raises(Invalid):
        Settings.from_env()


@pytest.mark.parametrize("value", ["0", "-3", "2.5", "abc"])
def test_settings_rejects_bad_batch_size(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_TRACK_BATCH_SIZE", value)
    with pytest.raises(Invalid):
        Settings.from_env()
