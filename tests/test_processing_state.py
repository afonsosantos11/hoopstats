import pytest

from hoopstats import calibration, events, games, rosters, tracks
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.pipeline import state


def _game_with_video(conn, settings):
    n = conn.execute("SELECT COUNT(*) AS n FROM teams").fetchone()["n"]
    h = rosters.create_team(conn, f"H{n}")
    a = rosters.create_team(conn, f"A{n}")
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    g = games.create_game(conn, "G", h["id"], a["id"])
    with conn:
        conn.execute(
            "UPDATE games SET video_path = ?, status = 'uploaded' WHERE id = ?",
            (f"games/{g['id']}/source.mp4", g["id"]),
        )
    return g, h, a, p


def test_start_get_finish_and_failure(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    assert state.get_processing(conn, g["id"])["status"] == "idle"
    started = state.start_analysis(conn, g["id"])
    assert started["kind"] == "full" and started["status"] == "queued" and started["progress"] == 0.0
    assert games.get_game(conn, g["id"])["status"] == "processing"
    with pytest.raises(Conflict):
        state.start_analysis(conn, g["id"])
    job = state.claim_next_job(conn)
    assert job == (g["id"], "full")
    assert state.claim_next_job(conn) is None
    cur = state.get_processing(conn, g["id"])
    assert (cur["status"], cur["stage"]) == ("running", "probe")
    state.mark_stage(conn, g["id"], "tracking", 0.35)
    assert state.get_processing(conn, g["id"])["stage"] == "tracking"
    done = state.finish_job(conn, g["id"])
    assert (done["status"], done["stage"], done["progress"]) == ("done", "done", 1.0)
    assert games.get_game(conn, g["id"])["status"] == "ready"

    g2, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g2["id"])
    state.claim_next_job(conn)
    failed = state.fail_job(conn, g2["id"], "video tools not available")
    assert failed["status"] == "failed" and failed["error"] == "video tools not available"
    assert games.get_game(conn, g2["id"])["status"] == "failed"


def test_unknown_game(conn, settings):
    with pytest.raises(NotFound):
        state.start_analysis(conn, 999)
    with pytest.raises(NotFound):
        state.get_processing(conn, 999)
    with pytest.raises(NotFound):
        state.reset_analysis(conn, 999)


def test_start_requires_video(conn, settings):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    with pytest.raises(Invalid):
        state.start_analysis(conn, g["id"])


def test_restart_resets_auto_results_and_keeps_manual(conn, settings):
    import json

    g, h, a, p = _game_with_video(conn, settings)
    manual = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p["id"])
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=h["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            events.CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=track["id"],
            )
        ],
        {"shot": 0.85},
        confirm=True,
    )
    auto_cal = {
        "source": "auto",
        "points": [],
        "homography": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "preset_id": None,
        "quality": 0.9,
    }
    with conn:
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.95, 1.0)", (track["id"],)
        )
        conn.execute("UPDATE games SET calibration_json = ? WHERE id = ?", (json.dumps(auto_cal), g["id"]))
    games.set_capabilities(conn, g["id"], {"calibration": {"available": True}})

    queued = state.restart_analysis(conn, g["id"])
    assert queued["status"] == "queued" and queued["kind"] == "full"
    remaining = events.list_events(conn, g["id"])
    assert [e["id"] for e in remaining] == [manual["id"]]
    assert tracks.list_tracks(conn, g["id"]) == []
    assert conn.execute("SELECT COUNT(*) AS n FROM jersey_reads").fetchone()["n"] == 0
    game = games.get_game(conn, g["id"])
    assert game["capabilities"] == {} and game["status"] == "processing"
    assert game["calibration"] is None and game["duration_s"] is None and game["fps"] is None
    assert game["video_path"] == f"games/{g['id']}/source.mp4"


