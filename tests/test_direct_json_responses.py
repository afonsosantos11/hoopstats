import json
import re
import subprocess
from datetime import date

import fastapi.routing as fastapi_routing
from fastapi import APIRouter, Depends, FastAPI, Response
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from hoopstats import tracks
from hoopstats.api import games as games_api
from hoopstats.api.app import create_app
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.db import open_db
from hoopstats.pipeline import state

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]
JPEG = b"\xff\xd8fake-poster\xff\xd9"


class IdleWorker:
    def start(self):
        pass

    def stop(self):
        pass

    def notify(self):
        pass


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


def _assert_no_sa_keys(value):
    if isinstance(value, dict):
        assert all(not (isinstance(key, str) and key.startswith("_sa")) for key in value)
        for item in value.values():
            _assert_no_sa_keys(item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_sa_keys(item)


def test_all_api_operations_bypass_jsonable_encoder(settings, monkeypatch):
    with TestClient(create_app(settings, worker=IdleWorker())) as client:
        spec = client.get("/openapi.json").json()
        all_ops = {
            (method.upper(), path)
            for path, operations in spec["paths"].items()
            for method in operations
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
        }
        assert len(all_ops) == 48

        def fail_encoder(*args, **kwargs):
            raise AssertionError("jsonable_encoder must not run for plain-data endpoints")

        monkeypatch.setattr(fastapi_routing, "jsonable_encoder", fail_encoder)
        monkeypatch.setattr(
            games_api.subprocess,
            "run",
            lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, stdout=JPEG, stderr=b""),
        )
        exercised: list[tuple[str, str]] = []

        def call(method, path, expected=200, **kwargs):
            response = client.request(method, path, **kwargs)
            assert response.status_code == expected, (method, path, response.status_code, response.text[:200])
            exercised.append((method.upper(), path.split("?", 1)[0]))
            if response.headers.get("content-type", "").startswith("application/json") and response.content:
                _assert_no_sa_keys(json.loads(response.content))
            if expected == 204:
                assert response.content == b""
            return response

        call("GET", "/api/health")
        call("GET", "/api/config")
        home = call("POST", "/api/teams", json={"name": "Café 東京 🔥"}, expected=201).json()
        away = call("POST", "/api/teams", json={"name": "Northside"}, expected=201).json()
        call("GET", "/api/teams")
        call("PATCH", f"/api/teams/{home['id']}", json={"name": "Renamed Café"})
        ana = call(
            "POST",
            f"/api/teams/{home['id']}/players",
            json={"name": "Ana Ferreira", "number": "23"},
            expected=201,
        ).json()
        extra_player = call(
            "POST",
            f"/api/teams/{home['id']}/players",
            json={"name": "Bea", "number": "7"},
            expected=201,
        ).json()
        call("PATCH", f"/api/players/{ana['id']}", json={"number": "24"})
        call("DELETE", f"/api/players/{extra_player['id']}", expected=204)
        game = call(
            "POST",
            "/api/games",
            json={"title": "Café vs Tokyo", "home_team_id": home["id"], "away_team_id": away["id"]},
            expected=201,
        ).json()
        game_id = game["id"]
        call("GET", "/api/games")
        call("GET", "/api/games/overview")
        call("GET", f"/api/games/{game_id}")
        call("PATCH", f"/api/games/{game_id}", json={"title": "Café 2"})
        call(
            "PUT",
            f"/api/games/{game_id}/periods",
            json={"periods": [{"label": "Q1", "start_s": 0, "end_s": 600}]},
        )
        call("POST", f"/api/games/{game_id}/swap-teams")
        event = call(
            "POST",
            f"/api/games/{game_id}/events",
            json={
                "type": "shot",
                "start_s": 10.5,
                "player_id": ana["id"],
                "payload": {"made": True, "points": 3, "x": 1.0, "y": 0.1},
            },
            expected=201,
        ).json()
        extra_event = call(
            "POST",
            f"/api/games/{game_id}/events",
            json={"type": "rebound", "start_s": 20.5, "player_id": ana["id"], "payload": {}},
            expected=201,
        ).json()
        call("GET", f"/api/games/{game_id}/events")
        call("GET", f"/api/games/{game_id}/events?status=confirmed")
        call("GET", f"/api/games/{game_id}/review")
        call("GET", f"/api/games/{game_id}/review-state")
        call("GET", f"/api/games/{game_id}/stats")
        call("GET", f"/api/games/{game_id}/pending")
        call(
            "PATCH",
            f"/api/events/{event['id']}",
            json={"payload": {"made": True, "points": 3, "x": 2.5}},
        )
        call(
            "PATCH",
            f"/api/games/{game_id}/events/batch",
            json={"updates": [{"id": event["id"], "changes": {"status": "confirmed"}}]},
        )
        call("DELETE", f"/api/events/{extra_event['id']}", expected=204)
        call(
            "POST",
            "/api/calibration/preview",
            json={"court_standard": "FIBA", "width": 1920, "height": 1080, "points": SQUARE},
        )
        preset = call(
            "POST",
            "/api/presets",
            json={"name": "Café Court", "court_standard": "FIBA", "points": SQUARE},
            expected=201,
        ).json()
        call("GET", "/api/presets")
        call("PATCH", f"/api/presets/{preset['id']}", json={"name": "Café Court 2"})
        extra_preset = call(
            "POST",
            "/api/presets",
            json={"name": "Second Court", "court_standard": "NBA", "points": SQUARE},
            expected=201,
        ).json()
        call("DELETE", f"/api/presets/{extra_preset['id']}", expected=204)
        call("PUT", f"/api/games/{game_id}/calibration", json={"points": SQUARE})
        conn = open_db(settings.data_dir)
        track = tracks.create_track(conn, game_id, "player", 0, 600)
        conn.close()
        segment = track["segments"][0]
        call("GET", f"/api/games/{game_id}/tracks")
        call("GET", f"/api/games/{game_id}/identity")
        call("GET", f"/api/tracks/{track['id']}")
        call("PUT", f"/api/segments/{segment['id']}", json={"player_id": ana["id"]})
        call("POST", f"/api/segments/{segment['id']}/split", json={"at_s": 300})
        call("PUT", f"/api/tracks/{track['id']}", json={"team_id": home["id"]})
        call("PUT", f"/api/tracks/{track['id']}/player", json={"player_id": ana["id"]})
        call("GET", f"/api/games/{game_id}/jersey-reads")
        call("GET", f"/api/games/{game_id}/export.csv")
        call("GET", f"/api/games/{game_id}/export.json")
        call("POST", f"/api/games/{game_id}/video", files={"file": ("clip.mp4", b"video", "video/mp4")})
        call("GET", f"/api/games/{game_id}/video")
        call("GET", f"/api/games/{game_id}/frame.jpg", params={"t": 1.0})
        call("POST", f"/api/games/{game_id}/analysis", expected=202)
        conn = open_db(settings.data_dir)
        state.claim_next_job(conn)
        state.finish_job(conn, game_id)
        conn.close()
        call("POST", f"/api/games/{game_id}/analysis/restart", expected=202)
        call("GET", f"/api/games/{game_id}/analysis")
        extra_game = call(
            "POST",
            "/api/games",
            json={"title": "Delete Me", "home_team_id": home["id"], "away_team_id": away["id"]},
            expected=201,
        ).json()
        call("DELETE", f"/api/games/{extra_game['id']}", expected=204)
        extra_team = call("POST", "/api/teams", json={"name": "Delete Team"}, expected=201).json()
        call("DELETE", f"/api/teams/{extra_team['id']}", expected=204)

        patterns = [
            (method, path, re.compile("^" + re.sub(r"\{[^/]+\}", "[^/]+", path) + "$")) for method, path in all_ops
        ]
        covered: set[tuple[str, str]] = set()
        for method, path in exercised:
            matches = [
                (op_method, op_path)
                for op_method, op_path, pattern in patterns
                if op_method == method and pattern.match(path)
            ]
            exact = [match for match in matches if match[1] == path]
            if exact:
                matches = exact
            assert len(matches) == 1, (method, path, matches)
            covered.add(matches[0])
        assert covered == all_ops, sorted(all_ops - covered)


