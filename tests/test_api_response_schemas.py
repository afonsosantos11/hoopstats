import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, TypeAdapter, ValidationError

from hoopstats import tracks
from hoopstats.api import schemas
from hoopstats.api.app import create_app
from hoopstats.db import open_db
from hoopstats.events import CandidateEvent, replace_pending_auto_events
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
    return [item.model_dump() for item in TypeAdapter(list[model]).validate_python(response.json())]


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


NON_JSON_OPERATIONS = {
    ("get", "/api/games/{game_id}/video"),
    ("get", "/api/games/{game_id}/frame.jpg"),
    ("get", "/api/games/{game_id}/export.csv"),
    ("delete", "/api/games/{game_id}"),
    ("delete", "/api/presets/{preset_id}"),
    ("delete", "/api/teams/{team_id}"),
    ("delete", "/api/players/{player_id}"),
}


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
        idle_analysis = _validate(client.get(f"/api/games/{game_id}/analysis"), schemas.ProcessingOut, 200)
        assert idle_analysis["status"] == "idle"
        assert idle_analysis["kind"] is None and idle_analysis["stage"] is None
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
        replace_pending_auto_events(
            conn,
            game_id,
            [
                CandidateEvent(
                    type="shot",
                    start_s=30.0,
                    confidence=0.4,
                    detector="test",
                    detector_version="1",
                    payload={"made": False, "points": 2, "x": 2.0, "y": 3.0},
                    track_id=track["id"],
                )
            ],
            {"shot": 0.85},
            confirm=True,
        )
        conn.close()

        auto_events = _validate_list(client.get(f"/api/games/{game_id}/review"), schemas.EventOut)
        auto_event = next(item for item in auto_events if item["source"] == "auto")
        assert auto_event["confidence"] == 0.4
        assert auto_event["detector"] == "test" and auto_event["detector_version"] == "1"
        assert auto_event["track_id"] == track["id"]
        _validate_list(client.get(f"/api/games/{game_id}/events"), schemas.EventOut)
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

        delete_me = _validate(
            client.post(
                f"/api/games/{game_id}/events",
                json={"type": "foul", "start_s": 40.0, "player_id": ana["id"], "payload": {}},
            ),
            schemas.EventOut,
            201,
        )
        deleted = client.delete(f"/api/events/{delete_me['id']}")
        assert deleted.status_code == 204 and deleted.content == b""


def test_openapi_documents_response_schema_refs(client):
    spec = client.get("/openapi.json").json()
    component_names = set(spec["components"]["schemas"])
    all_ops = {
        (method, path)
        for path, operations in spec["paths"].items()
        for method in operations
        if method in {"get", "post", "put", "patch", "delete"}
    }
    assert NON_JSON_OPERATIONS <= all_ops
    json_ops = all_ops - NON_JSON_OPERATIONS
    assert json_ops
    for method, path in sorted(json_ops):
        responses = spec["paths"][path][method]["responses"]
        json_responses = [
            response["content"]["application/json"]
            for code, response in responses.items()
            if code.startswith("2") and "content" in response and "application/json" in response["content"]
        ]
        assert json_responses, (method, path)
        for content in json_responses:
            refs = _collect_refs(content["schema"])
            assert refs, (method, path, content)
            assert refs <= component_names, (method, path, refs)


def test_identity_track_schema_supports_court_and_suggestion_fields():
    base = {
        "id": 1,
        "game_id": 2,
        "kind": "player",
        "team_id": 3,
        "segments": [],
        "event_count": 2,
        "duration_s": 10.5,
    }
    defaults = schemas.IdentityTrackOut.model_validate(base).model_dump()
    assert defaults["on_court"] is None and defaults["on_court_ratio"] is None
    assert defaults["suggested_player_id"] is None
    assert defaults["suggested_number"] is None and defaults["suggested_confidence"] is None
    enriched = schemas.IdentityTrackOut.model_validate(
        {
            **base,
            "on_court": True,
            "on_court_ratio": 0.9,
            "suggested_player_id": 4,
            "suggested_number": "23",
            "suggested_confidence": 0.8,
        }
    ).model_dump()
    assert enriched["on_court"] is True and enriched["on_court_ratio"] == 0.9
    assert (enriched["suggested_player_id"], enriched["suggested_number"]) == (4, "23")
    assert enriched["suggested_confidence"] == 0.8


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
