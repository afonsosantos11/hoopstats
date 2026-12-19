import io

from hoopstats import games


class FakeWorker:
    def __init__(self):
        self.notified = 0
        self.stopped = 0
        self.started = 0

    def start(self):
        self.started += 1

    def notify(self):
        self.notified += 1

    def stop(self):
        self.stopped += 1


def _game(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    return client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json(), h, a


def _app_with_worker(settings):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app

    worker = FakeWorker()
    return TestClient(create_app(settings, worker=worker)), worker


def test_analysis_routes_and_validation(settings):
    client, _ = _app_with_worker(settings)
    with client:
        g, h, a = _game(client)
        assert client.post(f"/api/games/{g['id']}/analysis").status_code == 422  # no video yet
        from hoopstats.db import open_db
        from hoopstats.pipeline import state

        conn = open_db(settings.data_dir)
        games.save_video(conn, settings, g["id"], "clip.mp4", io.BytesIO(b"fake"))
        conn.close()
        r = client.post(f"/api/games/{g['id']}/analysis")
        assert r.status_code == 202
        assert r.json()["status"] == "queued" and r.json()["kind"] == "full"
        assert client.post(f"/api/games/{g['id']}/analysis").status_code == 409
        assert client.get(f"/api/games/{g['id']}/analysis").json()["status"] == "queued"
        assert client.get("/api/games/999/analysis").status_code == 404
        assert client.app.state.worker.notified == 1
        assert client.post(f"/api/games/{g['id']}/analysis/restart").status_code == 409
        # finish the queued job first: restart is rejected while a job is active
        conn = open_db(settings.data_dir)
        state.claim_next_job(conn)
        state.finish_job(conn, g["id"])
        conn.close()
        assert client.post(f"/api/games/{g['id']}/analysis/restart").status_code == 202
        assert client.app.state.worker.notified == 2
        assert client.get(f"/api/games/{g['id']}/analysis").json()["kind"] == "full"
    assert client.app.state.worker.stopped == 1


def test_calibration_and_court_standard_edits_schedule_redetect(settings):
    client, _ = _app_with_worker(settings)
    with client:
        g, h, a = _game(client)
        from hoopstats.db import open_db
        from hoopstats.pipeline import state

        conn = open_db(settings.data_dir)
        games.save_video(conn, settings, g["id"], "clip.mp4", io.BytesIO(b"fake"))
        art = settings.data_dir / "games" / str(g["id"]) / "tracking.json"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_text("{}")
        conn.close()
        pts = [
            {"u": 100, "v": 500, "x": 0, "y": 0},
            {"u": 900, "v": 500, "x": 28, "y": 0},
            {"u": 900, "v": 100, "x": 28, "y": 15},
            {"u": 100, "v": 100, "x": 0, "y": 15},
        ]
        r = client.put(f"/api/games/{g['id']}/calibration", json={"points": pts})
        assert r.status_code == 200
        assert client.app.state.worker.notified == 1
        assert client.get(f"/api/games/{g['id']}/analysis").json()["kind"] == "redetect"
        conn = open_db(settings.data_dir)
        state.claim_next_job(conn)
        state.finish_job(conn, g["id"])
        conn.close()
        r = client.patch(f"/api/games/{g['id']}", json={"court_standard": "NBA"})
        assert r.status_code == 200 and r.json()["calibration"] is None
        assert client.app.state.worker.notified == 2
        assert client.get(f"/api/games/{g['id']}/analysis").json()["status"] == "queued"


def test_analysis_on_done_game_conflicts_and_restart_requeues(settings):
    client, _ = _app_with_worker(settings)
    with client:
        g, h, a = _game(client)
        from hoopstats.db import open_db
        from hoopstats.pipeline import state

        conn = open_db(settings.data_dir)
        games.save_video(conn, settings, g["id"], "clip.mp4", io.BytesIO(b"fake"))
        state.start_analysis(conn, g["id"])
        state.claim_next_job(conn)
        state.finish_job(conn, g["id"])
        conn.close()
        r = client.post(f"/api/games/{g['id']}/analysis")
        assert r.status_code == 409 and "restart" in r.json()["detail"]
        assert client.post(f"/api/games/{g['id']}/analysis/restart").status_code == 202


def test_startup_recovers_interrupted_jobs_and_starts_worker(settings):
    from hoopstats import games, rosters
    from hoopstats.db import open_db
    from hoopstats.pipeline import state

    conn = open_db(settings.data_dir)
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    with conn:
        conn.execute("UPDATE games SET video_path = ? WHERE id = ?", (f"games/{g['id']}/source.mp4", g["id"]))
    state.start_analysis(conn, g["id"])
    assert state.claim_next_job(conn) == (g["id"], "full")
    conn.close()

    client, worker = _app_with_worker(settings)
    with client:
        assert worker.started == 1
        conn = open_db(settings.data_dir)
        try:
            proc = state.get_processing(conn, g["id"])
            assert proc["status"] == "failed" and proc["error"].strip()
            assert games.get_game(conn, g["id"])["status"] == "failed"
        finally:
            conn.close()
        r = client.post(f"/api/games/{g['id']}/analysis")
        assert r.status_code == 202 and r.json()["status"] == "queued"
    assert client.app.state.worker.stopped == 1
