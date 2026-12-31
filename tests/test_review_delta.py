import copy

import pytest

from hoopstats import events, tracks
from tests.helpers import make_candidate, setup_game

DELTA = {"X-HoopStats-Review-Delta": "1"}


def _apply_delta(base: dict, delta: dict) -> dict:
    out = copy.deepcopy(base)
    remove = set(delta["deleted"]) | {e["id"] for e in delta["events"]}
    kept = [e for e in out["events"] if e["id"] not in remove]
    changed = sorted(delta["events"], key=lambda e: (e["start_s"], e["id"]))
    merged = []
    i = j = 0
    while i < len(kept) and j < len(changed):
        a, b = kept[i], changed[j]
        if (a["start_s"], a["id"]) <= (b["start_s"], b["id"]):
            merged.append(a)
            i += 1
        else:
            merged.append(b)
            j += 1
    merged.extend(kept[i:])
    merged.extend(changed[j:])
    out["events"] = merged
    stats = out["stats"]
    sd = delta["stats"]
    stats["pending_count"] = sd["pending_count"]
    for side in ("home", "away"):
        for field, value in sd["teams"][side].items():
            stats["teams"][side][field] += value
    rows = {row["player_id"]: row for row in stats["players"]}
    for pd in sd["players"]:
        row = rows[pd["player_id"]]
        for field, value in pd.items():
            if field != "player_id":
                row[field] += value
    remove_shots = set(sd["shots"]["remove"])
    shots = [s for s in stats["shots"] if s.get("event_id") not in remove_shots] + sd["shots"]["add"]
    shots.sort(key=lambda s: (s["start_s"], s["event_id"]))
    stats["shots"] = shots
    return out


def _state(client, gid: int) -> dict:
    r = client.get(f"/api/games/{gid}/review-state")
    assert r.status_code == 200
    return r.json()


def _write_and_check(client, gid: int, method: str, path: str, **kwargs) -> tuple[dict, dict]:
    before = _state(client, gid)
    headers = dict(kwargs.pop("headers", {}), **DELTA)
    r = client.request(method, path, headers=headers, **kwargs)
    assert r.status_code in (200, 201), r.text
    delta = r.json()
    assert delta["delta"] == 1 and delta["game_id"] == gid
    applied = _apply_delta(before, delta)
    after = _state(client, gid)
    assert applied == after
    return r, delta


def _seeded(conn):
    g, p1, p2 = setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(
                track_id=track["id"],
                confidence=0.2,
                start_s=10,
                payload={"made": False, "points": 2, "x": 5.0, "y": 6.0},
            ),
            events.CandidateEvent(
                type="assist",
                start_s=11,
                confidence=0.95,
                detector="test",
                detector_version="1",
                payload={},
                track_id=track["id"],
                related_index=0,
            ),
            events.CandidateEvent(
                type="rebound",
                start_s=12,
                confidence=0.95,
                detector="test",
                detector_version="1",
                payload={},
                track_id=track["id"],
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8, "rebound": 0.8},
        confirm=True,
    )
    return g, p1, p2, track


