import copy
import json
import os
import threading

import numpy as np
import pytest

from hoopstats import games
from hoopstats.errors import Invalid
from hoopstats.pipeline import state, tracking
from tests.helpers import setup_game


@pytest.fixture(autouse=True)
def _clear_artifact_cache():
    with tracking._ARTIFACT_CACHE_LOCK:
        tracking._ARTIFACT_CACHE.clear()
    yield
    with tracking._ARTIFACT_CACHE_LOCK:
        tracking._ARTIFACT_CACHE.clear()


def _artifact(tracks=None):
    return tracking.TrackingArtifact(
        fps=10.0,
        width=640,
        height=360,
        frames=50,
        tracks=tracks
        if tracks is not None
        else [
            tracking.ArtifactTrack(
                1,
                "player",
                7,
                [
                    (0.0, 10.0, 20.0, 30.0, 60.0),
                    (0.1, 11.5, 20.25, 31.75, 60.125),
                ],
            ),
            tracking.ArtifactTrack(2, "ball", None, [(0.2, 40.0, 40.0, 44.0, 44.0)]),
            tracking.ArtifactTrack(3, "other", None, []),
        ],
    )


def _write(settings, game_id, artifact=None):
    path = tracking._write_artifact_file(settings, game_id, artifact or _artifact())
    manifest = json.loads(path.read_text())
    sidecar = path.parent / manifest["boxes_file"]
    return path, manifest, sidecar


def _write_v1(settings, game_id, artifact=None):
    artifact = artifact or _artifact()
    path = state.tracking_artifact_path(settings, game_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "fps": artifact.fps,
                "width": artifact.width,
                "height": artifact.height,
                "frames": artifact.frames,
                "tracks": [
                    {
                        "db_track_id": track.db_track_id,
                        "kind": track.kind,
                        "team_id": track.team_id,
                        "boxes": [list(box) for box in track.boxes],
                    }
                    for track in artifact.tracks
                ],
            }
        )
    )
    return path


def _assert_corrupt(settings, game_id):
    with pytest.raises(Invalid, match="tracking artifact is corrupt"):
        tracking.load_artifact(settings, game_id)


def test_load_v1_artifact_fixture(conn, settings):
    g, *_ = setup_game(conn)
    path = state.tracking_artifact_path(settings, g["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "fps": 10.0,
                "width": 640,
                "height": 360,
                "frames": 50,
                "tracks": [
                    {
                        "db_track_id": 1,
                        "kind": "player",
                        "team_id": 7,
                        "boxes": [[0.0, 10, 20, 30, 60], [0.1, 11.5, 20.25, 31.75, 60.125]],
                    },
                    {"db_track_id": 2, "kind": "ball", "team_id": None, "boxes": []},
                ],
            }
        )
    )
    loaded = tracking.load_artifact(settings, g["id"])
    assert loaded is not None
    assert (loaded.fps, loaded.width, loaded.height, loaded.frames) == (10.0, 640, 360, 50)
    assert [t.db_track_id for t in loaded.tracks] == [1, 2]
    assert loaded.tracks[0].kind == "player" and loaded.tracks[0].team_id == 7
    assert loaded.tracks[0].boxes == [
        (0.0, 10.0, 20.0, 30.0, 60.0),
        (0.1, 11.5, 20.25, 31.75, 60.125),
    ]
    assert loaded.tracks[1].boxes == []


def test_v2_roundtrip_exact_tuple_equality_and_sidecar_replacement(conn, settings):
    g, *_ = setup_game(conn)
    original = _artifact()
    path, manifest, sidecar = _write(settings, g["id"], original)
    assert manifest["version"] == 2
    assert manifest["boxes_file"] == sidecar.name
    assert manifest["tracks"][0] == {"db_track_id": 1, "kind": "player", "team_id": 7, "box_count": 2}
    assert sidecar.is_file()
    loaded = tracking.load_artifact(settings, g["id"])
    assert loaded == original
    assert all(type(v) is float for box in loaded.tracks[0].boxes for v in box)
    assert all(type(box) is tuple for t in loaded.tracks for box in t.boxes)

    replacement = _artifact([tracking.ArtifactTrack(9, "player", 8, [(1.0, 0.0, 0.0, 2.0, 2.0)])])
    path2, manifest2, sidecar2 = _write(settings, g["id"], replacement)
    assert path2 == path
    assert sidecar2 != sidecar and sidecar2.is_file()
    assert not sidecar.exists()
    assert len(state.tracking_artifact_sidecar_paths(settings, g["id"])) == 1
    assert tracking.load_artifact(settings, g["id"]) == replacement