def test_none_and_bodyless_statuses_match_defaults(monkeypatch):
    statuses = (200, 204, 205, 304, 100)
    values = (None, {"a": 1}, "value", [1, 2, 3])

    def build(router_class):
        app = FastAPI()
        router = router_class()
        for status in statuses:
            for index, value in enumerate(values):

                def endpoint(value=value):
                    return value

                router.add_api_route(
                    f"/status/{status}/{index}",
                    endpoint,
                    methods=["GET"],
                    status_code=status,
                )
        app.include_router(router)
        return app

    baseline = build(APIRouter)
    optimized = build(JSONAPIRouter)
    with TestClient(baseline) as base_client, TestClient(optimized) as opt_client:
        for status in statuses:
            for index in range(len(values)):
                path = f"/status/{status}/{index}"
                expected = base_client.get(path, headers={"Accept-Encoding": "identity"})
                actual = opt_client.get(path, headers={"Accept-Encoding": "identity"})
                assert actual.status_code == expected.status_code == status
                assert dict(actual.headers) == dict(expected.headers), path
                assert actual.content == expected.content, path

        def fail_encoder(*args, **kwargs):
            raise AssertionError("jsonable_encoder must not run for None or plain results")

        monkeypatch.setattr(fastapi_routing, "jsonable_encoder", fail_encoder)
        for status in statuses:
            for index in range(len(values)):
                response = opt_client.get(f"/status/{status}/{index}", headers={"Accept-Encoding": "identity"})
                assert response.status_code == status


