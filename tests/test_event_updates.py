import pytest

from hoopstats import events, stats, tracks
from hoopstats.errors import Invalid, NotFound
from tests.helpers import make_candidate
from tests.helpers import setup_game as _setup


def test_confirm_requires_player_or_team(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.2, start_s=10)], {"shot": 0.85}
    )
    e = events.list_events(conn, g["id"])[0]
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"status": "confirmed"})
    assert events.update_event(conn, e["id"], {"status": "rejected"})["status"] == "rejected"
    u = events.update_event(conn, e["id"], {"status": "confirmed", "player_id": p2["id"]})
    assert (u["status"], u["player_id"], u["team_id"]) == ("confirmed", p2["id"], p2["team_id"])
    undone = events.update_event(conn, e["id"], {"status": "pending"})
    assert undone["status"] == "pending" and undone["decided_at"] is None
    assert [x["id"] for x in events.review_queue(conn, g["id"])] == [e["id"]]
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"status": "bogus"})
    with pytest.raises(NotFound):
        events.update_event(conn, 999, {"status": "rejected"})


def test_undo_confirmed_auto_event_restores_stats_and_queue(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [make_candidate(track_id=track["id"], confidence=0.2, start_s=10, payload={"made": True, "points": 3})],
        {"shot": 0.85},
    )
    e = events.review_queue(conn, g["id"])[0]
    confirmed = events.update_event(conn, e["id"], {"status": "confirmed"})
    assert confirmed["decided_at"] is not None
    assert stats.game_stats(conn, g["id"])["teams"]["home"]["pts"] == 3
    undone = events.update_event(conn, e["id"], {"status": "pending"})
    assert undone["status"] == "pending" and undone["decided_at"] is None
    assert stats.game_stats(conn, g["id"])["teams"]["home"]["pts"] == 0
    assert [x["id"] for x in events.review_queue(conn, g["id"])] == [e["id"]]
    manual = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.update_event(conn, manual["id"], {"status": "pending"})


def test_player_override_vs_segment(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    seg = track["segments"][0]["id"]
    tracks.assign_segment_player(conn, seg, p1["id"])
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.2, start_s=10)], {"shot": 0.85}
    )
    e = events.list_events(conn, g["id"])[0]
    u = events.update_event(conn, e["id"], {"player_id": p2["id"], "status": "confirmed"})
    assert (u["player_id"], u["team_id"]) == (p2["id"], p2["team_id"])
    left, right = tracks.split_segment(conn, seg, 300)
    tracks.assign_segment_player(conn, right["id"], p2["id"])
    assert events.get_event(conn, e["id"])["player_id"] == p2["id"]
    u2 = events.update_event(conn, e["id"], {"player_id": None})
    assert (u2["player_id"], u2["team_id"]) == (p1["id"], p1["team_id"])


def test_split_and_reassign_moves_events_by_segment(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    seg = track["segments"][0]["id"]
    tracks.assign_segment_player(conn, seg, p1["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=track["id"], confidence=0.2, start_s=10),
            make_candidate(track_id=track["id"], confidence=0.2, start_s=300),
        ],
        {"shot": 0.85},
    )
    for e in events.review_queue(conn, g["id"]):
        events.update_event(conn, e["id"], {"status": "confirmed"})
    left, right = tracks.split_segment(conn, seg, 300)
    tracks.assign_segment_player(conn, right["id"], p2["id"])
    got = {e["start_s"]: (e["player_id"], e["team_id"]) for e in events.list_events(conn, g["id"], type="shot")}
    assert got == {10.0: (p1["id"], p1["team_id"]), 300.0: (p2["id"], p2["team_id"])}


def test_edits_and_validation(conn):
    g, p1, p2 = _setup(conn)
    e = events.create_manual_event(conn, g["id"], "shot", 10, {"made": False, "points": 2}, player_id=p1["id"])
    u = events.update_event(conn, e["id"], {"payload": {"made": True, "points": 2}, "start_s": 12.5})
    assert (u["payload"]["made"], u["start_s"], u["status"]) == (True, 12.5, "confirmed")
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"start_s": 20, "end_s": 20})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"payload": {"made": True, "points": 5}})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"payload": {"made": True, "points": 2, "x": float("nan")}})
    assert events.get_event(conn, e["id"])["payload"]["points"] == 2
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"player_id": 999})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"team_id": p2["team_id"]})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"bogus": 1})
    r = events.update_event(conn, e["id"], {"player_id": None})
    assert (r["player_id"], r["team_id"]) == (None, p1["team_id"])
    ev = events.create_manual_event(conn, g["id"], "rebound", 5, {}, team_id=p1["team_id"])
    assert events.update_event(conn, ev["id"], {"status": "rejected"})["status"] == "rejected"


def test_review_queue_order(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    tid = track["id"]
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(type="assist", payload={}, track_id=tid, confidence=0.1, start_s=5),
            make_candidate(payload={"made": False, "points": 2}, track_id=tid, confidence=0.1, start_s=50),
            make_candidate(payload={"made": True, "points": 3}, track_id=tid, confidence=0.1, start_s=60),
            make_candidate(type="free_throw", payload={"made": True}, track_id=tid, confidence=0.1, start_s=70),
            make_candidate(payload={"made": True, "points": 2}, track_id=tid, confidence=0.1, start_s=80),
            make_candidate(type="rebound", payload={}, track_id=tid, confidence=0.1, start_s=40),
        ],
        {"shot": 0.85},
    )
    q = events.review_queue(conn, g["id"])
    assert [(e["type"], e["start_s"]) for e in q] == [
        ("shot", 60.0),
        ("shot", 50.0),
        ("shot", 80.0),
        ("free_throw", 70.0),
        ("assist", 5.0),
        ("rebound", 40.0),
    ]


