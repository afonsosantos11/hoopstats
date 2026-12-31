import os
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import pytest

from hoopstats import games, rosters, tracks
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline import identity, state, tracking

TSV = """level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext
5\t1\t1\t1\t1\t1\t10\t10\t20\t30\t91\t23
"""


class FakeTessLibrary:
    def __init__(self, tsv: str = TSV, *, init_rc: int = 0, whitelist_ok: bool = True, debug_ok: bool = True):
        self.tsv = tsv
        self.init_rc = init_rc
        self.whitelist_ok = whitelist_ok
        self.debug_ok = debug_ok
        self.created: list[int] = []
        self.inits: list[tuple[int, str | None]] = []
        self.psm: list[tuple[int, int]] = []
        self.variables: list[tuple[int, str, str]] = []
        self.images: list[tuple[int, tuple[int, ...], int, int, bool]] = []
        self.recognized: list[int] = []
        self.cleared: list[int] = []
        self.ended: list[int] = []
        self.deleted: list[int] = []
        self.busy: set[int] = set()
        self.overlap = False
        self.delay = 0.0
        self._lock = threading.Lock()
        self._next = 0

    def create(self):
        with self._lock:
            self._next += 1
            self.created.append(self._next)
            return self._next

    def init(self, handle, datapath):
        with self._lock:
            self.inits.append((handle, datapath))
        return self.init_rc

    def set_page_seg_mode(self, handle, mode):
        with self._lock:
            self.psm.append((handle, mode))

    def set_variable(self, handle, name, value):
        with self._lock:
            self.variables.append((handle, name, value))
        if name == "debug_file":
            return self.debug_ok
        return self.whitelist_ok

    def set_image(self, handle, image):
        with self._lock:
            if handle in self.busy:
                self.overlap = True
            self.busy.add(handle)
            self.images.append(
                (handle, image.shape, int(image.min()), int(image.max()), bool(image.flags["C_CONTIGUOUS"]))
            )

    def recognize(self, handle):
        if self.delay:
            time.sleep(self.delay)
        with self._lock:
            self.recognized.append(handle)
        return 0

    def tsv_text(self, handle):
        return self.tsv

    def clear(self, handle):
        with self._lock:
            self.busy.discard(handle)
            self.cleared.append(handle)

    def end(self, handle):
        with self._lock:
            self.ended.append(handle)

    def delete(self, handle):
        with self._lock:
            self.deleted.append(handle)


def _install_fake_api(monkeypatch, fake: FakeTessLibrary, datapath: str = "/fake/tessdata") -> None:
    monkeypatch.setattr(identity, "_load_tess_library", lambda binary: fake)
    monkeypatch.setattr(identity, "_discover_tessdata", lambda binary: datapath)


def _disable_api(monkeypatch) -> None:
    monkeypatch.setattr(identity, "_load_tess_library", lambda binary: None)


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
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn, g["id"], [{"track_id": "bad", "number": "23", "confidence": 0.9, "at_s": 1.0}]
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


def test_store_jersey_reads_batches_track_validation(conn):
    g, h, a, p1, p2 = _setup(conn)
    track_ids = [tracks.create_track(conn, g["id"], "player", 0, 100, team_id=h["id"])["id"] for _ in range(5)]
    reads = [
        {"track_id": track_ids[i % len(track_ids)], "number": "23", "confidence": 0.9, "at_s": float(i)}
        for i in range(1000)
    ]
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        assert identity.store_jersey_reads(conn, g["id"], reads) == 1000
    finally:
        conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    inserts = [s for s in statements if s.lstrip().upper().startswith("INSERT")]
    assert len(selects) <= 5
    assert len(inserts) <= 5
    assert len(identity.list_jersey_reads(conn, g["id"])) == 1000


def test_auto_assign_unique_and_ambiguous(conn):
    g, h, a, p1, p2 = _setup(conn)
    t_home = _track_with_reads(conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.9, 3.0)])
    t_away = _track_with_reads(conn, g["id"], a["id"], [("11", 0.92, 1.0), ("11", 0.9, 2.0)])
    # unique jersey number overrides a wrong team guess from colour clustering
    t_swapped = _track_with_reads(conn, g["id"], a["id"], [("23", 0.93, 1.0), ("23", 0.91, 2.0)])
    # number 7 on both teams: ambiguous unless the track team resolves it
    rosters.add_player(conn, h["id"], "Dee", "7")
    rosters.add_player(conn, a["id"], "Eve", "7")
    t_ambiguous = _track_with_reads(conn, g["id"], None, [("7", 0.95, 1.0), ("7", 0.9, 2.0)])
    t_team_resolved = _track_with_reads(conn, g["id"], a["id"], [("7", 0.95, 1.0), ("7", 0.9, 2.0)])
    t_single = _track_with_reads(conn, g["id"], h["id"], [("23", 0.95, 1.0)])
    t_low_conf = _track_with_reads(conn, g["id"], h["id"], [("23", 0.5, 1.0), ("23", 0.5, 2.0)])
    t_low_share = _track_with_reads(
        conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.9, 2.0), ("24", 0.9, 3.0), ("25", 0.9, 4.0)]
    )
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 4, "unresolved": 4}
    assert identity.auto_assign_identities(conn, g["id"]) == {"assigned": 0, "unresolved": 4}
    tracks_by_id = {t["id"]: t for t in tracks.list_tracks(conn, g["id"])}
    eve = [p for p in rosters.get_team(conn, a["id"])["players"] if p["number"] == "7"][0]
    assert tracks_by_id[t_home["id"]]["segments"][0]["player_id"] == p1["id"]
    assert tracks_by_id[t_away["id"]]["segments"][0]["player_id"] == p2["id"]
    assert tracks_by_id[t_swapped["id"]]["segments"][0]["player_id"] == p1["id"]
    assert tracks_by_id[t_swapped["id"]]["team_id"] == h["id"]  # corrected to the player's team
    assert tracks_by_id[t_ambiguous["id"]]["segments"][0]["player_id"] is None
    assert tracks_by_id[t_team_resolved["id"]]["segments"][0]["player_id"] == eve["id"]
    assert tracks_by_id[t_single["id"]]["segments"][0]["player_id"] is None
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
                crops=[
                    (0.0, np.full((8, 8, 3), 200, np.uint8)),
                    (1.0, np.full((8, 8, 3), 200, np.uint8)),
                ],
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
    assert identity.record_reads_from_tracks(conn, g["id"], result, Reader()) == 2
    reads = identity.list_jersey_reads(conn, g["id"])
    assert len(reads) == 2 and reads[0]["track_id"] == t_player["id"] and reads[0]["number"] == "23"
    assert identity.auto_assign_identities(conn, g["id"]) == {"assigned": 1, "unresolved": 0}