def test_review_delta_decide_undo_linked_and_stats_parity(client, conn):
    g, p1, p2, track = _seeded(conn)
    gid = g["id"]
    q = client.get(f"/api/games/{gid}/review").json()
    shot = next(e for e in q if e["type"] == "shot")
    assist = next(e for e in q if e["type"] == "assist")
    rebound = next(e for e in q if e["type"] == "rebound")

    # Reject shot: linked pending calls are rejected too.
    _, delta = _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"status": "rejected"})
    statuses = {e["id"]: e["status"] for e in delta["events"]}
    assert statuses == {shot["id"]: "rejected", assist["id"]: "rejected", rebound["id"]: "rejected"}

    # Undo returns the shot and the rejected linked calls to pending.
    _, delta = _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"status": "pending"})
    assert all(e["status"] == "pending" for e in delta["events"])

    # Confirm shot: linked confident resolved calls confirm and stats include them.
    _, delta = _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"status": "confirmed"})
    assert {e["status"] for e in delta["events"]} == {"confirmed"}
    stats = _state(client, gid)["stats"]
    assert stats["teams"]["home"]["fga"] == 1
    assert stats["teams"]["home"]["ast"] == 1
    assert stats["teams"]["home"]["reb"] == 1
    assert stats["shots"] == [
        {
            "event_id": shot["id"],
            "player_id": p1["id"],
            "team_id": p1["team_id"],
            "made": False,
            "points": 2,
            "x": 5.0,
            "y": 6.0,
            "start_s": 10.0,
        }
    ]

    # Payload edit made=true adds points and keeps parity; then made=false rejects the linked assist.
    _write_and_check(
        client,
        gid,
        "PATCH",
        f"/api/events/{shot['id']}",
        json={"payload": {"made": True, "points": 3, "x": 5.0, "y": 6.0}},
    )
    _, delta = _write_and_check(
        client,
        gid,
        "PATCH",
        f"/api/events/{shot['id']}",
        json={"payload": {"made": False, "points": 3, "x": 5.0, "y": 6.0}},
    )
    assert {e["id"]: e["status"] for e in delta["events"]}[assist["id"]] == "rejected"

    # Changing made back to true reopens the rejected assist (reopened_at set by the reject).
    _, delta = _write_and_check(
        client,
        gid,
        "PATCH",
        f"/api/events/{shot['id']}",
        json={"payload": {"made": True, "points": 2, "x": 5.0, "y": 6.0}},
    )
    assert {e["id"]: e["status"] for e in delta["events"]}[assist["id"]] == "pending"

    # Player/team/time edits and linked child confirmation.
    _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"player_id": p2["id"]})
    _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"team_id": p2["team_id"]})
    _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"start_s": 15.5})
    _write_and_check(client, gid, "PATCH", f"/api/events/{assist['id']}", json={"status": "confirmed"})
    _write_and_check(client, gid, "PATCH", f"/api/events/{assist['id']}", json={"status": "rejected"})
    _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"status": "pending"})
    _write_and_check(client, gid, "PATCH", f"/api/events/{shot['id']}", json={"status": "confirmed"})


def test_review_delta_manual_add_delete_and_linked_shot_reject(client, conn):
    g, p1, p2, track = _seeded(conn)
    gid = g["id"]
    r, delta = _write_and_check(
        client,
        gid,
        "POST",
        f"/api/games/{gid}/events",
        json={
            "type": "shot",
            "start_s": 30,
            "player_id": p1["id"],
            "payload": {"made": True, "points": 3, "x": 7.0, "y": 8.0},
        },
    )
    manual = delta["event"]
    assert r.status_code == 201 and manual["source"] == "manual"
    assert manual["id"] in {e["id"] for e in delta["events"]}
    # Confirmed shot without coordinates exercises the no-shot-entry branch.
    _write_and_check(
        client,
        gid,
        "POST",
        f"/api/games/{gid}/events",
        json={"type": "shot", "start_s": 31, "player_id": p1["id"], "payload": {"made": True, "points": 2}},
    )

    # Connect an auto child to the manual shot; deleting the manual shot rejects it and removes the parent.
    with conn:
        conn.execute(
            "INSERT INTO events (game_id, type, status, source, player_id, team_id, start_s, payload_json, related_event_id) "
            "VALUES (?, 'assist', 'confirmed', 'auto', ?, ?, 31, '{}', ?)",
            (gid, p1["id"], p1["team_id"], manual["id"]),
        )
    child_id = conn.execute("SELECT id FROM events WHERE related_event_id = ?", (manual["id"],)).fetchone()["id"]
    _, delta = _write_and_check(client, gid, "DELETE", f"/api/events/{manual['id']}")
    assert delta["deleted"] == [manual["id"]]
    assert {e["id"]: e["status"] for e in delta["events"]}[child_id] == "rejected"
    assert all(e["id"] != manual["id"] for e in delta["events"])
    state = _state(client, gid)
    assert all(s["event_id"] != manual["id"] for s in state["stats"]["shots"])


def test_review_delta_batch_updates_partial_failures_in_one_transaction(client, conn):
    g, p1, p2, track = _seeded(conn)
    gid = g["id"]
    q = client.get(f"/api/games/{gid}/review").json()
    shot = next(e for e in q if e["type"] == "shot")
    assist = next(e for e in q if e["type"] == "assist")
    with conn:
        cur = conn.execute(
            "INSERT INTO events (game_id, type, status, source, confidence, start_s, payload_json) "
            "VALUES (?, 'rebound', 'pending', 'auto', 0.5, 40, '{}')",
            (gid,),
        )
        bad_id = cur.lastrowid
    before = _state(client, gid)
    r = client.patch(
        f"/api/games/{gid}/events/batch",
        headers=DELTA,
        json={
            "updates": [
                {"id": shot["id"], "changes": {"status": "confirmed"}},
                {"id": assist["id"], "changes": {"status": "confirmed"}},
                {"id": bad_id, "changes": {"status": "confirmed"}},
                {"id": 999999, "changes": {"status": "rejected"}},
            ]
        },
    )
    assert r.status_code == 200, r.text
    delta = r.json()
    assert delta["delta"] == 1 and delta["game_id"] == gid
    assert delta["updated_ids"] == [shot["id"], assist["id"]]
    failed = {item["id"]: item["detail"] for item in delta["failed"]}
    assert set(failed) == {bad_id, 999999}
    assert "assign a player or team" in failed[bad_id]
    applied = _apply_delta(before, delta)
    after = _state(client, gid)
    assert applied == after
    statuses = {e["id"]: e["status"] for e in after["events"]}
    assert statuses[shot["id"]] == statuses[assist["id"]] == "confirmed"
    assert statuses[bad_id] == "pending"
    assert after["stats"]["teams"]["home"]["fga"] == 1


