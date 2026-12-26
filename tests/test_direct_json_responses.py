import json
from datetime import date

import fastapi.routing as fastapi_routing
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hoopstats import tracks
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.db import open_db

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]


def _seed(client, settings):
    home = client.post("/api/teams", json={"name": "Café 東京 🔥"}).json()
    away = client.post("/api/teams", json={"name": "Northside"}).json()
    ana = client.post(f"/api/teams/{home['id']}/players", json={"name": "Ana Ferreira", "number": "23"}).json()
    game = client.post(
        "/api/games",
        json={"title": "Café vs Tokyo", "home_team_id": home["id"], "away_team_id": away["id"]},
    ).json()
    event = client.post(
        f"/api/games/{game['id']}/events",
        json={
            "type": "shot",
            "start_s": 10.5,
            "player_id": ana["id"],
            "payload": {"made": True, "points": 3, "x": 1.0, "y": 0.1},
        },
    ).json()
    preset = client.post(
        "/api/presets",
        json={"name": "Café Court", "court_standard": "FIBA", "points": SQUARE},
    ).json()
    conn = open_db(settings.data_dir)
    track = tracks.create_track(conn, game["id"], "player", 0, 600)
    conn.close()
    return {
        "home": home,
        "away": away,
        "ana": ana,
        "game": game,
        "event": event,
        "preset": preset,
        "track": track,
        "segment": track["segments"][0],
    }


def test_plain_endpoints_skip_jsonable_encoder(client, settings, monkeypatch):
    seeded = _seed(client, settings)
    home, away, game, event, preset = (
        seeded["home"],
        seeded["away"],
        seeded["game"],
        seeded["event"],
        seeded["preset"],
    )

    def fail_encoder(*args, **kwargs):
        raise AssertionError("jsonable_encoder must not run for plain-data endpoints")

    monkeypatch.setattr(fastapi_routing, "jsonable_encoder", fail_encoder)
    cases = [
        ("get", "/api/health", None, 200),
        ("get", "/api/config", None, 200),
        ("get", "/api/teams", None, 200),
        ("get", "/api/presets", None, 200),
        ("get", "/api/games", None, 200),
        ("get", "/api/games/overview", None, 200),
        ("get", f"/api/games/{game['id']}", None, 200),
        ("get", f"/api/games/{game['id']}/events", None, 200),
        ("get", f"/api/games/{game['id']}/events?status=confirmed", None, 200),
        ("get", f"/api/games/{game['id']}/review", None, 200),
        ("get", f"/api/games/{game['id']}/review-state", None, 200),
        ("get", f"/api/games/{game['id']}/stats", None, 200),
        ("get", f"/api/games/{game['id']}/pending", None, 200),
        ("get", f"/api/games/{game['id']}/tracks", None, 200),
        ("get", f"/api/games/{game['id']}/identity", None, 200),
        ("get", f"/api/games/{game['id']}/jersey-reads", None, 200),
        ("get", f"/api/games/{game['id']}/analysis", None, 200),
        ("get", f"/api/games/{game['id']}/export.json", None, 200),
        ("get", f"/api/games/{game['id']}/export.csv", None, 200),
        ("get", f"/api/tracks/{seeded['track']['id']}", None, 200),
        ("post", "/api/teams", {"name": "New Team"}, 201),
        ("patch", f"/api/teams/{home['id']}", {"name": "Renamed Café"}, 200),
        ("post", f"/api/teams/{home['id']}/players", {"name": "Bea", "number": "7"}, 201),
        ("patch", f"/api/players/{seeded['ana']['id']}", {"number": "24"}, 200),
        (
            "post",
            "/api/games",
            {"title": "Second", "home_team_id": home["id"], "away_team_id": away["id"]},
            201,
        ),
        ("patch", f"/api/games/{game['id']}", {"title": "Café 2"}, 200),
        ("post", f"/api/games/{game['id']}/swap-teams", None, 200),
        (
            "post",
            f"/api/games/{game['id']}/events",
            {"type": "rebound", "start_s": 20.5, "player_id": seeded["ana"]["id"], "payload": {}},
            201,
        ),
        (
            "patch",
            f"/api/events/{event['id']}",
            {"payload": {"made": True, "points": 3, "x": 2.5}},
            200,
        ),
        (
            "post",
            "/api/calibration/preview",
            {"court_standard": "FIBA", "width": 1920, "height": 1080, "points": SQUARE},
            200,
        ),
        ("put", f"/api/games/{game['id']}/calibration", {"points": SQUARE}, 200),
        (
            "post",
            "/api/presets",
            {"name": "Second Court", "court_standard": "NBA", "points": SQUARE},
            201,
        ),
        ("patch", f"/api/presets/{preset['id']}", {"name": "Café Court 2"}, 200),
        ("put", f"/api/segments/{seeded['segment']['id']}", {"player_id": seeded["ana"]["id"]}, 200),
        ("post", f"/api/segments/{seeded['segment']['id']}/split", {"at_s": 300}, 200),
        ("put", f"/api/tracks/{seeded['track']['id']}", {"team_id": home["id"]}, 200),
        ("put", f"/api/tracks/{seeded['track']['id']}/player", {"player_id": seeded["ana"]["id"]}, 200),
    ]
    for method, path, body, expected in cases:
        kwargs = {} if body is None else {"json": body}
        r = getattr(client, method)(path, **kwargs)
        assert r.status_code == expected, (method, path, r.status_code, r.text[:200])
        assert r.headers["content-type"] == "application/json" or path.endswith(".csv")

    upload = client.post(f"/api/games/{game['id']}/video", files={"file": ("clip.mp4", b"fake", "video/mp4")})
    assert upload.status_code == 200 and upload.headers["content-type"] == "application/json"


