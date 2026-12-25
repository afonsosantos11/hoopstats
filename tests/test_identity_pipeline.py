import stat
import subprocess

import numpy as np
import pytest

from hoopstats import games, rosters, tracks
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline import identity, state, tracking

TSV = """level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext
5\t1\t1\t1\t1\t1\t10\t10\t20\t30\t91\t23
"""


def _fake_tesseract(tmp_path, output: str, exit_code: int = 0):
    script = tmp_path / "fake-tesseract"
    script.write_text(f"#!/usr/bin/env bash\ncat <<'EOF'\n{output}EOF\nexit {exit_code}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def _setup(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p1 = rosters.add_player(conn, h["id"], "Ana", "23")
    p2 = rosters.add_player(conn, a["id"], "Bea", "11")
    return g, h, a, p1, p2


def _track_with_reads(conn, game_id, team_id, reads):
    tr = tracks.create_track(conn, game_id, "player", 0, 100, team_id=team_id)
    identity.store_jersey_reads(
        conn,
        game_id,
        [{"track_id": tr["id"], "number": n, "confidence": c, "at_s": t} for n, c, t in reads],
    )
    return tr


def test_tesseract_reader_parses_tsv(tmp_path):
    reader = identity.TesseractJerseyReader(_fake_tesseract(tmp_path, TSV))
    assert reader.available is True
    got = reader.read(np.zeros((40, 30, 3), np.uint8))
    assert got.number == "23" and got.confidence == pytest.approx(0.91)


def test_tesseract_reader_noise_and_failure(tmp_path):
    bad = _fake_tesseract(tmp_path, "level\tpage_num\n5\t1\n")
    assert identity.TesseractJerseyReader(bad).read(np.zeros((30, 30, 3), np.uint8)) is None
    noisy = _fake_tesseract(tmp_path, TSV.replace("\t23\n", "\tAB\n"))
    assert identity.TesseractJerseyReader(noisy).read(np.zeros((30, 30, 3), np.uint8)) is None
    failing = _fake_tesseract(tmp_path, TSV, exit_code=1)
    assert identity.TesseractJerseyReader(failing).read(np.zeros((30, 30, 3), np.uint8)) is None
    assert identity.TesseractJerseyReader("/nonexistent/tesseract").read(np.zeros((30, 30, 3), np.uint8)) is None


def test_default_reader_choice(monkeypatch):
    monkeypatch.setattr(identity.shutil, "which", lambda name: None)
    assert isinstance(identity.default_jersey_reader(), identity.NullJerseyReader)
    monkeypatch.setattr(identity.shutil, "which", lambda name: "/usr/bin/tesseract")
    assert isinstance(identity.default_jersey_reader(), identity.TesseractJerseyReader)
    monkeypatch.setenv("HOOPSTATS_TESSERACT_BIN", "/nonexistent/tesseract")
    assert isinstance(identity.default_jersey_reader(), identity.NullJerseyReader)
    monkeypatch.delenv("HOOPSTATS_TESSERACT_BIN")
    assert identity.NullJerseyReader().read(np.zeros((5, 5, 3), np.uint8)) is None


def test_store_jersey_reads_validation(conn):
    g, h, a, p1, p2 = _setup(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=h["id"])
    ok = identity.store_jersey_reads(
        conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": 1.0}]
    )
    assert ok == 1
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn, g["id"], [{"track_id": tr["id"], "number": "123", "confidence": 0.9, "at_s": 1.0}]
        )
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 1.5, "at_s": 1.0}]
        )
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": -1}]
        )
    other = games.create_game(conn, "G2", h["id"], a["id"])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn, other["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": 1.0}]
        )
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn,
            g["id"],
            [
                {"track_id": tr["id"], "number": "24", "confidence": 0.9, "at_s": 2.0},
                {"track_id": tr["id"], "number": "bad", "confidence": 0.9, "at_s": 3.0},
            ],
        )
    assert len(identity.list_jersey_reads(conn, g["id"])) == 1