def test_default_response_class_overrides_preserved():
    def router_with_hello():
        router = JSONAPIRouter()

        @router.get("/hello")
        def hello():
            return "hello"

        return router

    expected = (200, "text/plain; charset=utf-8", b"hello")

    def assert_plain(app):
        with TestClient(app) as client:
            response = client.get("/hello")
            assert (response.status_code, response.headers["content-type"], response.content) == expected

    router = JSONAPIRouter(default_response_class=PlainTextResponse)

    @router.get("/hello")
    def router_level():
        return "hello"

    app = FastAPI()
    app.include_router(router)
    assert_plain(app)

    app = FastAPI()
    app.include_router(router_with_hello(), default_response_class=PlainTextResponse)
    assert_plain(app)

    outer = APIRouter()
    outer.include_router(router_with_hello(), default_response_class=PlainTextResponse)
    app = FastAPI()
    app.include_router(outer)
    assert_plain(app)

    outer = APIRouter()
    outer.include_router(router_with_hello())
    app = FastAPI()
    app.include_router(outer, default_response_class=PlainTextResponse)
    assert_plain(app)

    app = FastAPI(default_response_class=PlainTextResponse)
    app.include_router(router_with_hello())
    assert_plain(app)


def test_injected_response_headers_cookies_and_status_preserved():
    app = FastAPI()
    router = JSONAPIRouter()

    @router.get("/sync")
    def sync(response: Response):
        response.headers["X-H"] = "1"
        response.set_cookie("c", "v")
        response.status_code = 203
        return {"ok": True}

    @router.get("/async")
    async def async_route(response: Response):
        response.headers["X-H"] = "1"
        response.set_cookie("c", "v")
        response.status_code = 203
        return {"ok": True}

    app.include_router(router)
    with TestClient(app) as client:
        for path in ("/sync", "/async"):
            response = client.get(path)
            assert response.status_code == 203
            assert response.headers["x-h"] == "1"
            assert "c=v" in response.headers["set-cookie"]
            assert response.headers["content-type"] == "application/json"
            assert response.json() == {"ok": True}