def test_record_reads_filters_to_requested_tracks(conn):
    g, h, a, p1, p2 = _setup(conn)
    calls = []

    class CountingReader:
        available = True

        def read(self, crop):
            calls.append(int(crop.mean()))
            return identity.JerseyReading("23", 0.9)

    t1 = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    t2 = tracks.create_track(conn, g["id"], "player", 10, 20, team_id=a["id"])
    crop = np.full((8, 8, 3), 200, np.uint8)
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=1,
        tracks=[
            tracking.TrackedTrack("player", [(0.0, 0, 0, 10, 10)], [], [(0.0, crop)], h["id"], t1["id"]),
            tracking.TrackedTrack("player", [(0.0, 0, 0, 10, 10)], [], [(0.0, crop), (1.0, crop)], a["id"], t2["id"]),
        ],
    )
    assert identity.record_reads_from_tracks(conn, g["id"], result, CountingReader(), track_ids={t1["id"]}) == 1
    assert calls == [200]
    assert [read["track_id"] for read in identity.list_jersey_reads(conn, g["id"])] == [t1["id"]]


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


def test_auto_assign_all_assigned_skips_read_queries(conn):
    g, h, a, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    identity.store_jersey_reads(
        conn,
        g["id"],
        [{"track_id": track["id"], "number": "23", "confidence": 0.95, "at_s": 1.0}],
    )
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        counts = identity.auto_assign_identities(conn, g["id"])
    finally:
        conn.set_trace_callback(None)
    assert counts == {"assigned": 0, "unresolved": 0}
    assert not any("jersey_reads" in s for s in statements), statements
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) <= 3


def test_auto_assign_batches_queries_and_updates(conn):
    g, h, a, p1, p2 = _setup(conn)
    for i in range(8):
        tr = tracks.create_track(conn, g["id"], "player", i * 10, i * 10 + 10, team_id=h["id"])
        tracks.split_segment(conn, tr["segments"][0]["id"], i * 10 + 5)
        identity.store_jersey_reads(
            conn,
            g["id"],
            [
                {"track_id": tr["id"], "number": "23", "confidence": 0.95, "at_s": float(i)},
                {"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": float(i) + 0.5},
            ],
        )
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        counts = identity.auto_assign_identities(conn, g["id"])
    finally:
        conn.set_trace_callback(None)
    assert counts == {"assigned": 8, "unresolved": 0}
    assert len([s for s in statements if s.lstrip().upper().startswith("SELECT")]) <= 5
    assert len([s for s in statements if s.lstrip().upper().startswith(("UPDATE", "WITH"))]) <= 2
    assert all(
        s["player_id"] == p1["id"]
        for t in tracks.list_tracks(conn, g["id"])
        for s in t["segments"]
        if t["kind"] == "player"
    )


def test_identity_writes_respect_low_variable_limit(conn):
    g, h, a, p1, p2 = _setup(conn)
    if not hasattr(conn, "setlimit"):
        pytest.skip("SQLite variable limit control unavailable")
    conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 20)
    track_ids = []
    for i in range(25):
        tr = tracks.create_track(conn, g["id"], "player", i * 10, i * 10 + 10, team_id=h["id"])
        tracks.split_segment(conn, tr["segments"][0]["id"], i * 10 + 5)
        track_ids.append(tr["id"])
    reads = []
    for i, track_id in enumerate(track_ids):
        reads.append({"track_id": track_id, "number": "23", "confidence": 0.9, "at_s": float(i)})
        if i < 20:
            reads.append({"track_id": track_id, "number": "23", "confidence": 0.9, "at_s": float(i) + 0.5})
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        assert identity.store_jersey_reads(conn, g["id"], reads) == 45
        inserts = [s for s in statements if s.lstrip().upper().startswith("INSERT")]
        assert 1 <= len(inserts) <= 9
        statements.clear()
        counts = identity.auto_assign_identities(conn, g["id"])
        updates = [s for s in statements if s.lstrip().upper().startswith(("UPDATE", "WITH"))]
    finally:
        conn.set_trace_callback(None)
    assert counts == {"assigned": 20, "unresolved": 5}
    assert 1 <= len(updates) <= 5  # 2 track chunks and 3 segment chunks at limit 20
    for t in tracks.list_tracks(conn, g["id"]):
        if t["kind"] != "player":
            continue
        expected = p1["id"] if t["id"] in track_ids[:20] else None
        assert t["segments"][0]["player_id"] == expected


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

    _disable_api(monkeypatch)
    monkeypatch.setattr(identity.subprocess, "run", fake_run)
    reader = identity.TesseractJerseyReader("tesseract")
    assert reader.read(np.zeros((30, 30, 3), np.uint8)) is None


