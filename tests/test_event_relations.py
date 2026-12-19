import pytest

from hoopstats import events, tracks
from hoopstats.errors import Invalid
from tests.helpers import make_candidate, setup_game


def _ready(conn):
    g, p1, p2 = setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    return g, p1, p2, track["id"]


def _shot(tid, **kw):
    defaults = dict(type="shot", start_s=10.0, payload={"made": True, "points": 2}, track_id=tid, confidence=0.9)
    return make_candidate(**{**defaults, **kw})


def _assist(tid, related_index):
    return events.CandidateEvent(
        type="assist",
        start_s=10.0,
        confidence=0.9,
        detector="d",
        detector_version="1",
        payload={},
        track_id=tid,
        related_index=related_index,
    )


def test_assist_links_to_confirmed_shot(conn):
    g, p1, p2, tid = _ready(conn)
    counts = events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid), _assist(tid, 0)], {"shot": 0.85, "assist": 0.8}
    )
    assert counts == {"confirmed": 2, "pending": 0}
    got = events.list_events(conn, g["id"])
    shot, assist = [e for e in got if e["type"] == "shot"][0], [e for e in got if e["type"] == "assist"][0]
    assert assist["related_event_id"] == shot["id"] and shot["related_event_id"] is None


def test_assist_stays_pending_when_shot_pending(conn):
    g, p1, p2, tid = _ready(conn)
    counts = events.replace_pending_auto_events(
        conn,
        g["id"],
        [_shot(tid, confidence=0.5), _assist(tid, 0)],
        {"shot": 0.85, "assist": 0.8},
    )
    assert counts == {"confirmed": 0, "pending": 2}
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    assert by_type["shot"]["status"] == "pending"
    assert by_type["assist"]["status"] == "pending"
    assert by_type["assist"]["related_event_id"] == by_type["shot"]["id"]


def test_relation_validation(conn):
    g, p1, p2, tid = _ready(conn)
    a = _assist(tid, 0)  # self-reference
    for bad in (
        [a],
        [_shot(tid), _assist(tid, 5)],
        [
            _shot(tid),
            events.CandidateEvent(
                type="assist",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={},
                track_id=tid,
                related_index=True,
            ),
        ],
        [_shot(tid), _assist(tid, -1)],
        [
            _shot(tid),
            _assist(tid, 0),
            events.CandidateEvent(
                type="shot",
                start_s=11,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=tid,
                related_index=0,
            ),
        ],
    ):
        with pytest.raises(Invalid):
            events.replace_pending_auto_events(conn, g["id"], bad, {"shot": 0.85, "assist": 0.8})
    # rollback kept existing confirmed rows and pending list unchanged
    assert events.list_events(conn, g["id"]) == []


def test_rollback_preserves_existing_pending(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(conn, g["id"], [_shot(tid, confidence=0.1, start_s=5)], {"shot": 0.85})
    pending_before = events.list_events(conn, g["id"], status="pending")
    with pytest.raises(Invalid):
        events.replace_pending_auto_events(conn, g["id"], [_assist(tid, 3)], {"shot": 0.85})
    assert [e["id"] for e in events.list_events(conn, g["id"], status="pending")] == [e["id"] for e in pending_before]


def test_relational_candidate_requires_target_shot(conn):
    g, p1, p2, tid = _ready(conn)
    shot = _shot(tid)
    rebound = events.CandidateEvent(
        type="rebound",
        start_s=12,
        confidence=0.3,
        detector="d",
        detector_version="1",
        payload={},
        track_id=tid,
        related_index=0,
    )
    assist = _assist(tid, 1)  # points at the rebound, not a shot
    with pytest.raises(Invalid):
        events.replace_pending_auto_events(conn, g["id"], [shot, rebound, assist], {"shot": 0.85})