def test_v2_corrupt_sidecar_and_manifest_are_invalid(conn, settings):
    g, *_ = setup_game(conn)

    def fresh():
        path, manifest, sidecar = _write(settings, g["id"])
        return path, manifest, sidecar

    path, _, sidecar = fresh()
    sidecar.unlink()
    _assert_corrupt(settings, g["id"])

    path, _, sidecar = fresh()
    sidecar.write_bytes(b"not a numpy file")
    _assert_corrupt(settings, g["id"])

    path, _, sidecar = fresh()
    with sidecar.open("rb") as fh:
        arr = np.load(fh, allow_pickle=False)
    arr[0, 0] = np.nan
    with sidecar.open("wb") as fh:
        np.save(fh, arr, allow_pickle=False)
    _assert_corrupt(settings, g["id"])

    path, _, sidecar = fresh()
    with sidecar.open("rb") as fh:
        arr = np.load(fh, allow_pickle=False)
    with sidecar.open("wb") as fh:
        np.save(fh, arr[:-1], allow_pickle=False)
    _assert_corrupt(settings, g["id"])

    path, _, sidecar = fresh()
    with sidecar.open("rb") as fh:
        arr = np.load(fh, allow_pickle=False)
    with sidecar.open("wb") as fh:
        np.save(fh, arr.astype(np.float32), allow_pickle=False)
    _assert_corrupt(settings, g["id"])

    path, manifest, _ = fresh()
    modified = copy.deepcopy(manifest)
    modified["tracks"][0]["box_count"] = 3
    path.write_text(json.dumps(modified))
    _assert_corrupt(settings, g["id"])

    for field, value in (
        ("kind", "ghost"),
        ("team_id", True),
        ("db_track_id", True),
        ("box_count", -1),
    ):
        path, manifest, _ = fresh()
        modified = copy.deepcopy(manifest)
        modified["tracks"][0][field] = value
        path.write_text(json.dumps(modified))
        _assert_corrupt(settings, g["id"])

    for boxes_file in ("../tracking.boxes.x.npy", "other.npy", None):
        path, manifest, _ = fresh()
        modified = copy.deepcopy(manifest)
        modified["boxes_file"] = boxes_file
        path.write_text(json.dumps(modified))
        _assert_corrupt(settings, g["id"])

    path, manifest, _ = fresh()
    modified = copy.deepcopy(manifest)
    modified["version"] = 3
    path.write_text(json.dumps(modified))
    _assert_corrupt(settings, g["id"])

    path, manifest, _ = fresh()
    modified = copy.deepcopy(manifest)
    del modified["boxes_file"]
    path.write_text(json.dumps(modified))
    _assert_corrupt(settings, g["id"])