def test_tesseract_reader_pipes_png_on_stdin_with_limited_threads(monkeypatch):
    calls = {}

    def fake_run(cmd, **kwargs):
        calls["cmd"] = cmd
        calls["kwargs"] = kwargs
        return subprocess.CompletedProcess(cmd, 0, stdout=TSV.encode(), stderr=b"")

    _disable_api(monkeypatch)
    monkeypatch.setattr(identity.subprocess, "run", fake_run)
    reader = identity.TesseractJerseyReader("tesseract")
    got = reader.read(np.zeros((30, 30, 3), np.uint8))
    assert got is not None and got.number == "23"
    assert calls["cmd"][:3] == ["tesseract", "stdin", "stdout"]
    assert calls["kwargs"]["input"].startswith(b"\x89PNG")
    assert calls["kwargs"]["env"]["OMP_THREAD_LIMIT"] == "1"
    assert calls["kwargs"]["capture_output"] is True
    assert calls["kwargs"]["timeout"] == 15


def test_parse_tsv_prefers_highest_confidence_valid_number():
    header = TSV.splitlines()[0]
    rows = [
        "5\t1\t1\t1\t1\t1\t0\t0\t0\t0\t80\t1",
        "5\t1\t1\t1\t1\t2\t0\t0\t0\t0\t95\t23",
        "5\t1\t1\t1\t1\t3\t0\t0\t0\t0\t-1\t45",
        "5\t1\t1\t1\t1\t4\t0\t0\t0\t0\t99\tAB",
        "5\t1\t1\t1\t1\t5\t0\t0\t0\t0\t90\t7",
    ]
    got = identity._parse_tsv("\n".join([header, *rows]))
    assert got == identity.JerseyReading("23", 0.95)
    clamped = identity._parse_tsv("\n".join([header, rows[1].replace("\t95\t", "\t150\t")]))
    assert clamped == identity.JerseyReading("23", 1.0)


def test_persistent_tesseract_uses_psm_whitelist_and_reuses_handle(monkeypatch):
    fake = FakeTessLibrary()
    _install_fake_api(monkeypatch, fake)
    reader = identity.TesseractJerseyReader("tesseract")
    try:
        first = reader.read(np.zeros((40, 30, 3), np.uint8))
        second = reader.read(np.zeros((40, 30, 3), np.uint8))
    finally:
        reader.close()
    assert first is not None and (first.number, first.confidence) == ("23", pytest.approx(0.91))
    assert second is not None and (second.number, second.confidence) == ("23", pytest.approx(0.91))
    assert fake.created == [1]
    assert fake.inits == [(1, "/fake/tessdata")]
    assert fake.psm == [(1, 7)]
    assert fake.variables == [
        (1, "tessedit_char_whitelist", "0123456789"),
        (1, "debug_file", os.devnull),
    ]
    assert [image[:2] for image in fake.images] == [(1, (140, 110)), (1, (140, 110))]
    assert all(image[2:] == (255, 255, True) for image in fake.images)
    assert fake.recognized == [1, 1]
    assert fake.cleared == [1, 1]
    assert fake.ended == [1] and fake.deleted == [1]
    reader.close()
    assert fake.ended == [1] and fake.deleted == [1]


def test_persistent_tesseract_init_failure_falls_back_to_cli_without_retrying(monkeypatch):
    fake = FakeTessLibrary(init_rc=-1)
    _install_fake_api(monkeypatch, fake)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=TSV.encode(), stderr=b"")

    monkeypatch.setattr(identity.subprocess, "run", fake_run)
    reader = identity.TesseractJerseyReader("tesseract")
    first = reader.read(np.zeros((30, 30, 3), np.uint8))
    second = reader.read(np.zeros((30, 30, 3), np.uint8))
    reader.close()
    assert first is not None and (first.number, first.confidence) == ("23", pytest.approx(0.91))
    assert second is not None and (second.number, second.confidence) == ("23", pytest.approx(0.91))
    assert len(calls) == 2 and calls[0][:3] == ["tesseract", "stdin", "stdout"]
    assert fake.created == [1]
    assert fake.deleted == [1] and fake.ended == []


def test_persistent_tesseract_debug_file_is_best_effort(monkeypatch):
    fake = FakeTessLibrary(debug_ok=False)
    _install_fake_api(monkeypatch, fake)
    reader = identity.TesseractJerseyReader("tesseract")
    got = reader.read(np.zeros((20, 20, 3), np.uint8))
    reader.close()
    assert got is not None and (got.number, got.confidence) == ("23", pytest.approx(0.91))
    assert fake.variables == [
        (1, "tessedit_char_whitelist", "0123456789"),
        (1, "debug_file", os.devnull),
    ]
    assert fake.ended == [1] and fake.deleted == [1]


