import itertools
import shutil
import subprocess
import threading

import pytest

from hoopstats.api import games as games_api

JPEG = b"\xff\xd8fake-poster\xff\xd9"
_names = itertools.count(1)


@pytest.fixture(autouse=True)
def _clear_poster_cache():
    games_api._POSTER_CACHE.clear()
    games_api._POSTER_CACHE_BYTES = 0
    yield
    games_api._POSTER_CACHE.clear()
    games_api._POSTER_CACHE_BYTES = 0


def _game(client):
    n = next(_names)
    home = client.post("/api/teams", json={"name": f"H{n}"}).json()
    away = client.post("/api/teams", json={"name": f"A{n}"}).json()
    return client.post(
        "/api/games",
        json={"title": "G", "home_team_id": home["id"], "away_team_id": away["id"]},
    ).json()


def _game_with_video(client, settings, data=b"video"):
    game = _game(client)
    r = client.post(f"/api/games/{game['id']}/video", files={"file": ("clip.mp4", data, "video/mp4")})
    assert r.status_code == 200
    return game["id"], settings.data_dir / r.json()["video_path"]


def test_frame_t_validation(client, settings, monkeypatch):
    gid, _ = _game_with_video(client, settings)
    monkeypatch.setattr(games_api.subprocess, "run", lambda *a, **k: pytest.fail("ffmpeg should not run"))
    url = f"/api/games/{gid}/frame.jpg"
    for params in (
        {},
        {"t": ""},
        {"t": "abc"},
        {"t": "true"},
        {"t": "-0.01"},
        {"t": "nan"},
        {"t": "inf"},
        {"t": "-inf"},
    ):
        r = client.get(url, params=params)
        assert r.status_code == 422, (params, r.status_code, r.text)


def test_frame_missing_game_and_video(client, settings, monkeypatch):
    monkeypatch.setattr(games_api.subprocess, "run", lambda *a, **k: pytest.fail("ffmpeg should not run"))
    assert client.get("/api/games/999/frame.jpg", params={"t": 0}).status_code == 404
    game = _game(client)
    assert client.get(f"/api/games/{game['id']}/frame.jpg", params={"t": 0}).status_code == 404
    gid, path = _game_with_video(client, settings)
    path.unlink()
    assert client.get(f"/api/games/{gid}/frame.jpg", params={"t": 0}).status_code == 404


def test_frame_extracts_jpeg_with_safe_args(client, settings, monkeypatch):
    gid, path = _game_with_video(client, settings)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout=JPEG, stderr=b"")

    monkeypatch.setattr(games_api.subprocess, "run", fake_run)
    r = client.get(f"/api/games/{gid}/frame.jpg", params={"t": 1.24})
    assert r.status_code == 200 and r.content == JPEG
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, max-age=0, must-revalidate"
    assert r.headers["etag"].startswith('"')
    conditioned = client.get(
        f"/api/games/{gid}/frame.jpg", params={"t": 1.24}, headers={"If-None-Match": r.headers["etag"]}
    )
    assert conditioned.status_code == 304 and len(calls) == 1
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd == [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        "1.250",
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        "scale='min(960,iw)':-2",
        "-q:v",
        "5",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-",
    ]
    assert kwargs == {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "timeout": 3.0,
        "check": False,
    }


def test_frame_cache_hit_and_invalidation(client, settings, monkeypatch):
    gid, path = _game_with_video(client, settings)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"\xff\xd8" + str(len(calls)).encode() + b"\xff\xd9")

    monkeypatch.setattr(games_api.subprocess, "run", fake_run)
    url = f"/api/games/{gid}/frame.jpg"
    first = client.get(url, params={"t": 1.24})
    hit = client.get(url, params={"t": 1.26})
    other = client.get(url, params={"t": 2.0})
    assert len(calls) == 2
    assert first.content == hit.content and first.content != other.content
    path.write_bytes(b"replacement-video")
    replaced = client.get(url, params={"t": 1.25})
    assert len(calls) == 3 and replaced.content != first.content


def test_frame_cache_bounds_entries(client, settings, monkeypatch):
    gid, _ = _game_with_video(client, settings)
    monkeypatch.setattr(games_api, "_POSTER_MAX_ENTRIES", 2)
    calls = 0

    def fake_run(cmd, **kwargs):
        nonlocal calls
        calls += 1
        return subprocess.CompletedProcess(cmd, 0, stdout=JPEG, stderr=b"")

    monkeypatch.setattr(games_api.subprocess, "run", fake_run)
    url = f"/api/games/{gid}/frame.jpg"
    for t in (0, 1, 2):
        assert client.get(url, params={"t": t}).content == JPEG
    assert calls == 3
    assert len(games_api._POSTER_CACHE) == 2
    assert games_api._POSTER_CACHE_BYTES == 2 * len(JPEG)
    client.get(url, params={"t": 0})
    assert calls == 4
    assert len(games_api._POSTER_CACHE) == 2
    assert games_api._POSTER_CACHE_BYTES == 2 * len(JPEG)


