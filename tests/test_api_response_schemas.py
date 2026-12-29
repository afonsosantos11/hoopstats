import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, TypeAdapter, ValidationError

from hoopstats import tracks
from hoopstats.api import schemas
from hoopstats.api.app import create_app
from hoopstats.db import open_db
from hoopstats.pipeline import state

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]
DELTA = {"X-HoopStats-Review-Delta": "1"}


class IdleWorker:
    def start(self):
        pass

    def stop(self):
        pass

    def notify(self):
        pass


def _validate(response, model, status):
    assert response.status_code == status, response.text
    return model.model_validate(response.json()).model_dump()


def _validate_list(response, model, status=200):
    assert response.status_code == status, response.text
    return TypeAdapter(list[model]).validate_python(response.json())


def _collect_refs(node):
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            return {ref.rsplit("/", 1)[-1]}
        refs = set()
        for value in node.values():
            refs.update(_collect_refs(value))
        return refs
    if isinstance(node, list):
        refs = set()
        for value in node:
            refs.update(_collect_refs(value))
        return refs
    return set()


DOCUMENTED_JSON_RESPONSES = [
    ("get", "/api/health", "200", {"HealthOut"}),
    ("get", "/api/config", "200", {"ConfigOut"}),
    ("post", "/api/teams", "201", {"TeamOut"}),
    ("get", "/api/teams", "200", {"TeamOut"}),
    ("patch", "/api/teams/{team_id}", "200", {"TeamOut"}),
    ("post", "/api/teams/{team_id}/players", "201", {"PlayerOut"}),
    ("patch", "/api/players/{player_id}", "200", {"PlayerOut"}),
    ("post", "/api/games", "201", {"GameOut"}),
    ("get", "/api/games", "200", {"GameOut"}),
    ("get", "/api/games/overview", "200", {"GamesOverviewOut"}),
    ("get", "/api/games/{game_id}", "200", {"GameOut"}),
    ("patch", "/api/games/{game_id}", "200", {"GameOut"}),
    ("put", "/api/games/{game_id}/periods", "200", {"GameOut"}),
    ("post", "/api/games/{game_id}/swap-teams", "200", {"GameOut"}),
    ("post", "/api/games/{game_id}/video", "200", {"GameOut"}),
    ("post", "/api/games/{game_id}/events", "201", {"EventOut", "ReviewDeltaOut"}),
    ("get", "/api/games/{game_id}/events", "200", {"EventOut"}),
    ("get", "/api/games/{game_id}/review", "200", {"EventOut"}),
    ("patch", "/api/events/{event_id}", "200", {"EventOut", "ReviewDeltaOut"}),
    ("delete", "/api/events/{event_id}", "200", {"ReviewDeltaOut"}),
    ("post", "/api/calibration/preview", "200", {"CalibrationPreviewOut"}),
    ("post", "/api/presets", "201", {"PresetOut"}),
    ("get", "/api/presets", "200", {"PresetOut"}),
    ("patch", "/api/presets/{preset_id}", "200", {"PresetOut"}),
    ("put", "/api/games/{game_id}/calibration", "200", {"GameOut"}),
    ("get", "/api/games/{game_id}/tracks", "200", {"TrackOut"}),
    ("get", "/api/games/{game_id}/identity", "200", {"IdentityPageOut"}),
    ("get", "/api/tracks/{track_id}", "200", {"TrackOut"}),
    ("put", "/api/segments/{segment_id}", "200", {"SegmentOut"}),
    ("post", "/api/segments/{segment_id}/split", "200", {"SegmentSplitOut"}),
    ("put", "/api/tracks/{track_id}", "200", {"TrackOut"}),
    ("put", "/api/tracks/{track_id}/player", "200", {"TrackOut"}),
    ("get", "/api/games/{game_id}/jersey-reads", "200", {"JerseyReadOut"}),
    ("get", "/api/games/{game_id}/pending", "200", {"PendingCountOut"}),
    ("get", "/api/games/{game_id}/stats", "200", {"GameStatsOut"}),
    ("get", "/api/games/{game_id}/review-state", "200", {"ReviewStateOut"}),
    ("get", "/api/games/{game_id}/export.json", "200", {"GameExportOut"}),
    ("post", "/api/games/{game_id}/analysis", "202", {"ProcessingOut"}),
    ("post", "/api/games/{game_id}/analysis/restart", "202", {"ProcessingOut"}),
    ("get", "/api/games/{game_id}/analysis", "200", {"ProcessingOut"}),
]