def test_confirmed_event_cannot_clear_both_attributions(conn):
    g, p1, p2 = _setup(conn)
    e = events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"player_id": None, "team_id": None})
    row = events.get_event(conn, e["id"])
    assert (row["player_id"], row["team_id"], row["status"]) == (p1["id"], p1["team_id"], "confirmed")
    team_only = events.update_event(conn, e["id"], {"player_id": None})
    assert (team_only["player_id"], team_only["team_id"]) == (None, p1["team_id"])

    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.2, start_s=10)], {"shot": 0.85}
    )
    pending = events.list_events(conn, g["id"], status="pending")[0]
    same = events.update_event(conn, pending["id"], {"player_id": None, "team_id": None})
    assert (same["status"], same["player_id"], same["team_id"]) == ("pending", None, None)
    rejected = events.update_event(conn, pending["id"], {"status": "rejected", "player_id": None, "team_id": None})
    assert rejected["status"] == "rejected" and rejected["player_id"] is None and rejected["team_id"] is None


def test_undo_shot_reopens_linked_auto_calls(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    tid = track["id"]
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=tid, confidence=0.95, start_s=10, payload={"made": True, "points": 3}),
            events.CandidateEvent(
                type="assist",
                start_s=11,
                confidence=0.95,
                detector="test",
                detector_version="1",
                payload={},
                track_id=tid,
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8},
    )
    shot = [e for e in events.list_events(conn, g["id"]) if e["type"] == "shot"][0]
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    assert shot["status"] == assist["status"] == "confirmed"
    events.update_event(conn, shot["id"], {"status": "pending"})
    got = {e["id"]: e for e in events.list_events(conn, g["id"])}
    assert got[shot["id"]]["status"] == "pending" and got[shot["id"]]["reopened_at"] is not None
    assert got[assist["id"]]["status"] == "pending" and got[assist["id"]]["reopened_at"] is not None
    assert {e["id"] for e in events.review_queue(conn, g["id"])} == {shot["id"], assist["id"]}
    assert stats.game_stats(conn, g["id"])["teams"]["home"]["pts"] == 0
    assert stats.game_stats(conn, g["id"])["teams"]["home"]["ast"] == 0
    again = events.update_event(conn, shot["id"], {"status": "confirmed"})
    assert again["reopened_at"] is None
    assert events.update_event(conn, assist["id"], {"status": "confirmed"})["reopened_at"] is None


def test_reopened_pending_call_survives_replacement_and_redetect(conn):
    from hoopstats.pipeline.runner import exclude_decided

    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    tid = track["id"]
    th = {"shot": 0.85}
    events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=tid, confidence=0.5, start_s=10)], th)
    e = events.review_queue(conn, g["id"])[0]
    events.update_event(conn, e["id"], {"status": "confirmed"})
    events.update_event(conn, e["id"], {"status": "pending"})
    candidates = exclude_decided(
        conn,
        g["id"],
        [
            make_candidate(track_id=tid, confidence=0.7, start_s=10, payload={"made": True, "points": 3}),
            make_candidate(track_id=tid, confidence=0.4, start_s=40),
        ],
    )
    assert [c.start_s for c in candidates] == [40.0]
    events.replace_pending_auto_events(conn, g["id"], candidates, th)
    got = events.list_events(conn, g["id"])
    kept = [x for x in got if x["start_s"] == 10.0]
    assert len(kept) == 1
    assert (kept[0]["id"], kept[0]["status"], kept[0]["payload"]["points"]) == (e["id"], "pending", 2)
    assert kept[0]["payload"]["made"] is True
    assert any(x["start_s"] == 40.0 for x in got)


def test_delete_manual_event_only(conn):
    g, p1, p2 = _setup(conn)
    m = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p1["id"])
    events.delete_manual_event(conn, m["id"])
    with pytest.raises(NotFound):
        events.delete_manual_event(conn, m["id"])
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.1, start_s=10)], {"shot": 0.85}
    )
    auto = events.review_queue(conn, g["id"])[0]
    with pytest.raises(Invalid):
        events.delete_manual_event(conn, auto["id"])


def test_resending_current_status_does_not_touch_reopened_at(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=track["id"], confidence=0.9, start_s=10),
            events.CandidateEvent(
                type="assist",
                start_s=10,
                confidence=0.5,
                detector="test",
                detector_version="1",
                payload={},
                track_id=track["id"],
                team_id=p1["team_id"],
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8},
    )
    shot, assist = events.list_events(conn, g["id"])
    assert shot["status"] == "confirmed" and assist["status"] == "pending"
    same = events.update_event(conn, shot["id"], {"status": "confirmed"})
    assert same["status"] == "confirmed" and same["reopened_at"] is None
    reopened = events.update_event(conn, shot["id"], {"status": "pending"})
    assert reopened["reopened_at"] is not None
    with conn:
        conn.execute("UPDATE events SET reopened_at = '2000-01-01 00:00:00' WHERE id = ?", (shot["id"],))
    again = events.update_event(conn, shot["id"], {"status": "pending"})
    assert again["reopened_at"] == "2000-01-01 00:00:00"
    assert events.get_event(conn, assist["id"])["status"] == "pending"