@pytest.mark.parametrize(
    "failure",
    ["create", "init", "set_psm", "set_image", "recognize_rc", "recognize", "tsv_none", "tsv"],
)
def test_persistent_tesseract_api_errors_fall_back_per_call_and_clean_handles(monkeypatch, failure):
    fake = FakeTessLibrary()

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    if failure == "create":
        monkeypatch.setattr(fake, "create", boom)
    elif failure == "init":
        monkeypatch.setattr(fake, "init", boom)
    elif failure == "set_psm":
        monkeypatch.setattr(fake, "set_page_seg_mode", boom)
    elif failure == "set_image":
        monkeypatch.setattr(fake, "set_image", boom)
    elif failure == "recognize_rc":
        monkeypatch.setattr(fake, "recognize", lambda handle: 1)
    elif failure == "recognize":
        monkeypatch.setattr(fake, "recognize", boom)
    elif failure == "tsv_none":
        fake.tsv = None
    else:
        monkeypatch.setattr(fake, "tsv_text", boom)
    _install_fake_api(monkeypatch, fake)
    cli_calls = []

    def fake_run(cmd, **kwargs):
        cli_calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=TSV.encode(), stderr=b"")

    monkeypatch.setattr(identity.subprocess, "run", fake_run)
    reader = identity.TesseractJerseyReader("tesseract")
    first = reader.read(np.zeros((30, 30, 3), np.uint8))
    second = reader.read(np.zeros((30, 30, 3), np.uint8))
    reader.close()
    assert first is not None and (first.number, first.confidence) == ("23", pytest.approx(0.91))
    assert second is not None and (second.number, second.confidence) == ("23", pytest.approx(0.91))
    assert len(cli_calls) == 2 and cli_calls[0][:3] == ["tesseract", "stdin", "stdout"]
    if failure == "create":
        assert fake.created == [] and fake.ended == [] and fake.deleted == []
    elif failure == "init":
        assert fake.created == [1] and fake.ended == [] and fake.deleted == [1]
    else:
        assert fake.created == [1] and fake.ended == [1] and fake.deleted == [1]
    assert not fake.busy


def test_close_during_inflight_read_cleans_up_handle(monkeypatch):
    fake = FakeTessLibrary()
    entered = threading.Event()
    release = threading.Event()
    original_recognize = fake.recognize

    def blocking_recognize(handle):
        entered.set()
        assert release.wait(timeout=5)
        return original_recognize(handle)

    monkeypatch.setattr(fake, "recognize", blocking_recognize)
    _install_fake_api(monkeypatch, fake)
    reader = identity.TesseractJerseyReader("tesseract")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(reader.read, np.zeros((20, 20, 3), np.uint8))
        assert entered.wait(timeout=2)
        reader.close()
        assert fake.deleted == []
        release.set()
        got = future.result(timeout=2)
    assert got is not None and got.number == "23"
    assert sorted(fake.ended) == fake.created
    assert sorted(fake.deleted) == fake.created
    assert not fake.busy


def test_load_tess_library_skips_broken_and_incomplete_candidates(monkeypatch):
    good = _fake_c_api()
    attempts = []

    def fake_cdll(path):
        attempts.append(path)
        if path == "raises-oserror":
            raise OSError("not a shared library")
        if path == "raises-runtime":
            raise RuntimeError("unexpected loader failure")
        if path == "missing-symbol":
            lib = _fake_c_api()
            del lib.TessBaseAPIGetTsvText
            return lib
        return good

    monkeypatch.setattr(
        identity,
        "_library_candidates",
        lambda binary: iter(["raises-oserror", "raises-runtime", "missing-symbol", "good"]),
    )
    monkeypatch.setattr(identity.ctypes, "CDLL", fake_cdll)
    lib = identity._load_tess_library("tesseract")
    assert isinstance(lib, identity._TessLibrary)
    assert attempts == ["raises-oserror", "raises-runtime", "missing-symbol", "good"]


def test_persistent_tesseract_whitelist_failure_falls_back_to_cli(monkeypatch):
    fake = FakeTessLibrary(whitelist_ok=False)
    _install_fake_api(monkeypatch, fake)
    monkeypatch.setattr(
        identity.subprocess,
        "run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, stdout=TSV.encode(), stderr=b""),
    )
    reader = identity.TesseractJerseyReader("tesseract")
    got = reader.read(np.zeros((30, 30, 3), np.uint8))
    reader.close()
    assert got is not None and got.number == "23"
    assert fake.deleted == [1] and fake.ended == [1]


def test_repeated_reader_lifecycle_cleans_handles(monkeypatch):
    import gc

    fake = FakeTessLibrary()
    _install_fake_api(monkeypatch, fake)
    for _ in range(3):
        reader = identity.TesseractJerseyReader("tesseract")
        got = reader.read(np.zeros((20, 20, 3), np.uint8))
        assert got is not None and got.number == "23"
        reader.close()
    assert len(fake.created) == 3
    assert sorted(fake.ended) == sorted(fake.deleted) == fake.created
    final = identity.TesseractJerseyReader("tesseract")
    assert final.read(np.zeros((20, 20, 3), np.uint8)) is not None
    del final
    gc.collect()
    assert fake.created[-1] in fake.ended and fake.created[-1] in fake.deleted