def test_write_failure_cleans_new_files_and_preserves_previous_pair(conn, settings, monkeypatch):
    g, *_ = setup_game(conn)
    path, old_manifest, old_sidecar = _write(settings, g["id"])
    old_manifest_text = path.read_text()
    old_sidecar_bytes = old_sidecar.read_bytes()
    replacement = _artifact([tracking.ArtifactTrack(10, "player", 7, [(1.0, 2.0, 3.0, 4.0, 5.0)])])

    def fail_save(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(tracking.np, "save", fail_save)
    with pytest.raises(OSError, match="disk full"):
        tracking._write_artifact_file(settings, g["id"], replacement)
    assert path.read_text() == old_manifest_text
    assert state.tracking_artifact_sidecar_paths(settings, g["id"]) == [old_sidecar]
    assert old_sidecar.read_bytes() == old_sidecar_bytes
    assert list(path.parent.glob(".*.tmp")) == []
    assert tracking.load_artifact(settings, g["id"]) == _artifact()

    monkeypatch.undo()

    def fail_dumps(*args, **kwargs):
        raise ValueError("cannot serialize")

    monkeypatch.setattr(tracking.json, "dumps", fail_dumps)
    with pytest.raises(ValueError, match="cannot serialize"):
        tracking._write_artifact_file(settings, g["id"], replacement)
    assert path.read_text() == old_manifest_text
    assert state.tracking_artifact_sidecar_paths(settings, g["id"]) == [old_sidecar]
    assert old_sidecar.read_bytes() == old_sidecar_bytes
    assert list(path.parent.glob(".*.tmp")) == []
    assert tracking.load_artifact(settings, g["id"]) == _artifact()


def test_large_synthetic_artifact_roundtrip(conn, settings):
    g, *_ = setup_game(conn)
    rng = np.random.default_rng(1234)
    tracks = []
    for i in range(1000):
        values = rng.uniform(0.0, 1920.0, size=(100, 5)).tolist()
        tracks.append(
            tracking.ArtifactTrack(
                db_track_id=i + 1,
                kind="player" if i % 2 else "ball",
                team_id=None if i % 2 else 7,
                boxes=[tuple(box) for box in values],
            )
        )
    artifact = _artifact(tracks)
    path, manifest, sidecar = _write(settings, g["id"], artifact)
    assert manifest["version"] == 2 and len(manifest["tracks"]) == 1000
    loaded = tracking.load_artifact(settings, g["id"])
    assert loaded == artifact


@pytest.mark.parametrize("version", [1, 2])
def test_load_artifact_cache_hit_reuses_parsed_object(conn, settings, monkeypatch, version):
    g, *_ = setup_game(conn)
    if version == 1:
        _write_v1(settings, g["id"])
        loader_name = "_load_v1_artifact"
    else:
        _write(settings, g["id"])
        loader_name = "_load_v2_artifact"
    calls = []
    original = getattr(tracking, loader_name)

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(tracking, loader_name, spy)
    first = tracking.load_artifact(settings, g["id"])
    assert first is not None
    assert len(calls) == 1
    for _ in range(3):
        again = tracking.load_artifact(settings, g["id"])
        assert again is first
    assert len(calls) == 1
    assert len(tracking._ARTIFACT_CACHE) == 1


def test_v1_cache_invalidation_mtime_rewrite_delete_and_corrupt(conn, settings):
    g, *_ = setup_game(conn)
    path = _write_v1(settings, g["id"])
    first = tracking.load_artifact(settings, g["id"])
    assert first is not None
    assert tracking.load_artifact(settings, g["id"]) is first

    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    touched = tracking.load_artifact(settings, g["id"])
    assert touched is not None and touched is not first and touched == first

    replacement = _artifact([tracking.ArtifactTrack(9, "player", 8, [(1.0, 0.0, 0.0, 2.0, 2.0)])])
    _write_v1(settings, g["id"], replacement)
    assert tracking.load_artifact(settings, g["id"]) == replacement

    path.unlink()
    assert tracking.load_artifact(settings, g["id"]) is None
    assert not tracking._ARTIFACT_CACHE

    _write_v1(settings, g["id"], replacement)
    assert tracking.load_artifact(settings, g["id"]) == replacement
    path.write_text("{not json")
    with pytest.raises(Invalid, match="tracking artifact is corrupt"):
        tracking.load_artifact(settings, g["id"])
    assert not tracking._ARTIFACT_CACHE
    _write_v1(settings, g["id"], replacement)
    assert tracking.load_artifact(settings, g["id"]) == replacement


def test_v2_cache_invalidates_on_sidecar_and_manifest_changes(conn, settings):
    g, *_ = setup_game(conn)
    path, _, sidecar = _write(settings, g["id"])
    first = tracking.load_artifact(settings, g["id"])
    assert first is not None
    assert tracking.load_artifact(settings, g["id"]) is first

    sidecar.write_bytes(b"not a numpy file")
    with pytest.raises(Invalid, match="tracking artifact is corrupt"):
        tracking.load_artifact(settings, g["id"])
    assert not tracking._ARTIFACT_CACHE

    _write(settings, g["id"], _artifact([tracking.ArtifactTrack(1, "player", 7, [])]))
    assert tracking.load_artifact(settings, g["id"]) == _artifact([tracking.ArtifactTrack(1, "player", 7, [])])

    sidecar = next(path.parent.glob("tracking.boxes.*.npy"))
    sidecar.unlink()
    with pytest.raises(Invalid, match="tracking artifact is corrupt"):
        tracking.load_artifact(settings, g["id"])
    assert not tracking._ARTIFACT_CACHE

    replacement = _artifact([tracking.ArtifactTrack(2, "ball", None, [(0.2, 40.0, 40.0, 44.0, 44.0)])])
    path, _, sidecar = _write(settings, g["id"], replacement)
    assert tracking.load_artifact(settings, g["id"]) == replacement
    path.write_text("[]")
    with pytest.raises(Invalid, match="tracking artifact is corrupt"):
        tracking.load_artifact(settings, g["id"])
    assert not tracking._ARTIFACT_CACHE


def test_artifact_cache_is_bounded(conn, settings, monkeypatch):
    monkeypatch.setattr(tracking, "_ARTIFACT_CACHE_MAX_ENTRIES", 2)
    g, *_ = setup_game(conn)
    game_ids = [g["id"]]
    for index in range(1, 4):
        game_ids.append(games.create_game(conn, f"G{index}", g["home_team_id"], g["away_team_id"])["id"])
    artifacts = []
    for index, game_id in enumerate(game_ids):
        artifact = _artifact([tracking.ArtifactTrack(index + 1, "player", 7, [(0.0, 1.0, 2.0, 3.0, 4.0)])])
        _write_v1(settings, game_id, artifact)
        artifacts.append(artifact)
        assert tracking.load_artifact(settings, game_id) == artifact
        assert len(tracking._ARTIFACT_CACHE) <= 2
    assert len(tracking._ARTIFACT_CACHE) == 2
    calls = []
    original = tracking._load_v1_artifact

    def spy(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(tracking, "_load_v1_artifact", spy)
    assert tracking.load_artifact(settings, game_ids[0]) == artifacts[0]
    assert len(calls) == 1
    assert len(tracking._ARTIFACT_CACHE) == 2


def test_artifact_cache_threadsafe_hits(conn, settings):
    g, *_ = setup_game(conn)
    _write_v1(settings, g["id"])
    cached = tracking.load_artifact(settings, g["id"])
    assert cached is not None
    workers = 8
    barrier = threading.Barrier(workers)
    errors = []

    def worker():
        try:
            barrier.wait(5)
            for _ in range(20):
                if tracking.load_artifact(settings, g["id"]) is not cached:
                    errors.append("cache miss")
                    return
        except Exception as exc:  # pragma: no cover - failure reporting
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not errors
    assert all(not thread.is_alive() for thread in threads)
    assert len(tracking._ARTIFACT_CACHE) == 1


def test_cached_artifact_survives_reconcile_metadata(conn, settings):
    g, *_ = setup_game(conn)
    _write(settings, g["id"])
    cached = tracking.load_artifact(settings, g["id"])
    assert cached is not None
    snapshot = [(t.db_track_id, t.kind, t.team_id, list(t.boxes)) for t in cached.tracks]
    reconciled = tracking.reconcile_artifact_teams(conn, g["id"], cached)
    assert reconciled is not cached
    assert reconciled.tracks is not cached.tracks
    assert all(new is not old for new, old in zip(reconciled.tracks, cached.tracks, strict=True))
    assert tracking.load_artifact(settings, g["id"]) is cached
    assert [(t.db_track_id, t.kind, t.team_id, list(t.boxes)) for t in cached.tracks] == snapshot