def test_endpoint_payloads_validate_against_response_schemas(settings):
    with TestClient(create_app(settings, worker=IdleWorker())) as client:
        _validate(client.get("/api/health"), schemas.HealthOut, 200)
        _validate(client.get("/api/config"), schemas.ConfigOut, 200)

        home = _validate(client.post("/api/teams", json={"name": "Home"}), schemas.TeamOut, 201)
        away = _validate(client.post("/api/teams", json={"name": "Away"}), schemas.TeamOut, 201)
        home = _validate(client.patch(f"/api/teams/{home['id']}", json={"name": "Home 2"}), schemas.TeamOut, 200)
        _validate_list(client.get("/api/teams"), schemas.TeamOut)
        ana = _validate(
            client.post(f"/api/teams/{home['id']}/players", json={"name": "Ana Ferreira", "number": "23"}),
            schemas.PlayerOut,
            201,
        )
        ana = _validate(client.patch(f"/api/players/{ana['id']}", json={"number": "24"}), schemas.PlayerOut, 200)

        game = _validate(
            client.post(
                "/api/games",
                json={"title": "Cafe vs Tokyo", "home_team_id": home["id"], "away_team_id": away["id"]},
            ),
            schemas.GameOut,
            201,
        )
        game_id = game["id"]
        _validate_list(client.get("/api/games"), schemas.GameOut)
        _validate(client.get("/api/games/overview"), schemas.GamesOverviewOut, 200)
        _validate(client.patch(f"/api/games/{game_id}", json={"title": "Cafe 2"}), schemas.GameOut, 200)
        _validate(
            client.put(
                f"/api/games/{game_id}/periods", json={"periods": [{"label": "Q1", "start_s": 0, "end_s": 600}]}
            ),
            schemas.GameOut,
            200,
        )
        _validate(client.post(f"/api/games/{game_id}/swap-teams"), schemas.GameOut, 200)
        _validate(
            client.post(f"/api/games/{game_id}/video", files={"file": ("clip.mp4", b"video", "video/mp4")}),
            schemas.GameOut,
            200,
        )

        _validate(
            client.post(
                "/api/calibration/preview",
                json={"court_standard": "FIBA", "width": 1920, "height": 1080, "points": SQUARE},
            ),
            schemas.CalibrationPreviewOut,
            200,
        )
        preset = _validate(
            client.post("/api/presets", json={"name": "Court", "court_standard": "FIBA", "points": SQUARE}),
            schemas.PresetOut,
            201,
        )
        _validate_list(client.get("/api/presets"), schemas.PresetOut)
        _validate(client.patch(f"/api/presets/{preset['id']}", json={"name": "Court 2"}), schemas.PresetOut, 200)
        _validate(client.put(f"/api/games/{game_id}/calibration", json={"points": SQUARE}), schemas.GameOut, 200)

        event = _validate(
            client.post(
                f"/api/games/{game_id}/events",
                json={
                    "type": "shot",
                    "start_s": 10.5,
                    "player_id": ana["id"],
                    "payload": {"made": True, "points": 3, "x": 1.0, "y": 0.1},
                },
            ),
            schemas.EventOut,
            201,
        )
        extra_event = _validate(
            client.post(
                f"/api/games/{game_id}/events",
                json={"type": "rebound", "start_s": 20.5, "player_id": ana["id"], "payload": {}},
            ),
            schemas.EventOut,
            201,
        )
        _validate_list(client.get(f"/api/games/{game_id}/events"), schemas.EventOut)
        _validate_list(client.get(f"/api/games/{game_id}/review"), schemas.EventOut)
        _validate(
            client.patch(
                f"/api/events/{event['id']}", json={"payload": {"made": False, "points": 3, "x": 1.0, "y": 0.1}}
            ),
            schemas.EventOut,
            200,
        )
        _validate(
            client.patch(
                f"/api/events/{event['id']}",
                headers=DELTA,
                json={"payload": {"made": True, "points": 3, "x": 1.0, "y": 0.1}},
            ),
            schemas.ReviewDeltaOut,
            200,
        )

        _validate(client.get(f"/api/games/{game_id}/pending"), schemas.PendingCountOut, 200)
        _validate(client.get(f"/api/games/{game_id}/stats"), schemas.GameStatsOut, 200)
        _validate(client.get(f"/api/games/{game_id}/review-state"), schemas.ReviewStateOut, 200)
        _validate(client.get(f"/api/games/{game_id}/export.json"), schemas.GameExportOut, 200)

        conn = open_db(settings.data_dir)
        track = tracks.create_track(conn, game_id, "player", 0, 600, team_id=home["id"])
        segment_id = track["segments"][0]["id"]
        with conn:
            conn.execute(
                "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
                (track["id"], "24", 0.95, 1.0),
            )
        conn.close()

        _validate_list(client.get(f"/api/games/{game_id}/tracks"), schemas.TrackOut)
        _validate(client.get(f"/api/games/{game_id}/identity"), schemas.IdentityPageOut, 200)
        _validate(client.get(f"/api/tracks/{track['id']}"), schemas.TrackOut, 200)
        _validate(
            client.put(f"/api/segments/{segment_id}", json={"player_id": ana["id"]}),
            schemas.SegmentOut,
            200,
        )
        _validate(
            client.post(f"/api/segments/{segment_id}/split", json={"at_s": 300}),
            schemas.SegmentSplitOut,
            200,
        )
        _validate(client.put(f"/api/tracks/{track['id']}", json={"team_id": home["id"]}), schemas.TrackOut, 200)
        _validate(
            client.put(f"/api/tracks/{track['id']}/player", json={"player_id": ana["id"]}),
            schemas.TrackOut,
            200,
        )
        reads = _validate_list(client.get(f"/api/games/{game_id}/jersey-reads"), schemas.JerseyReadOut)
        assert reads

        _validate(client.post(f"/api/games/{game_id}/analysis"), schemas.ProcessingOut, 202)
        _validate(client.get(f"/api/games/{game_id}/analysis"), schemas.ProcessingOut, 200)
        conn = open_db(settings.data_dir)
        state.claim_next_job(conn)
        state.finish_job(conn, game_id)
        conn.close()
        _validate(client.post(f"/api/games/{game_id}/analysis/restart"), schemas.ProcessingOut, 202)
        _validate(client.get(f"/api/games/{game_id}/analysis"), schemas.ProcessingOut, 200)

        delta = _validate(
            client.delete(f"/api/events/{extra_event['id']}", headers=DELTA),
            schemas.ReviewDeltaOut,
            200,
        )
        assert delta["event"] is None and delta["deleted"] == [extra_event["id"]]


def test_openapi_documents_response_schema_refs(client):
    spec = client.get("/openapi.json").json()
    for method, path, status, expected in DOCUMENTED_JSON_RESPONSES:
        response = spec["paths"][path][method]["responses"][status]
        schema = response["content"]["application/json"]["schema"]
        assert _collect_refs(schema) == expected, (method, path, status, schema)


def test_strict_schemas_forbid_extra_fields():
    models = [
        value
        for value in vars(schemas).values()
        if isinstance(value, type) and issubclass(value, BaseModel) and value is not BaseModel
    ]
    assert models
    for model in models:
        assert model.model_config.get("extra") == "forbid", model.__name__
    with pytest.raises(ValidationError):
        schemas.TeamOut.model_validate({"id": 1, "name": "Team", "players": [], "unexpected": True})
    with pytest.raises(ValidationError):
        schemas.TeamOut.model_validate(
            {"id": 1, "name": "Team", "players": [{"id": 1, "team_id": 1, "name": "P", "number": "1", "extra": 1}]}
        )
