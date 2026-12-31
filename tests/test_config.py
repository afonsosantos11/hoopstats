from pathlib import Path

import pytest

from hoopstats.config import Settings
from hoopstats.errors import Invalid

ENV_NAMES = (
    "HOOPSTATS_DATA_DIR",
    "HOOPSTATS_TRACK_FPS",
    "HOOPSTATS_TRACK_BATCH_SIZE",
    "HOOPSTATS_TRACK_CHECKPOINT_INTERVAL_S",
    "HOOPSTATS_TRACK_MODEL",
    "HOOPSTATS_TRACK_IMGSZ",
    "HOOPSTATS_TRACK_BALL_CONF",
    "HOOPSTATS_BALL_MAX_DIST",
    "HOOPSTATS_BALL_MAX_MISSES",
    "HOOPSTATS_MOTION_BALL",
    "HOOPSTATS_TRACK_TENSORRT",
    "HOOPSTATS_SQLITE_WAL_NORMAL",
    "HOOPSTATS_MAX_UPLOAD_BYTES",
)


def test_settings_defaults(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    s = Settings.from_env()
    assert s.data_dir == Path("data")
    assert s.track_fps == 10.0 and s.track_batch_size == 8 and s.track_checkpoint_interval_s == 30.0
    assert s.track_model == "yolo11n.pt"
    assert s.track_imgsz == 640
    assert s.track_ball_conf == 0.1
    assert s.ball_max_center_dist is None
    assert s.ball_max_misses == 3
    assert s.motion_ball is True
    assert s.track_tensorrt is True
    assert s.sqlite_wal_normal is False
    assert s.max_upload_bytes == 10 * 1024 * 1024 * 1024


def test_settings_env_overrides(monkeypatch):
    monkeypatch.setenv("HOOPSTATS_DATA_DIR", "/tmp/hs")
    monkeypatch.setenv("HOOPSTATS_TRACK_FPS", "5")
    monkeypatch.setenv("HOOPSTATS_TRACK_BATCH_SIZE", "16")
    monkeypatch.setenv("HOOPSTATS_TRACK_CHECKPOINT_INTERVAL_S", "60")
    monkeypatch.setenv("HOOPSTATS_TRACK_MODEL", "yolo11s.pt")
    monkeypatch.setenv("HOOPSTATS_TRACK_IMGSZ", "1280")
    monkeypatch.setenv("HOOPSTATS_TRACK_BALL_CONF", "0.08")
    monkeypatch.setenv("HOOPSTATS_BALL_MAX_DIST", "90")
    monkeypatch.setenv("HOOPSTATS_BALL_MAX_MISSES", "5")
    monkeypatch.setenv("HOOPSTATS_MOTION_BALL", "off")
    monkeypatch.setenv("HOOPSTATS_TRACK_TENSORRT", "off")
    monkeypatch.setenv("HOOPSTATS_SQLITE_WAL_NORMAL", "on")
    monkeypatch.setenv("HOOPSTATS_MAX_UPLOAD_BYTES", "1048576")
    s = Settings.from_env()
    assert s.data_dir == Path("/tmp/hs") and s.track_fps == 5.0 and s.track_batch_size == 16
    assert s.track_checkpoint_interval_s == 60.0
    assert s.track_model == "yolo11s.pt"
    assert s.track_imgsz == 1280
    assert s.track_ball_conf == 0.08
    assert s.ball_max_center_dist == 90.0
    assert s.ball_max_misses == 5
    assert s.motion_ball is False
    assert s.track_tensorrt is False
    assert s.sqlite_wal_normal is True
    assert s.max_upload_bytes == 1048576


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "abc"])
def test_settings_rejects_bad_track_fps(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_TRACK_FPS", value)
    with pytest.raises(Invalid):
        Settings.from_env()


@pytest.mark.parametrize("value", ["0", "-3", "2.5"])
def test_settings_rejects_bad_batch_size(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_TRACK_BATCH_SIZE", value)
    with pytest.raises(Invalid):
        Settings.from_env()


@pytest.mark.parametrize("value", ["0", "-1", "2.5", "abc"])
def test_settings_rejects_bad_max_upload_bytes(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_MAX_UPLOAD_BYTES", value)
    with pytest.raises(Invalid):
        Settings.from_env()


@pytest.mark.parametrize("value", [0, True])
def test_settings_rejects_nonpositive_max_upload_bytes_directly(tmp_path, value):
    with pytest.raises(Invalid, match="max_upload_bytes must be a positive integer"):
        Settings(data_dir=tmp_path, max_upload_bytes=value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("HOOPSTATS_TRACK_MODEL", "best"),
        ("HOOPSTATS_TRACK_MODEL", "../yolo11s.pt"),
        ("HOOPSTATS_TRACK_MODEL", "yolo 11s.pt"),
        ("HOOPSTATS_TRACK_MODEL", ".pt"),
        ("HOOPSTATS_TRACK_IMGSZ", "31"),
        ("HOOPSTATS_TRACK_IMGSZ", "4097"),
        ("HOOPSTATS_TRACK_IMGSZ", "640.5"),
        ("HOOPSTATS_TRACK_BALL_CONF", "0"),
        ("HOOPSTATS_TRACK_BALL_CONF", "1.01"),
        ("HOOPSTATS_BALL_MAX_DIST", "0"),
        ("HOOPSTATS_BALL_MAX_MISSES", "0"),
    ],
)
def test_settings_rejects_bad_detector_tuning(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(Invalid):
        Settings.from_env()


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", " On "])
def test_settings_motion_ball_truthy(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_MOTION_BALL", value)
    assert Settings.from_env().motion_ball is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", " Off "])
def test_settings_motion_ball_falsy(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_MOTION_BALL", value)
    assert Settings.from_env().motion_ball is False


@pytest.mark.parametrize("value", ["", "   "])
def test_settings_motion_ball_blank_uses_default(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_MOTION_BALL", value)
    assert Settings.from_env().motion_ball is True


@pytest.mark.parametrize("value", ["maybe"])
def test_settings_motion_ball_rejects_bad(monkeypatch, value):
    monkeypatch.setenv("HOOPSTATS_MOTION_BALL", value)
    with pytest.raises(Invalid):
        Settings.from_env()


def test_settings_sqlite_wal_normal_env(monkeypatch):
    monkeypatch.setenv("HOOPSTATS_SQLITE_WAL_NORMAL", "true")
    assert Settings.from_env().sqlite_wal_normal is True
    monkeypatch.setenv("HOOPSTATS_SQLITE_WAL_NORMAL", "off")
    assert Settings.from_env().sqlite_wal_normal is False
    monkeypatch.setenv("HOOPSTATS_SQLITE_WAL_NORMAL", "maybe")
    with pytest.raises(Invalid):
        Settings.from_env()