def test_persistent_tesseract_concurrent_reads_use_separate_handles(monkeypatch):
    fake = FakeTessLibrary()
    fake.delay = 0.002
    _install_fake_api(monkeypatch, fake)
    reader = identity.TesseractJerseyReader("tesseract")
    crops = [np.zeros((30, 30, 3), np.uint8) for _ in range(32)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reader.read, crops))
    assert all(r is not None and r.number == "23" for r in results)
    assert len(fake.recognized) == len(crops)
    assert 1 < len(fake.created) <= 8
    assert fake.overlap is False
    assert len(fake.psm) == len(fake.created)
    assert all(mode == 7 for _, mode in fake.psm)
    variables_by_handle: dict[int, list[tuple[str, str]]] = {}
    for handle, name, value in fake.variables:
        variables_by_handle.setdefault(handle, []).append((name, value))
    assert sorted(variables_by_handle) == fake.created
    assert all(
        values
        == [
            ("tessedit_char_whitelist", "0123456789"),
            ("debug_file", os.devnull),
        ]
        for values in variables_by_handle.values()
    )
    reader.close()
    assert sorted(fake.ended) == fake.created
    assert sorted(fake.deleted) == fake.created
    assert not fake.busy


def test_concurrent_first_reads_wait_for_library_discovery(monkeypatch):
    fake = FakeTessLibrary()

    def slow_load(binary):
        time.sleep(0.02)
        return fake

    monkeypatch.setattr(identity, "_load_tess_library", slow_load)
    monkeypatch.setattr(identity, "_discover_tessdata", lambda binary: "/fake/tessdata")
    monkeypatch.setattr(
        identity.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("CLI must not run while API selection is in progress"),
    )
    reader = identity.TesseractJerseyReader("tesseract")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reader.read, [np.zeros((20, 20, 3), np.uint8) for _ in range(16)]))
    reader.close()
    assert all(r is not None and r.number == "23" for r in results)
    assert len(fake.recognized) == 16


def test_tesseract_discovery_from_binary_layout_and_env(tmp_path, monkeypatch):
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    root = tmp_path / "tesseract"
    binary = root / "bin" / "tesseract"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\nexit 1\n")
    binary.chmod(0o755)
    lib = root / "lib" / "libtesseract.so.5"
    lib.parent.mkdir()
    lib.write_bytes(b"not a shared library")
    data = root / "share" / "tessdata"
    data.mkdir(parents=True)
    (data / "eng.traineddata").write_bytes(b"")
    assert str(lib) in identity._library_candidates(str(binary))
    assert identity._discover_tessdata(str(binary)) == str(data)
    assert identity._load_tess_library(str(binary)) is None
    custom = tmp_path / "custom_tessdata"
    custom.mkdir()
    (custom / "eng.traineddata").write_bytes(b"")
    monkeypatch.setenv("TESSDATA_PREFIX", str(custom))
    assert identity._discover_tessdata(str(binary)) == str(custom)


def _require_real_tesseract():
    binary = os.environ.get("HOOPSTATS_TESSERACT_BIN", "").strip() or shutil.which("tesseract")
    if not binary or identity._load_tess_library(binary) is None or identity._discover_tessdata(binary) is None:
        pytest.skip("persistent libtesseract unavailable")
    return binary