def test_batch_update_dedupes_ids_and_limits_updates(client, conn):
    g, p1, p2, track = _seeded(conn)
    gid = g["id"]
    shot = next(e for e in client.get(f"/api/games/{gid}/review").json() if e["type"] == "shot")
    update = {"id": shot["id"], "changes": {"status": "confirmed"}}
    later = {"id": shot["id"], "changes": {"status": "rejected"}}
    r = client.patch(f"/api/games/{gid}/events/batch", headers=DELTA, json={"updates": [update, later]})
    assert r.status_code == 200, r.text
    delta = r.json()
    assert delta["updated_ids"] == [shot["id"]]
    shot_events = [e for e in delta["events"] if e["id"] == shot["id"]]
    assert len(shot_events) == 1 and shot_events[0]["status"] == "rejected"
    too_many = client.patch(f"/api/games/{gid}/events/batch", headers=DELTA, json={"updates": [update] * 1001})
    assert too_many.status_code == 422


def test_batch_update_rolls_back_on_unexpected_error(conn, monkeypatch):
    g, p1, p2 = setup_game(conn)
    first = events.create_manual_event(conn, g["id"], "shot", 10.0, {"made": True, "points": 2}, player_id=p1["id"])
    second = events.create_manual_event(conn, g["id"], "rebound", 12.0, {}, player_id=p1["id"])
    original = events.update_event
    calls = {"count": 0}

    def flaky(c, event_id, changes, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("unexpected failure")
        return original(c, event_id, changes, **kwargs)

    monkeypatch.setattr(events, "update_event", flaky)
    with pytest.raises(RuntimeError, match="unexpected failure"):
        events.update_events_batch(
            conn,
            g["id"],
            [
                {"id": first["id"], "changes": {"status": "rejected"}},
                {"id": second["id"], "changes": {"status": "rejected"}},
            ],
            thresholds={},
        )
    assert events.get_event(conn, first["id"])["status"] == "confirmed"
    assert events.get_event(conn, second["id"])["status"] == "confirmed"


def test_review_delta_bad_writes_do_not_return_delta(client, conn):
    g, p1, p2, track = _seeded(conn)
    gid = g["id"]
    shot = next(e for e in client.get(f"/api/games/{gid}/review").json() if e["type"] == "shot")
    bad = client.patch(f"/api/events/{shot['id']}", headers=DELTA, json={"team_id": p2["team_id"]})
    assert bad.status_code == 422
    auto = client.patch(f"/api/events/{shot['id']}", headers=DELTA, json={"status": "pending"})
    assert auto.status_code == 200
    assert client.delete(f"/api/events/{shot['id']}", headers=DELTA).status_code == 422
    assert client.patch("/api/events/999999", headers=DELTA, json={"status": "rejected"}).status_code == 404
    assert client.delete("/api/events/999999", headers=DELTA).status_code == 404


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_review_delta_requires_opt_in(client, conn, method):
    g, p1, p2, track = _seeded(conn)
    gid = g["id"]
    if method == "patch":
        shot = next(e for e in client.get(f"/api/games/{gid}/review").json() if e["type"] == "shot")
        r = client.patch(f"/api/events/{shot['id']}", json={"status": "rejected"})
        assert r.status_code == 200 and r.json()["status"] == "rejected" and "delta" not in r.json()
    else:
        manual = client.post(
            f"/api/games/{gid}/events",
            json={"type": "rebound", "start_s": 5, "player_id": p1["id"], "payload": {}},
        ).json()
        r = client.delete(f"/api/events/{manual['id']}")
        assert r.status_code == 204 and r.content == b""
        r2 = client.post(
            f"/api/games/{gid}/events",
            json={"type": "rebound", "start_s": 6, "player_id": p1["id"], "payload": {}},
        )
        assert r2.status_code == 201 and r2.json()["source"] == "manual" and "delta" not in r2.json()