def test_direct_json_bytes_match_default_encoding_for_unicode_and_floats(client, settings):
    seeded = _seed(client, settings)
    game_id = seeded["game"]["id"]
    paths = [
        "/api/teams",
        f"/api/games/{game_id}/events",
        f"/api/games/{game_id}/stats",
        "/api/presets",
    ]
    for path in paths:
        response = client.get(path, headers={"Accept-Encoding": "identity"})
        assert response.status_code == 200
        expected = json.dumps(response.json(), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        assert response.content == expected
        assert response.headers["content-type"] == "application/json"
        assert response.headers["content-length"] == str(len(expected))

    teams = client.get("/api/teams", headers={"Accept-Encoding": "identity"}).content
    assert b"Caf\xc3\xa9" in teams and b"\xe6\x9d\xb1\xe4\xba\xac" in teams

    created = client.post(
        f"/api/games/{game_id}/events",
        headers={"Accept-Encoding": "identity"},
        json={
            "type": "shot",
            "start_s": 30,
            "player_id": seeded["ana"]["id"],
            "payload": {"made": True, "points": 2, "x": 1.0, "y": 0.1},
        },
    )
    assert created.status_code == 201
    expected_created = json.dumps(created.json(), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    assert created.content == expected_created
    assert b'"x":1.0' in created.content and b'"y":0.1' in created.content


def test_direct_json_gzip_and_headers_unchanged(client, settings):
    seeded = _seed(client, settings)
    path = f"/api/games/{seeded['game']['id']}/review-state"
    identity = client.get(path, headers={"Accept-Encoding": "identity"})
    compressed = client.get(path, headers={"Accept-Encoding": "gzip"})
    assert identity.status_code == compressed.status_code == 200
    assert len(identity.content) > 500
    assert identity.headers["content-type"] == "application/json"
    assert identity.headers["content-length"] == str(len(identity.content))
    assert identity.headers["vary"] == "Accept-Encoding"
    assert "content-encoding" not in identity.headers
    assert compressed.headers["content-encoding"] == "gzip"
    assert compressed.headers["vary"] == "Accept-Encoding"
    assert compressed.headers["content-length"] == str(compressed.num_bytes_downloaded)
    assert compressed.num_bytes_downloaded < len(identity.content)
    assert compressed.content == identity.content
    assert compressed.json() == identity.json()


def test_exports_keep_download_headers_and_content(client, settings):
    seeded = _seed(client, settings)
    game_id = seeded["game"]["id"]
    json_export = client.get(f"/api/games/{game_id}/export.json")
    csv_export = client.get(f"/api/games/{game_id}/export.csv")
    assert json_export.status_code == csv_export.status_code == 200
    assert json_export.headers["content-type"] == "application/json"
    assert json_export.headers["content-disposition"] == 'attachment; filename="cafe-vs-tokyo.json"'
    assert csv_export.headers["content-type"].startswith("text/csv")
    assert csv_export.headers["content-disposition"] == 'attachment; filename="cafe-vs-tokyo.csv"'


def test_openapi_and_request_validation_preserved(client):
    assert client.get("/openapi.json").status_code == 200
    spec = client.get("/openapi.json").json()
    identity_params = {p["name"] for p in spec["paths"]["/api/games/{game_id}/identity"]["get"]["parameters"]}
    assert {"game_id", "offset", "limit"} <= identity_params
    assert "requestBody" in spec["paths"]["/api/games"]["post"]
    assert "requestBody" in spec["paths"]["/api/games/{game_id}/events"]["post"]
    assert client.get("/api/games/not-an-int").status_code == 422
    assert client.post("/api/games", json={"title": "Missing teams"}).status_code == 422
    missing = client.get("/api/games/999/events")
    assert missing.status_code == 404 and missing.json()["detail"] == "game 999 not found"


def test_router_skips_annotated_custom_and_204_routes():
    app = FastAPI()
    router = JSONAPIRouter()

    @router.post("/created", status_code=201)
    def created():
        return {"id": 1}

    @router.get("/custom")
    def custom():
        return {"when": date(2026, 1, 2), "tags": {"a"}}

    @router.get("/annotated")
    def annotated() -> dict:
        return {"ok": True}

    @router.get("/nan")
    def nan():
        return {"value": float("nan")}

    @router.delete("/gone", status_code=204)
    def gone():
        return None

    app.include_router(router)
    with TestClient(app) as client:
        created_response = client.post("/created")
        assert created_response.status_code == 201
        assert created_response.content == b'{"id":1}'
        custom_response = client.get("/custom")
        assert custom_response.status_code == 200
        assert custom_response.json() == {"when": "2026-01-02", "tags": ["a"]}
        assert client.get("/annotated").json() == {"ok": True}
        gone_response = client.delete("/gone")
        assert gone_response.status_code == 204 and gone_response.content == b""
    with TestClient(app, raise_server_exceptions=False) as failing:
        assert failing.get("/nan").status_code == 500