def test_real_persistent_tesseract_matches_cli_on_synthetic_crops(monkeypatch):
    binary = _require_real_tesseract()
    crops = []
    for text in ("23", "7"):
        crop = np.full((48, 32, 3), 255, np.uint8)
        cv2.putText(crop, text, (2, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 3, cv2.LINE_AA)
        crops.append(crop)
    crops.append(np.zeros((30, 30, 3), np.uint8))
    api_reader = identity.TesseractJerseyReader(binary)
    try:
        assert api_reader._get_pool() is not None
        api_results = [api_reader.read(crop) for crop in crops]
        assert not api_reader._api_failed
    finally:
        api_reader.close()
    _disable_api(monkeypatch)
    cli_reader = identity.TesseractJerseyReader(binary)
    try:
        cli_results = [cli_reader.read(crop) for crop in crops]
    finally:
        cli_reader.close()
    assert api_results == cli_results


def test_real_persistent_tesseract_suppresses_diagnostics(capfd):
    binary = _require_real_tesseract()
    capfd.readouterr()
    reader = identity.TesseractJerseyReader(binary)
    try:
        reader.read(np.zeros((30, 30, 3), np.uint8))
        assert not reader._api_failed
    finally:
        reader.close()
    _, err = capfd.readouterr()
    assert err == ""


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


class _FakeFn:
    def __init__(self, result=None):
        self.result = result
        self.calls = []
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.calls.append(args)
        return self.result(*args) if callable(self.result) else self.result


def _fake_c_api(*, ptr: int = 123, create_handle: int = 42):
    lib = type("Lib", (), {})()
    lib.TessBaseAPICreate = _FakeFn(create_handle)
    lib.TessBaseAPIDelete = _FakeFn(None)
    lib.TessBaseAPIEnd = _FakeFn(None)
    lib.TessBaseAPIInit3 = _FakeFn(0)
    lib.TessBaseAPISetPageSegMode = _FakeFn(None)
    lib.TessBaseAPISetVariable = _FakeFn(1)
    lib.TessBaseAPISetImage = _FakeFn(None)
    lib.TessBaseAPIRecognize = _FakeFn(0)
    lib.TessBaseAPIGetTsvText = _FakeFn(ptr)
    lib.TessDeleteText = _FakeFn(None)
    lib.TessBaseAPIClear = _FakeFn(None)
    return lib


def test_tess_library_wrapper_covers_c_api(monkeypatch):
    raw = _fake_c_api()
    monkeypatch.setattr(identity.ctypes, "CDLL", lambda path: raw)
    monkeypatch.setattr(identity.ctypes, "string_at", lambda ptr: TSV.encode())
    lib = identity._TessLibrary("fake-lib")
    handle = lib.create()
    assert handle == 42
    assert lib.init(handle, "/data") == 0
    lib.set_page_seg_mode(handle, 7)
    assert lib.set_variable(handle, "tessedit_char_whitelist", "0123456789") is True
    lib.set_image(handle, np.zeros((5, 4), np.uint8))
    assert lib.recognize(handle) == 0
    assert lib.tsv_text(handle) == TSV
    lib.clear(handle)
    lib.end(handle)
    lib.delete(handle)
    assert raw.TessBaseAPISetVariable.calls == [(42, b"tessedit_char_whitelist", b"0123456789")]
    assert raw.TessBaseAPISetImage.calls[0][2:4] == (4, 5)
    assert raw.TessDeleteText.calls == [(123,)]

    null_raw = _fake_c_api(ptr=0)
    monkeypatch.setattr(identity.ctypes, "CDLL", lambda path: null_raw)
    assert identity._TessLibrary("fake-lib").tsv_text(42) is None

    monkeypatch.setattr(identity.ctypes, "CDLL", lambda path: type("Empty", (), {})())
    with pytest.raises(OSError):
        identity._TessLibrary("incomplete")


def test_tess_discovery_candidates_data_and_library_fallbacks(tmp_path, monkeypatch):
    monkeypatch.setattr(identity.shutil, "which", lambda name: None)
    assert identity._resolve_binary("missing-tess") is None
    missing = tmp_path / "missing"
    assert identity._resolve_binary(str(missing)) is None

    exe = tmp_path / "bin" / "tesseract"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"#!/bin/sh\n")
    assert identity._resolve_binary(str(exe)) == str(exe)
    assert identity._resolve_binary("tesseract") is None

    assert identity._is_elf(str(missing)) is False
    assert identity._ldd_libtesseract(str(exe)) == []
    monkeypatch.setattr(identity, "_is_elf", lambda path: True)
    lib_path = tmp_path / "libtesseract.so.5"
    lib_path.write_bytes(b"x")
    monkeypatch.setattr(
        identity.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout=f"libtesseract.so.5 => {lib_path} (0x1)\n", stderr=""
        ),
    )
    assert identity._ldd_libtesseract(str(exe)) == [str(lib_path)]

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 1)

    monkeypatch.setattr(identity.subprocess, "run", timeout)
    assert identity._ldd_libtesseract(str(exe)) == []

    root = tmp_path / "root"
    root_exe = root / "bin" / "tesseract"
    root_exe.parent.mkdir(parents=True)
    root_exe.write_bytes(b"x")
    root_lib = root / "lib" / "libtesseract.so.5"
    root_lib.parent.mkdir()
    root_lib.write_bytes(b"x")
    (root / "lib" / "not-tess.so").write_bytes(b"x")
    monkeypatch.setattr(identity, "_is_elf", lambda path: True)
    monkeypatch.setattr(identity, "_ldd_libtesseract", lambda path: [str(lib_path)])
    monkeypatch.setattr(identity.ctypes.util, "find_library", lambda name: "libtess-found.so")
    candidates = list(identity._library_candidates(str(root_exe)))
    assert str(root_lib) in candidates
    assert str(lib_path) in candidates
    assert "libtess-found.so" in candidates
    assert "libtesseract.so.4" in candidates
    monkeypatch.setattr(identity.shutil, "which", lambda name: None)
    assert list(identity._library_candidates("missing")) == []

    monkeypatch.setattr(identity, "_resolve_binary", lambda binary: None)
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    assert identity._discover_tessdata("missing") is None
    monkeypatch.setattr(identity, "_resolve_binary", lambda binary: str(root_exe))
    assert identity._discover_tessdata("x") is None
    data = root / "share" / "tessdata"
    data.mkdir(parents=True)
    (data / "eng.traineddata").write_bytes(b"")
    assert identity._discover_tessdata("x") == str(data)

    env = tmp_path / "env"
    env.mkdir()
    (env / "eng.traineddata").write_bytes(b"")
    monkeypatch.setenv("TESSDATA_PREFIX", str(env))
    assert identity._discover_tessdata("x") == str(env)
    nested = tmp_path / "nested"
    (nested / "tessdata").mkdir(parents=True)
    (nested / "tessdata" / "eng.traineddata").write_bytes(b"")
    monkeypatch.setenv("TESSDATA_PREFIX", str(nested))
    assert identity._discover_tessdata("x") == str(nested / "tessdata")
    monkeypatch.setenv("TESSDATA_PREFIX", str(missing))
    assert identity._discover_tessdata("x") == str(data)

    seen = []

    def fake_lib(path):
        seen.append(path)
        if path == "bad":
            raise OSError("bad")
        return "good-lib"

    monkeypatch.setattr(identity, "_library_candidates", lambda binary: iter(["bad", "good"]))
    monkeypatch.setattr(identity, "_TessLibrary", fake_lib)
    assert identity._load_tess_library("x") == "good-lib"
    assert seen == ["bad", "good"]