def test_reset_keeps_manual_calibration_and_preset(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    square = [
        {"u": 100, "v": 500, "x": 0, "y": 0},
        {"u": 900, "v": 500, "x": 28, "y": 0},
        {"u": 900, "v": 100, "x": 28, "y": 15},
        {"u": 100, "v": 100, "x": 0, "y": 15},
    ]
    calibration.set_game_calibration(conn, g["id"], points=square)
    state.reset_analysis(conn, g["id"])
    game = games.get_game(conn, g["id"])
    assert game["calibration"] is not None and game["calibration"]["source"] == "manual"
    preset = calibration.create_preset(conn, "Cam", "FIBA", square)
    calibration.set_game_calibration(conn, g["id"], preset_id=preset["id"])
    state.reset_analysis(conn, g["id"])
    assert games.get_game(conn, g["id"])["calibration"]["source"] == "preset"


def test_schedule_redetect(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    assert state.schedule_redetect(conn, settings, g["id"]) is False  # no artifact
    state.tracking_artifact_path(settings, g["id"]).parent.mkdir(parents=True, exist_ok=True)
    state.tracking_artifact_path(settings, g["id"]).write_text("{}")
    assert state.schedule_redetect(conn, settings, g["id"]) is True
    cur = state.get_processing(conn, g["id"])
    assert (cur["kind"], cur["status"], cur["stage"]) == ("redetect", "queued", "detecting")
    assert games.get_game(conn, g["id"])["status"] == "processing"
    assert state.schedule_redetect(conn, settings, g["id"]) is False  # queued already
    state.claim_next_job(conn)
    assert state.schedule_redetect(conn, settings, g["id"]) is False  # running already
    state.finish_job(conn, g["id"])
    assert state.schedule_redetect(conn, settings, g["id"]) is True


def test_start_analysis_conflicts_when_done(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    state.start_analysis(conn, g["id"])
    state.claim_next_job(conn)
    state.finish_job(conn, g["id"])
    with pytest.raises(Conflict, match="already complete"):
        state.start_analysis(conn, g["id"], settings)


def test_start_analysis_retries_failed_after_clearing_partial_state(conn, settings):
    import json

    g, h, a, p = _game_with_video(conn, settings)
    manual = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p["id"])
    state.start_analysis(conn, g["id"])
    state.claim_next_job(conn)
    state.fail_job(conn, g["id"], "boom")
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=h["id"])
    with conn:
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.95, 1.0)",
            (track["id"],),
        )
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            events.CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=track["id"],
                team_id=h["id"],
            )
        ],
        {"shot": 0.85},
        confirm=True,
    )
    artifact = state.tracking_artifact_path(settings, g["id"])
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("{}")
    (artifact.parent / "tracking.boxes.abc123.npy").write_bytes(b"boxes")
    auto_cal = {
        "source": "auto",
        "points": [],
        "homography": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "preset_id": None,
        "quality": 0.9,
    }
    with conn:
        conn.execute("UPDATE games SET calibration_json = ? WHERE id = ?", (json.dumps(auto_cal), g["id"]))
    games.set_capabilities(conn, g["id"], {"stale": True})

    started = state.start_analysis(conn, g["id"], settings)
    assert started["status"] == "queued" and started["kind"] == "full" and started["error"] is None
    assert [e["id"] for e in events.list_events(conn, g["id"])] == [manual["id"]]
    assert tracks.list_tracks(conn, g["id"]) == []
    assert conn.execute("SELECT COUNT(*) AS n FROM jersey_reads").fetchone()["n"] == 0
    assert not artifact.exists() and not (artifact.parent / "tracking.boxes.abc123.npy").exists()
    game = games.get_game(conn, g["id"])
    assert game["capabilities"] == {} and game["status"] == "processing" and game["calibration"] is None