def test_auto_assign_unique_and_ambiguous(conn):
    g, h, a, p1, p2 = _setup(conn)
    t_home = _track_with_reads(conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.9, 3.0)])
    t_away = _track_with_reads(conn, g["id"], a["id"], [("11", 0.92, 1.0)])
    # unique jersey number overrides a wrong team guess from colour clustering
    t_swapped = _track_with_reads(conn, g["id"], a["id"], [("23", 0.93, 1.0)])
    # number 7 on both teams: ambiguous unless the track team resolves it
    rosters.add_player(conn, h["id"], "Dee", "7")
    rosters.add_player(conn, a["id"], "Eve", "7")
    t_ambiguous = _track_with_reads(conn, g["id"], None, [("7", 0.95, 1.0), ("7", 0.9, 2.0)])
    t_team_resolved = _track_with_reads(conn, g["id"], a["id"], [("7", 0.95, 1.0)])
    t_low_conf = _track_with_reads(conn, g["id"], h["id"], [("23", 0.5, 1.0)])
    t_low_share = _track_with_reads(
        conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.9, 2.0), ("24", 0.9, 3.0), ("25", 0.9, 4.0)]
    )
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 4, "unresolved": 3}
    assert identity.auto_assign_identities(conn, g["id"]) == {"assigned": 0, "unresolved": 3}
    tracks_by_id = {t["id"]: t for t in tracks.list_tracks(conn, g["id"])}
    eve = [p for p in rosters.get_team(conn, a["id"])["players"] if p["number"] == "7"][0]
    assert tracks_by_id[t_home["id"]]["segments"][0]["player_id"] == p1["id"]
    assert tracks_by_id[t_away["id"]]["segments"][0]["player_id"] == p2["id"]
    assert tracks_by_id[t_swapped["id"]]["segments"][0]["player_id"] == p1["id"]
    assert tracks_by_id[t_swapped["id"]]["team_id"] == h["id"]  # corrected to the player's team
    assert tracks_by_id[t_ambiguous["id"]]["segments"][0]["player_id"] is None
    assert tracks_by_id[t_team_resolved["id"]]["segments"][0]["player_id"] == eve["id"]
    assert tracks_by_id[t_low_conf["id"]]["segments"][0]["player_id"] is None
    assert tracks_by_id[t_low_share["id"]]["segments"][0]["player_id"] is None


def test_record_reads_from_tracks(conn):
    g, h, a, p1, p2 = _setup(conn)

    class Reader:
        available = True

        def read(self, crop):
            return identity.JerseyReading("23", 0.9) if crop.mean() > 100 else None

    t_player = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    t_ball = tracks.create_track(conn, g["id"], "ball", 0, 10)
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=1,
        tracks=[
            tracking.TrackedTrack(
                kind="player",
                boxes=[(0.0, 0, 0, 10, 10)],
                color_samples=[],
                crops=[(0.0, np.full((8, 8, 3), 200, np.uint8))],
                team_id=h["id"],
                db_track_id=t_player["id"],
            ),
            tracking.TrackedTrack(
                kind="ball",
                boxes=[(0.0, 0, 0, 10, 10)],
                color_samples=[],
                crops=[(0.0, np.full((8, 8, 3), 200, np.uint8))],
                team_id=None,
                db_track_id=t_ball["id"],
            ),
        ],
    )
    assert identity.record_reads_from_tracks(conn, g["id"], result, Reader()) == 1
    reads = identity.list_jersey_reads(conn, g["id"])
    assert len(reads) == 1 and reads[0]["track_id"] == t_player["id"] and reads[0]["number"] == "23"
    assert identity.auto_assign_identities(conn, g["id"]) == {"assigned": 1, "unresolved": 0}