def test_tess_pool_handles_failures_and_close_races(monkeypatch):
    class BadCleanup(FakeTessLibrary):
        def delete(self, handle):
            raise RuntimeError("delete failed")

        def end(self, handle):
            raise RuntimeError("end failed")

    bad = BadCleanup()
    pool = identity._TessPool(bad, None)
    handle = pool._create_handle()
    pool._destroy_handle(handle)
    pool.close()
    pool.close()

    class NoCreate(FakeTessLibrary):
        def create(self):
            return None

    pool_no_create = identity._TessPool(NoCreate(), None)
    with pytest.raises(identity._TessUnavailable):
        pool_no_create.read(np.zeros((5, 5), np.uint8))
    with pytest.raises(identity._TessUnavailable):
        pool_no_create.read(np.zeros((5, 5), np.uint8))

    class BadRecognize(FakeTessLibrary):
        def recognize(self, handle):
            return 1

    pool_bad_rec = identity._TessPool(BadRecognize(), None)
    with pytest.raises(identity._TessUnavailable):
        pool_bad_rec.read(np.zeros((5, 5), np.uint8))
    pool_bad_rec.close()

    class NoTsv(FakeTessLibrary):
        def tsv_text(self, handle):
            return None

    pool_no_tsv = identity._TessPool(NoTsv(), None)
    with pytest.raises(identity._TessUnavailable):
        pool_no_tsv.read(np.zeros((5, 5), np.uint8))
    pool_no_tsv.close()

    class BadClear(FakeTessLibrary):
        def clear(self, handle):
            raise RuntimeError("clear failed")

    pool_bad_clear = identity._TessPool(BadClear(), None)
    assert pool_bad_clear.read(np.zeros((5, 5), np.uint8)) is not None

    class Closing(FakeTessLibrary):
        def set_image(self, handle, image):
            super().set_image(handle, image)
            pool_closing.close()

    fake_close = Closing()
    pool_closing = identity._TessPool(fake_close, None)
    assert pool_closing.read(np.zeros((5, 5), np.uint8)) is not None
    assert pool_closing._closed and not pool_closing._idle
    assert fake_close.ended == fake_close.created

    closed = identity._TessPool(FakeTessLibrary(), None)
    closed.close()
    with pytest.raises(identity._TessUnavailable):
        closed._create_handle()
    with pytest.raises(identity._TessUnavailable):
        closed.read(np.zeros((5, 5), np.uint8))

    pool_del = identity._TessPool(FakeTessLibrary(), None)
    monkeypatch.setattr(pool_del, "close", lambda: (_ for _ in ()).throw(RuntimeError("close failed")))
    identity._TessPool.__del__(pool_del)


def test_reader_pool_and_discovery_exceptions_fall_back_to_cli(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=TSV.encode(), stderr=b"")

    monkeypatch.setattr(identity.subprocess, "run", fake_run)

    def boom(binary):
        raise RuntimeError("discovery failed")

    calls.clear()
    monkeypatch.setattr(identity, "_load_tess_library", boom)
    reader2 = identity.TesseractJerseyReader("tesseract")
    assert reader2.read(np.zeros((20, 20, 3), np.uint8)) is not None
    assert reader2.read(np.zeros((20, 20, 3), np.uint8)) is not None
    reader2._pool = type("Pool", (), {"close": lambda self: (_ for _ in ()).throw(RuntimeError())})()
    identity.TesseractJerseyReader.__del__(reader2)
    assert len(calls) == 2

    _disable_api(monkeypatch)
    monkeypatch.setattr(identity.cv2, "imencode", lambda ext, img: (False, None))
    assert identity.TesseractJerseyReader("tesseract").read(np.zeros((20, 20, 3), np.uint8)) is None


def test_identity_validation_branches_and_unread_tracks(conn):
    g, h, a, p1, p2 = _setup(conn)
    tr = _track_with_reads(conn, g["id"], h["id"], [("23", 0.95, 1.0)])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], ["nope"])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], [{}])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], [{"track_id": True, "number": "23", "confidence": 0.9, "at_s": 1.0}])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(
            conn, g["id"], [{"track_id": 99999, "number": "23", "confidence": 0.9, "at_s": 1.0}]
        )

    class BadReadings:
        available = True

        def read(self, crop):
            value = int(crop[0, 0, 0])
            if value == 0:
                return identity.JerseyReading("bad", 0.9)
            if value == 1:
                return identity.JerseyReading("23", 2.0)
            return None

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
                crops=[
                    (0.0, np.zeros((4, 4, 3), np.uint8)),
                    (1.0, np.ones((4, 4, 3), np.uint8)),
                    (2.0, np.full((4, 4, 3), 2, np.uint8)),
                ],
                team_id=h["id"],
                db_track_id=tr["id"],
            )
        ],
    )
    progress = []
    assert (
        identity.record_reads_from_tracks(
            conn, g["id"], result, BadReadings(), max_workers=1, progress=lambda d, t: progress.append((d, t))
        )
        == 0
    )
    assert progress[-1] == (3, 3)
    tracks.create_track(conn, g["id"], "player", 100, 200, team_id=a["id"])
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 0, "unresolved": 2}


def test_auto_assign_refuses_high_confidence_conflicting_reads(conn):
    g, h, _a, _p1, _p2 = _setup(conn)
    rosters.add_player(conn, h["id"], "Kai", "4")
    conflict = _track_with_reads(conn, g["id"], h["id"], [("4", 0.95, 1.0), ("4", 0.92, 2.0), ("23", 0.89, 3.0)])
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 0, "unresolved": 1}
    row = [t for t in tracks.list_tracks(conn, g["id"]) if t["id"] == conflict["id"]][0]
    assert row["segments"][0]["player_id"] is None