def test_reset_analysis_with_settings_removes_tracking_artifact(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    path = state.tracking_artifact_path(settings, g["id"])
    sidecar = path.parent / "tracking.boxes.abc123.npy"
    temp_sidecar = path.parent / ".tracking.boxes.abc123.npy.tmp"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    sidecar.write_bytes(b"boxes")
    temp_sidecar.write_bytes(b"boxes")
    state.reset_analysis(conn, g["id"])
    assert path.exists() and sidecar.exists()
    state.reset_analysis(conn, g["id"], settings)
    assert not path.exists() and not sidecar.exists() and not temp_sidecar.exists()
    state.reset_analysis(conn, g["id"], settings)  # missing artifact is fine


def test_restart_analysis_passes_settings_and_removes_artifact(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    path = state.tracking_artifact_path(settings, g["id"])
    sidecar = path.parent / "tracking.boxes.abc123.npy"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    sidecar.write_bytes(b"boxes")
    started = state.restart_analysis(conn, g["id"], settings)
    assert started["status"] == "queued" and not path.exists() and not sidecar.exists()


def test_reset_and_restart_remove_tracking_checkpoint(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    checkpoint = state.tracking_checkpoint_path(settings, g["id"])
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_bytes(b"partial")
    shard = checkpoint.parent / "tracking.partial.closed.000000.npz"
    shard.write_bytes(b"closed")
    open_log = checkpoint.parent / "tracking.partial.open.0123456789abcdef.log"
    open_log.write_bytes(b"open")
    temps = [
        checkpoint.parent / ".tracking.partial.open.0123456789abcdef.log.tmp",
        checkpoint.parent / ".tracking.partial.json.tmp",
        checkpoint.parent / ".tracking.partial.npz.bak",
    ]
    for temp in temps:
        temp.write_bytes(b"temp")
    state.reset_analysis(conn, g["id"])
    assert checkpoint.exists() and shard.exists() and open_log.exists() and all(temp.exists() for temp in temps)
    state.reset_analysis(conn, g["id"], settings)
    assert not checkpoint.exists() and not shard.exists() and not open_log.exists()
    assert all(not temp.exists() for temp in temps)
    checkpoint.write_bytes(b"partial")
    shard.write_bytes(b"closed")
    open_log.write_bytes(b"open")
    for temp in temps:
        temp.write_bytes(b"temp")
    started = state.restart_analysis(conn, g["id"], settings)
    assert started["status"] == "queued" and not checkpoint.exists() and not shard.exists()
    assert not open_log.exists() and all(not temp.exists() for temp in temps)


def test_delete_tracking_checkpoint_clears_tracking_writer_cache(conn, settings):
    g, *_ = _game_with_video(conn, settings)
    from hoopstats.pipeline import tracking

    checkpoint = state.tracking_checkpoint_path(settings, g["id"])
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    tracking._save_checkpoint(
        checkpoint,
        {
            "signature": {"video": "game.avi"},
            "fps": 10.0,
            "width": 320,
            "height": 240,
            "batch_size": 4,
            "frames_done": 4,
            "frames_count": 4,
            "open_states": {
                "player": [
                    {
                        "kind": "player",
                        "boxes": [(0.0, 1.0, 2.0, 3.0, 4.0)],
                        "misses": 0,
                        "last_color_t": None,
                        "last_crop_t": None,
                        "color_samples": [],
                        "crops": [],
                    }
                ],
                "ball": [],
            },
            "closed": [],
        },
        closed_shards=[],
        persisted_closed=0,
    )
    cache_key = tracking._checkpoint_cache_key(checkpoint)
    assert cache_key in tracking._CHECKPOINT_CACHE and cache_key in tracking._CHECKPOINT_VALIDATED
    state.delete_tracking_checkpoint(settings, g["id"])
    assert cache_key not in tracking._CHECKPOINT_CACHE and cache_key not in tracking._CHECKPOINT_VALIDATED
    assert not list(checkpoint.parent.glob("tracking.partial*"))


def test_start_analysis_retry_failed_keeps_tracking_checkpoint(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    state.start_analysis(conn, g["id"])
    state.claim_next_job(conn)
    state.fail_job(conn, g["id"], "boom")
    checkpoint = state.tracking_checkpoint_path(settings, g["id"])
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_bytes(b"partial")
    started = state.start_analysis(conn, g["id"], settings)
    assert started["status"] == "queued" and checkpoint.exists()


def test_recover_interrupted_jobs_marks_running_failed_and_keeps_queued(conn, settings):
    g1, *_ = _game_with_video(conn, settings)
    g2, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g1["id"])
    assert state.claim_next_job(conn) == (g1["id"], "full")
    state.start_analysis(conn, g2["id"])
    assert state.recover_interrupted_jobs(conn) == 1
    recovered = state.get_processing(conn, g1["id"])
    assert recovered["status"] == "failed" and recovered["error"].strip()
    assert games.get_game(conn, g1["id"])["status"] == "failed"
    queued = state.get_processing(conn, g2["id"])
    assert queued["status"] == "queued" and queued["error"] is None
    assert games.get_game(conn, g2["id"])["status"] == "processing"
    assert state.recover_interrupted_jobs(conn) == 0
    retried = state.start_analysis(conn, g1["id"], settings)
    assert retried["status"] == "queued"


def test_claim_next_job_uses_index_and_orders_queued_jobs(conn, settings):
    games_ = [_game_with_video(conn, settings)[0] for _ in range(5)]
    rows = [
        (games_[0]["id"], "full", "done", "2026-01-01 00:00:04"),
        (games_[1]["id"], "redetect", "queued", "2026-01-01 00:00:03"),
        (games_[2]["id"], "full", "failed", "2026-01-01 00:00:00"),
        (games_[3]["id"], "full", "queued", "2026-01-01 00:00:02"),
        (games_[4]["id"], "redetect", "queued", "2026-01-01 00:00:02"),
    ]
    with conn:
        conn.executemany(
            """
            INSERT INTO processing (game_id, kind, stage, status, progress, error, updated_at)
            VALUES (?, ?, NULL, ?, 0, NULL, ?)
            """,
            rows,
        )
    plan = [
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT game_id, kind FROM processing WHERE status = 'queued' ORDER BY updated_at, game_id LIMIT 1"
        )
    ]
    assert any("idx_processing_status" in detail for detail in plan)
    assert not any("SCAN processing" in detail or "TEMP B-TREE" in detail for detail in plan)
    assert state.claim_next_job(conn) == (games_[3]["id"], "full")
    assert state.claim_next_job(conn) == (games_[4]["id"], "redetect")
    assert state.claim_next_job(conn) == (games_[1]["id"], "redetect")
    assert state.claim_next_job(conn) is None


def test_claim_next_job_empty_queue_starts_no_transaction(conn):
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        assert state.claim_next_job(conn) is None
    finally:
        conn.set_trace_callback(None)
    assert not conn.in_transaction
    assert not any(stmt.strip().upper().startswith(("BEGIN", "UPDATE", "INSERT", "DELETE")) for stmt in statements)


def test_concurrent_claim_next_job_has_single_winner(conn, settings):
    import threading

    from hoopstats.db import open_db

    g, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g["id"])
    conns = [open_db(settings.data_dir), open_db(settings.data_dir)]
    barrier = threading.Barrier(2)
    results: list[object] = []

    def run(c):
        barrier.wait()
        results.append(state.claim_next_job(c))

    threads = [threading.Thread(target=run, args=(c,)) for c in conns]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert not any(thread.is_alive() for thread in threads)
    finally:
        for c in conns:
            c.close()
    assert len(results) == 2
    assert results.count(None) == 1
    assert [r for r in results if r is not None] == [(g["id"], "full")]


def _traced(conn, fn, *args):
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        result = fn(conn, *args)
    finally:
        conn.set_trace_callback(None)
    return result, statements


def test_processing_state_statement_counts_and_parity(conn, settings):
    g, *_ = _game_with_video(conn, settings)
    gid = g["id"]

    idle, stmts = _traced(conn, state.get_processing, gid)
    assert len(stmts) == 1
    assert idle == {
        "game_id": gid,
        "kind": None,
        "stage": None,
        "status": "idle",
        "progress": 0.0,
        "eta_s": None,
        "error": None,
        "updated_at": None,
    }

    with pytest.raises(NotFound, match="^game 999 not found$"):
        state.get_processing(conn, 999)

    state.start_analysis(conn, gid)
    state.claim_next_job(conn)
    active, stmts = _traced(conn, state.get_processing, gid)
    assert len(stmts) == 1
    assert active == {
        "game_id": gid,
        "kind": "full",
        "stage": "probe",
        "status": "running",
        "progress": 0.0,
        "eta_s": None,
        "error": None,
        "updated_at": active["updated_at"],
    }
    assert active["updated_at"] is not None

    staged, stmts = _traced(conn, state.mark_stage, gid, "tracking", 0.35)
    assert len(stmts) == 3
    assert staged["stage"] == "tracking" and staged["progress"] == 0.35
    assert staged["status"] == "running" and staged["game_id"] == gid

    done, stmts = _traced(conn, state.finish_job, gid)
    assert len(stmts) == 4
    assert done["status"] == "done" and done["stage"] == "done" and done["progress"] == 1.0
    assert done["error"] is None and games.get_game(conn, gid)["status"] == "ready"

    g2, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g2["id"])
    state.claim_next_job(conn)
    failed, stmts = _traced(conn, state.fail_job, g2["id"], "  boom  ")
    assert len(stmts) == 4
    assert failed["status"] == "failed" and failed["error"] == "boom"
    assert games.get_game(conn, g2["id"])["status"] == "failed"