def test_record_reads_concurrent_with_progress_and_validation(conn):
    g, h, a, p1, p2 = _setup(conn)

    class Reader:
        available = True

        def read(self, crop):
            return identity.JerseyReading("23", 0.9) if crop.mean() > 100 else None

    t1 = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    t2 = tracks.create_track(conn, g["id"], "player", 10, 20, team_id=a["id"])
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=1,
        tracks=[
            tracking.TrackedTrack(
                kind="player",
                boxes=[(0.0, 0, 0, 10, 10)],
                color_samples=[],
                crops=[(0.0, np.full((8, 8, 3), 200, np.uint8)), (2.0, np.zeros((8, 8, 3), np.uint8))],
                team_id=h["id"],
                db_track_id=t1["id"],
            ),
            tracking.TrackedTrack(
                kind="player",
                boxes=[(0.0, 0, 0, 10, 10)],
                color_samples=[],
                crops=[
                    (10.0, np.full((8, 8, 3), 200, np.uint8)),
                    (12.0, np.full((8, 8, 3), 200, np.uint8)),
                    (14.0, np.full((8, 8, 3), 200, np.uint8)),
                ],
                team_id=a["id"],
                db_track_id=t2["id"],
            ),
        ],
    )
    progress = []
    got = identity.record_reads_from_tracks(
        conn,
        g["id"],
        result,
        Reader(),
        max_workers=3,
        progress=lambda done, total: progress.append((done, total)),
    )
    assert got == 4
    assert progress[-1] == (5, 5) and sorted(done for done, _ in progress) == [1, 2, 3, 4, 5]
    reads = identity.list_jersey_reads(conn, g["id"])
    assert len(reads) == 4 and {r["track_id"] for r in reads} == {t1["id"], t2["id"]}
    with pytest.raises(Invalid):
        identity.record_reads_from_tracks(conn, g["id"], result, Reader(), max_workers=0)


def test_null_reader_skips_crop_work_and_worker_pool(conn, monkeypatch):
    g, h, a, p1, p2 = _setup(conn)

    class ExplodingTracks(list):
        def __iter__(self):
            raise AssertionError("null reader should not inspect crops")

    def exploding_pool(**_kwargs):
        raise AssertionError("null reader should not create a thread pool")

    monkeypatch.setattr(identity, "ThreadPoolExecutor", exploding_pool)
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=1, tracks=ExplodingTracks())
    assert identity.record_reads_from_tracks(conn, g["id"], result, identity.NullJerseyReader(), max_workers=4) == 0
    with pytest.raises(Invalid):
        identity.record_reads_from_tracks(conn, g["id"], result, identity.NullJerseyReader(), max_workers=0)


def test_auto_assign_batches_queries_and_updates(conn):
    g, h, a, p1, p2 = _setup(conn)
    for i in range(8):
        tr = tracks.create_track(conn, g["id"], "player", i * 10, i * 10 + 10, team_id=h["id"])
        tracks.split_segment(conn, tr["segments"][0]["id"], i * 10 + 5)
        identity.store_jersey_reads(
            conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.95, "at_s": float(i)}]
        )
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        counts = identity.auto_assign_identities(conn, g["id"])
    finally:
        conn.set_trace_callback(None)
    assert counts == {"assigned": 8, "unresolved": 0}
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) <= 5
    assert all(
        s["player_id"] == p1["id"]
        for t in tracks.list_tracks(conn, g["id"])
        for s in t["segments"]
        if t["kind"] == "player"
    )