def test_frame_cache_keeps_more_than_64_frames_within_byte_budget():
    keys = [("/tmp/video.mp4", 1, 1000, f"{i:.2f}") for i in range(70)]
    for key in keys:
        games_api._poster_cache_put(key, JPEG)
    assert len(games_api._POSTER_CACHE) == 70
    assert games_api._POSTER_CACHE_BYTES == 70 * len(JPEG)
    assert all(games_api._poster_cache_get(key) == JPEG for key in keys)


def test_frame_cache_bounds_bytes(client, settings, monkeypatch):
    gid, _ = _game_with_video(client, settings)
    max_bytes = len(JPEG) * 2 + 5
    monkeypatch.setattr(games_api, "_POSTER_MAX_BYTES", max_bytes)
    calls = 0

    def fake_run(cmd, **kwargs):
        nonlocal calls
        calls += 1
        return subprocess.CompletedProcess(cmd, 0, stdout=JPEG, stderr=b"")

    monkeypatch.setattr(games_api.subprocess, "run", fake_run)
    url = f"/api/games/{gid}/frame.jpg"
    for t in (0, 1, 2):
        assert client.get(url, params={"t": t}).status_code == 200
    assert calls == 3
    assert len(games_api._POSTER_CACHE) == 2
    assert games_api._POSTER_CACHE_BYTES == 2 * len(JPEG) <= max_bytes
    monkeypatch.setattr(games_api, "_POSTER_MAX_BYTES", len(JPEG) - 1)
    games_api._POSTER_CACHE.clear()
    games_api._POSTER_CACHE_BYTES = 0
    assert client.get(url, params={"t": 3}).content == JPEG
    assert not games_api._POSTER_CACHE and games_api._POSTER_CACHE_BYTES == 0


def test_frame_concurrency_limit_and_busy_fallback(client, settings, monkeypatch):
    gid, path = _game_with_video(client, settings)
    lock = threading.Lock()
    both = threading.Event()
    release = threading.Event()
    state = {"active": 0, "calls": 0}

    def fake_run(cmd, **kwargs):
        with lock:
            state["active"] += 1
            state["calls"] += 1
            if state["active"] == 2:
                both.set()
        release.wait(5)
        with lock:
            state["active"] -= 1
        return subprocess.CompletedProcess(cmd, 0, stdout=JPEG, stderr=b"")

    monkeypatch.setattr(games_api.subprocess, "run", fake_run)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(games_api._extract_poster_jpeg(path, 1.0))) for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    try:
        assert both.wait(5)
        r = client.get(f"/api/games/{gid}/frame.jpg", params={"t": 5.0})
        assert r.status_code == 200 and r.content == games_api._POSTER_FALLBACK_JPEG
        assert state["calls"] == 2
    finally:
        release.set()
        for thread in threads:
            thread.join(5)
    assert results == [JPEG, JPEG]
    assert state["active"] == 0


@pytest.mark.parametrize("failure", ["timeout", "missing_binary", "nonzero", "non_jpeg", "empty"])
def test_frame_extraction_failure_falls_back_without_caching(client, settings, monkeypatch, failure):
    gid, _ = _game_with_video(client, settings)
    calls = 0

    def fake_run(cmd, **kwargs):
        nonlocal calls
        calls += 1
        if failure == "timeout":
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        if failure == "missing_binary":
            raise FileNotFoundError("ffmpeg")
        if failure == "nonzero":
            return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"bad")
        if failure == "non_jpeg":
            return subprocess.CompletedProcess(cmd, 0, stdout=b"notjpeg", stderr=b"")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(games_api.subprocess, "run", fake_run)
    url = f"/api/games/{gid}/frame.jpg"
    first = client.get(url, params={"t": 1.0})
    second = client.get(url, params={"t": 1.0}, headers={"If-None-Match": '"stale"'})
    for r in (first, second):
        assert r.status_code == 200 and r.content == games_api._POSTER_FALLBACK_JPEG
        assert r.headers["content-type"] == "image/jpeg"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["cache-control"] == "no-store"
        assert "etag" not in r.headers
    assert calls == 2
    assert not games_api._POSTER_CACHE and games_api._POSTER_CACHE_BYTES == 0
    assert games_api._POSTER_FALLBACK_JPEG.startswith(b"\xff\xd8")
    assert games_api._POSTER_FALLBACK_JPEG.endswith(b"\xff\xd9")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_frame_real_ffmpeg_extracts_scaled_jpeg(client, settings, tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=5:duration=2",
            "-c:v",
            "mpeg4",
            "-q:v",
            "2",
            str(src),
        ],
        check=True,
    )
    gid, _ = _game_with_video(client, settings, data=src.read_bytes())
    url = f"/api/games/{gid}/frame.jpg"
    r = client.get(url, params={"t": 0.5})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content.startswith(b"\xff\xd8") and r.content.endswith(b"\xff\xd9")
    assert r.content != games_api._POSTER_FALLBACK_JPEG and len(r.content) > 1000
    assert client.get(url, params={"t": 0.5}).content == r.content