def test_processing_actions_validate_and_missing_row_does_not_mutate_game(conn, settings):
    g, *_ = _game_with_video(conn, settings)
    gid = g["id"]
    with pytest.raises(NotFound, match=f"^processing for game {gid} not found$"):
        state.mark_stage(conn, gid, "tracking", 0.35)
    with pytest.raises(NotFound, match=f"^processing for game {gid} not found$"):
        state.finish_job(conn, gid)
    with pytest.raises(NotFound, match=f"^processing for game {gid} not found$"):
        state.fail_job(conn, gid, "boom")
    assert games.get_game(conn, gid)["status"] == "uploaded"

    state.start_analysis(conn, gid)
    state.claim_next_job(conn)
    with pytest.raises(Invalid, match="unknown pipeline stage"):
        state.mark_stage(conn, gid, "bogus", 0.35)
    with pytest.raises(Invalid, match="finite number between 0 and 1"):
        state.mark_stage(conn, gid, "tracking", 1.5)
    with pytest.raises(Invalid, match="error must not be empty"):
        state.fail_job(conn, gid, "   ")
    assert state.get_processing(conn, gid)["stage"] == "probe"


def test_mark_stage_validates_and_persists_eta(conn, settings):
    g, *_ = _game_with_video(conn, settings)
    gid = g["id"]
    state.start_analysis(conn, gid)
    state.claim_next_job(conn)

    staged = state.mark_stage(conn, gid, "tracking", 0.4, eta_s=12.5)
    assert staged["eta_s"] == 12.5
    assert state.get_processing(conn, gid)["eta_s"] == 12.5
    for bad in (True, "5", float("nan"), float("inf"), -1):
        with pytest.raises(Invalid, match="eta_s"):
            state.mark_stage(conn, gid, "tracking", 0.4, eta_s=bad)
    assert state.get_processing(conn, gid)["eta_s"] == 12.5

    cleared = state.mark_stage(conn, gid, "tracking", 0.5)
    assert cleared["eta_s"] is None
    assert state.get_processing(conn, gid)["eta_s"] is None