def test_injected_response_through_dependencies_preserved():
    def dep(response: Response):
        response.headers["X-Dep"] = "1"
        response.set_cookie("d", "1")
        response.status_code = 203

    async def async_dep(response: Response):
        dep(response)
        response.headers["X-Async"] = "1"

    def nested_leaf(response: Response):
        response.headers["X-Nested"] = "1"
        response.set_cookie("n", "1")
        response.status_code = 203

    def middle(x=Depends(nested_leaf)):
        pass

    app = FastAPI()
    router = JSONAPIRouter()

    @router.get("/endpoint-dep")
    def endpoint_dep(x=Depends(dep)):
        return {"ok": True}

    @router.get("/route-dep", dependencies=[Depends(dep)])
    def route_dep():
        return {"ok": True}

    @router.get("/async-dep")
    async def async_route_dep(x=Depends(async_dep)):
        return {"ok": True}

    @router.get("/nested-dep")
    def nested_dep(x=Depends(middle)):
        return {"ok": True}

    router_level = JSONAPIRouter(dependencies=[Depends(dep)])

    @router_level.get("/router-dep")
    def router_dep():
        return {"ok": True}

    included = JSONAPIRouter()

    @included.get("/include-dep")
    def include_dep():
        return {"ok": True}

    app.include_router(router)
    app.include_router(router_level)
    app.include_router(included, dependencies=[Depends(dep)])

    with TestClient(app) as client:
        for path in ("/endpoint-dep", "/route-dep", "/router-dep", "/include-dep"):
            response = client.get(path)
            assert response.status_code == 203, path
            assert response.headers["x-dep"] == "1", path
            assert "d=1" in response.headers["set-cookie"], path
            assert response.headers["content-type"] == "application/json", path
            assert response.json() == {"ok": True}, path

        async_response = client.get("/async-dep")
        assert async_response.status_code == 203
        assert async_response.headers["x-dep"] == "1"
        assert async_response.headers["x-async"] == "1"
        assert "d=1" in async_response.headers["set-cookie"]
        assert async_response.json() == {"ok": True}

        nested_response = client.get("/nested-dep")
        assert nested_response.status_code == 203
        assert nested_response.headers["x-nested"] == "1"
        assert "n=1" in nested_response.headers["set-cookie"]
        assert nested_response.json() == {"ok": True}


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
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    identity_params = {p["name"] for p in spec["paths"]["/api/games/{game_id}/identity"]["get"]["parameters"]}
    assert {"game_id", "offset", "limit"} <= identity_params
    assert "requestBody" in spec["paths"]["/api/games"]["post"]
    assert "requestBody" in spec["paths"]["/api/games/{game_id}/events"]["post"]
    assert client.get("/api/games/not-an-int").status_code == 422
    assert client.post("/api/games", json={"title": "Missing teams"}).status_code == 422
    missing = client.get("/api/games/999/events")
    assert missing.status_code == 404 and missing.json()["detail"] == "game 999 not found"


def test_router_fallback_for_custom_annotated_and_nan_routes():
    app = FastAPI()
    router = JSONAPIRouter()

    @router.post("/created", status_code=201)
    def created():
        return {"id": 1}

    @router.get("/custom")
    def custom():
        return {"when": [date(2026, 1, 2)], "tags": {"a"}}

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
        assert custom_response.json() == {"when": ["2026-01-02"], "tags": ["a"]}
        assert client.get("/annotated").json() == {"ok": True}
        gone_response = client.delete("/gone")
        assert gone_response.status_code == 204 and gone_response.content == b""
    with TestClient(app, raise_server_exceptions=False) as failing:
        assert failing.get("/nan").status_code == 500