def test_set_track_team_and_api(client, conn, settings):
    g, h, a, p1, p2 = _setup(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    updated = tracks.set_track_team(conn, tr["id"], a["id"])
    assert updated["team_id"] == a["id"]
    cleared = tracks.set_track_team(conn, tr["id"], None)
    assert cleared["team_id"] is None
    other = rosters.create_team(conn, "Other")
    with pytest.raises(Invalid):
        tracks.set_track_team(conn, tr["id"], other["id"])
    with pytest.raises(NotFound):
        tracks.set_track_team(conn, 999, h["id"])

    h2 = client.post("/api/teams", json={"name": "CH"}).json()
    a2 = client.post("/api/teams", json={"name": "CA"}).json()
    game = client.post("/api/games", json={"title": "CG", "home_team_id": h2["id"], "away_team_id": a2["id"]}).json()
    from hoopstats.db import open_db

    c2 = open_db(settings.data_dir)
    t2 = tracks.create_track(c2, game["id"], "player", 0, 10, team_id=h2["id"])
    identity.store_jersey_reads(c2, game["id"], [{"track_id": t2["id"], "number": "9", "confidence": 0.9, "at_s": 1.0}])
    c2.close()
    r = client.put(f"/api/tracks/{t2['id']}", json={"team_id": a2["id"]})
    assert r.status_code == 200 and r.json()["team_id"] == a2["id"]
    assert not state.tracking_artifact_path(settings, game["id"]).exists()  # no artifact yet, none created
    assert client.put(f"/api/tracks/{t2['id']}", json={}).status_code == 422
    assert client.put(f"/api/tracks/{t2['id']}", json={"team_id": 99999}).status_code == 422

    c3 = open_db(settings.data_dir)
    tracking.update_artifact_teams(
        settings,
        c3,
        game["id"],
        tracking.TrackingArtifact(
            fps=10.0,
            width=640,
            height=480,
            frames=1,
            tracks=[
                tracking.ArtifactTrack(
                    db_track_id=t2["id"], kind="player", team_id=a2["id"], boxes=[(0.0, 0, 0, 10, 10)]
                )
            ],
        ),
    )
    c3.close()
    r = client.put(f"/api/tracks/{t2['id']}", json={"team_id": h2["id"]})
    assert r.status_code == 200 and r.json()["team_id"] == h2["id"]
    artifact = tracking.load_artifact(settings, game["id"])
    assert artifact.tracks[0].team_id == a2["id"]  # the large artifact file is not rewritten
    assert tracking.reconcile_artifact_teams(conn, game["id"], artifact).tracks[0].team_id == h2["id"]
    r = client.put(f"/api/tracks/{t2['id']}", json={"team_id": None})
    assert r.status_code == 200 and r.json()["team_id"] is None
    assert tracking.reconcile_artifact_teams(conn, game["id"], artifact).tracks[0].team_id is None
    reads = client.get(f"/api/games/{game['id']}/jersey-reads")
    assert reads.status_code == 200 and reads.json()[0]["number"] == "9"
    assert client.get("/api/games/999/jersey-reads").status_code == 404


def test_tesseract_reader_times_out(monkeypatch):
    def fake_run(cmd, **kwargs):
        assert kwargs.get("timeout") == 15
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(identity.subprocess, "run", fake_run)
    reader = identity.TesseractJerseyReader("tesseract")
    assert reader.read(np.zeros((30, 30, 3), np.uint8)) is None


def test_tesseract_reader_pipes_png_on_stdin_with_limited_threads(monkeypatch):
    calls = {}

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        calls["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0, stdout=TSV.encode(), stderr=b"")

    monkeypatch.setattr(identity.subprocess, "run", fake_run)
    reader = identity.TesseractJerseyReader("tesseract")
    got = reader.read(np.zeros((30, 30, 3), np.uint8))
    assert got is not None and got.number == "23"
    assert calls["cmd"][:3] == ["tesseract", "stdin", "stdout"]
    assert calls["kwargs"]["input"].startswith(b"\x89PNG")
    assert calls["kwargs"]["env"]["OMP_THREAD_LIMIT"] == "1"


def test_assign_track_player_api_updates_every_segment(client, conn, settings):
    g, h, a, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=h["id"])
    seg = track["segments"][0]["id"]
    tracks.split_segment(conn, seg, 300)
    resp = client.put(f"/api/tracks/{track['id']}/player", json={"player_id": p2["id"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["team_id"] == a["id"]
    assert [s["player_id"] for s in body["segments"]] == [p2["id"], p2["id"]]
    saved = [t for t in tracks.list_tracks(conn, g["id"]) if t["id"] == track["id"]][0]
    assert saved["team_id"] == a["id"]
    assert all(s["player_id"] == p2["id"] for s in saved["segments"])
    with pytest.raises(NotFound):
        tracks.assign_track_player(conn, 999, p2["id"])
    with pytest.raises(NotFound):
        tracks.assign_track_player(conn, track["id"], 999)
    ball = tracks.create_track(conn, g["id"], "ball", 0, 600)
    with pytest.raises(Invalid):
        tracks.assign_track_player(conn, ball["id"], p2["id"])