def test_eta_resets_on_job_operations(conn, settings):
    g1, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g1["id"])
    state.claim_next_job(conn)
    state.mark_stage(conn, g1["id"], "tracking", 0.4, eta_s=9.5)
    assert state.finish_job(conn, g1["id"])["eta_s"] is None
    assert state.get_processing(conn, g1["id"])["eta_s"] is None

    g2, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g2["id"])
    state.claim_next_job(conn)
    state.mark_stage(conn, g2["id"], "tracking", 0.4, eta_s=8.5)
    assert state.fail_job(conn, g2["id"], "boom")["eta_s"] is None
    assert state.get_processing(conn, g2["id"])["eta_s"] is None

    g3, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g3["id"])
    state.claim_next_job(conn)
    state.mark_stage(conn, g3["id"], "tracking", 0.4, eta_s=7.5)
    assert state.recover_interrupted_jobs(conn) == 1
    assert state.get_processing(conn, g3["id"])["eta_s"] is None

    g4, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g4["id"])
    with conn:
        conn.execute("UPDATE processing SET eta_s = 4.2 WHERE game_id = ?", (g4["id"],))
    assert state.get_processing(conn, g4["id"])["eta_s"] == 4.2
    assert state.claim_next_job(conn) == (g4["id"], "full")
    assert state.get_processing(conn, g4["id"])["eta_s"] is None

    g5, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g5["id"])
    state.claim_next_job(conn)
    state.mark_stage(conn, g5["id"], "tracking", 0.4, eta_s=6.1)
    with conn:
        conn.execute("UPDATE processing SET status = 'done', stage = 'done' WHERE game_id = ?", (g5["id"],))
    assert state.restart_analysis(conn, g5["id"], settings)["eta_s"] is None
    assert state.claim_next_job(conn) == (g5["id"], "full")
    state.finish_job(conn, g5["id"])

    g6, *_ = _game_with_video(conn, settings)
    state.tracking_artifact_path(settings, g6["id"]).parent.mkdir(parents=True, exist_ok=True)
    state.tracking_artifact_path(settings, g6["id"]).write_text("{}")
    state.start_analysis(conn, g6["id"])
    state.claim_next_job(conn)
    state.mark_stage(conn, g6["id"], "tracking", 0.4, eta_s=5.3)
    with conn:
        conn.execute("UPDATE processing SET status = 'done', stage = 'done' WHERE game_id = ?", (g6["id"],))
    assert state.schedule_redetect(conn, settings, g6["id"]) is True
    assert state.get_processing(conn, g6["id"])["eta_s"] is None


def test_concurrent_start_analysis_cannot_overwrite_active_job(conn, settings):
    import threading

    from hoopstats.db import open_db

    g, *_ = _game_with_video(conn, settings)
    other = open_db(settings.data_dir)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute(
            """
            INSERT INTO processing (game_id, kind, stage, status, progress, error, updated_at)
            VALUES (?, 'full', NULL, 'queued', 0, NULL, datetime('now'))
            """,
            (g["id"],),
        )
        result: list[object] = []

        def run():
            try:
                state.start_analysis(conn, g["id"], settings)
            except Exception as exc:
                result.append(exc)

        thread = threading.Thread(target=run)
        thread.start()
        import time

        time.sleep(0.1)
        other.commit()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert len(result) == 1 and isinstance(result[0], Conflict)
    finally:
        other.close()