def test_auto_assign_rejects_noisy_and_jittery_reads(conn):
    g, h, _a, _p1, _p2 = _setup(conn)
    low = _track_with_reads(conn, g["id"], h["id"], [("23", 0.82, 1.0), ("23", 0.84, 2.0)])
    jittery = _track_with_reads(conn, g["id"], h["id"], [("23", 0.84, 1.0), ("23", 0.97, 2.0)])
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 0, "unresolved": 2}
    rows = {t["id"]: t for t in tracks.list_tracks(conn, g["id"])}
    assert rows[low["id"]]["segments"][0]["player_id"] is None
    assert rows[jittery["id"]]["segments"][0]["player_id"] is None


def test_auto_assign_accepts_high_confidence_consistent_reads(conn):
    g, h, _a, p1, _p2 = _setup(conn)
    track = _track_with_reads(conn, g["id"], h["id"], [("23", 0.9, 1.0), ("23", 0.9, 2.0)])
    assert identity.auto_assign_identities(conn, g["id"]) == {"assigned": 1, "unresolved": 0}
    rows = {t["id"]: t for t in tracks.list_tracks(conn, g["id"])}
    assert rows[track["id"]]["segments"][0]["player_id"] == p1["id"]


def test_auto_assign_refuses_moderate_confidence_conflict(conn):
    g, h, _a, _p1, _p2 = _setup(conn)
    rosters.add_player(conn, h["id"], "Kai", "4")
    conflict = _track_with_reads(conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.93, 2.0), ("4", 0.6, 3.0)])
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 0, "unresolved": 1}
    row = [t for t in tracks.list_tracks(conn, g["id"]) if t["id"] == conflict["id"]][0]
    assert row["segments"][0]["player_id"] is None


def test_tesseract_reader_skips_tiny_crops(tmp_path):
    binary = _fake_tesseract(tmp_path, TSV)
    reader = identity.TesseractJerseyReader(binary)
    assert reader.read(np.zeros((8, 8, 3), np.uint8)) is None
    assert reader.read(np.zeros((20, 8, 3), np.uint8)) is None


def test_preprocess_crop_upscales_pads_and_normalizes_contrast():
    white = np.full((16, 16, 3), 255, np.uint8)
    cv2.rectangle(white, (4, 3), (10, 8), (0, 0, 0), -1)
    binary = identity._preprocess_crop(white)
    assert binary is not None
    assert binary.ndim == 2 and binary.dtype == np.uint8
    assert binary.shape == (16 * 4 + 20, 16 * 4 + 20)
    assert binary[:10].min() == 255 and binary[-10:].min() == 255
    assert binary[:, :10].min() == 255 and binary[:, -10:].min() == 255
    assert binary.min() == 0 and binary.max() == 255 and binary.mean() > 127
    inverted = np.full((16, 16, 3), 0, np.uint8)
    cv2.rectangle(inverted, (4, 3), (10, 8), (255, 255, 255), -1)
    flipped = identity._preprocess_crop(inverted)
    assert flipped is not None and flipped.mean() > 127 and flipped.min() == 0
    assert identity._preprocess_crop(np.zeros((8, 8, 3), np.uint8)) is None
    assert identity._preprocess_crop(np.zeros((20, 20, 5), np.uint8)) is None


def test_suggest_identity_requires_strong_consistent_unique_match():
    players = {
        "23": [{"id": 1, "team_id": 1}],
        "7": [{"id": 2, "team_id": 1}, {"id": 3, "team_id": 2}],
    }
    strong = [{"number": "23", "confidence": 0.7}, {"number": "23", "confidence": 0.8}]
    suggestion = identity.suggest_identity(strong, players, team_id=2)
    assert suggestion == identity.IdentitySuggestion(player_id=1, number="23", confidence=pytest.approx(0.75))
    ambiguous = [{"number": "7", "confidence": 0.9}, {"number": "7", "confidence": 0.9}]
    assert identity.suggest_identity(ambiguous, players, team_id=None) is None
    resolved = identity.suggest_identity(ambiguous, players, team_id=2)
    assert resolved is not None and resolved.player_id == 3
    assert identity.suggest_identity(strong[:1], players, team_id=None) is None
    assert (
        identity.suggest_identity(
            [{"number": "23", "confidence": 0.55}, {"number": "23", "confidence": 0.55}], players, team_id=None
        )
        is None
    )
    assert (
        identity.suggest_identity(
            [{"number": "23", "confidence": 0.9}, {"number": "23", "confidence": 0.4}], players, team_id=None
        )
        is None
    )
    assert (
        identity.suggest_identity(
            [{"number": "23", "confidence": 0.9}, {"number": "24", "confidence": 0.5}], players, team_id=None
        )
        is None
    )
    assert (
        identity.suggest_identity(
            [
                {"number": "23", "confidence": 0.9},
                {"number": "23", "confidence": 0.9},
                {"number": "24", "confidence": 0.1},
                {"number": "25", "confidence": 0.1},
            ],
            players,
            team_id=None,
        )
        is None
    )
    assert identity.suggest_identity(strong, {"11": [{"id": 4, "team_id": 1}]}, team_id=None) is None
