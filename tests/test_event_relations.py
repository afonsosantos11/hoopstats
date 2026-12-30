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
        conn, g["id"], [_shot(tid), _assist(tid, 0)], {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    assert counts == {"confirmed": 2, "pending": 0}
    got = events.list_events(conn, g["id"])
    shot, assist = [e for e in got if e["type"] == "shot"][0], [e for e in got if e["type"] == "assist"][0]
    assert assist["related_event_id"] == shot["id"] and shot["related_event_id"] is None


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
            events.replace_pending_auto_events(conn, g["id"], bad, {"shot": 0.85, "assist": 0.8}, confirm=True)
    # rollback kept existing confirmed rows and pending list unchanged
    assert events.list_events(conn, g["id"]) == []


def test_rollback_preserves_existing_pending(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid, confidence=0.1, start_s=5)], {"shot": 0.85}, confirm=True
    )
    pending_before = events.list_events(conn, g["id"], status="pending")
    with pytest.raises(Invalid):
        events.replace_pending_auto_events(conn, g["id"], [_assist(tid, 3)], {"shot": 0.85}, confirm=True)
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
        events.replace_pending_auto_events(conn, g["id"], [shot, rebound, assist], {"shot": 0.85}, confirm=True)


def _assist_related(tid, related_event_id, **kw):
    return events.CandidateEvent(
        type="assist",
        start_s=kw.pop("start_s", 10.0),
        confidence=kw.pop("confidence", 0.9),
        detector="d",
        detector_version="1",
        payload={},
        track_id=tid,
        related_event_id=related_event_id,
        **kw,
    )


def _rebound_related(tid, related_event_id, **kw):
    return events.CandidateEvent(
        type="rebound",
        start_s=kw.pop("start_s", 11.0),
        confidence=kw.pop("confidence", 0.9),
        detector="d",
        detector_version="1",
        payload={},
        track_id=tid,
        related_event_id=related_event_id,
        **kw,
    )


def test_related_event_id_links_to_confirmed_shot_and_stays_pending_if_target_not_confirmed(conn):
    g, p1, p2, tid = _ready(conn)
    confirmed = events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"])
    counts = events.replace_pending_auto_events(
        conn, g["id"], [_assist_related(tid, confirmed["id"])], {"assist": 0.8}, confirm=True
    )
    assert counts == {"confirmed": 1, "pending": 0}
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    assert assist["status"] == "confirmed" and assist["related_event_id"] == confirmed["id"]

    rejected = events.create_manual_event(conn, g["id"], "shot", 20, {"made": True, "points": 2}, player_id=p1["id"])
    events.update_event(conn, rejected["id"], {"status": "rejected"})
    counts = events.replace_pending_auto_events(
        conn, g["id"], [_assist_related(tid, rejected["id"], start_s=20.0)], {"assist": 0.8}, confirm=True
    )
    assert counts == {"confirmed": 0, "pending": 1}
    pending = [e for e in events.list_events(conn, g["id"], status="pending") if e["type"] == "assist"][0]
    assert pending["status"] == "pending" and pending["related_event_id"] == rejected["id"]


def test_related_event_id_validation(conn):
    g, p1, p2, tid = _ready(conn)
    shot = events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"])
    rebound = events.create_manual_event(conn, g["id"], "rebound", 11, {}, player_id=p1["id"])
    free_throw = events.create_manual_event(conn, g["id"], "free_throw", 12, {"made": False}, player_id=p1["id"])
    from hoopstats import games, rosters

    other_h = rosters.create_team(conn, "Other H")
    other_a = rosters.create_team(conn, "Other A")
    other_p1 = rosters.add_player(conn, other_h["id"], "Cy", "9")
    other = games.create_game(conn, "Other Game", other_h["id"], other_a["id"])
    other_shot = events.create_manual_event(
        conn, other["id"], "shot", 10, {"made": True, "points": 2}, player_id=other_p1["id"]
    )
    # Existing pending target (auto shot below threshold).
    pending_shot = _shot(tid, confidence=0.1)
    events.replace_pending_auto_events(conn, g["id"], [pending_shot], {"shot": 0.85}, confirm=True)
    pending_id = events.list_events(conn, g["id"], status="pending")[0]["id"]

    bad_candidates = [
        [_assist_related(tid, other_shot["id"])],  # target in another game
        [_assist_related(tid, 99999)],  # missing target
        [_assist_related(tid, rebound["id"])],  # target is not a shot
        [_assist_related(tid, free_throw["id"])],  # assists cannot link to a free throw
        [_rebound_related(tid, rebound["id"])],  # rebound parent must be a shot or free throw
        [_rebound_related(tid, pending_id)],  # rebound target is still pending
        [_assist_related(tid, pending_id)],  # target is still pending
        [_assist_related(tid, True)],  # bool is not an id
        [
            _shot(tid),
            events.CandidateEvent(
                type="assist",
                start_s=10.0,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={},
                track_id=tid,
                related_index=0,
                related_event_id=shot["id"],
            ),
        ],
    ]
    for bad in bad_candidates:
        with pytest.raises(Invalid):
            events.replace_pending_auto_events(conn, g["id"], bad, {"shot": 0.85, "assist": 0.8}, confirm=True)
    assert [e["id"] for e in events.list_events(conn, g["id"], status="pending")] == [pending_id]


def test_redetect_keeps_pending_assist_linked_to_confirmed_shot(conn):
    from hoopstats.pipeline import runner

    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(conn, g["id"], [_shot(tid, confidence=0.9)], {"shot": 0.85}, confirm=True)
    confirmed = events.list_events(conn, g["id"], type="shot")[0]
    assert confirmed["status"] == "confirmed"

    def candidates():
        return [
            _shot(tid, confidence=0.9),
            _assist(
                tid,
                0,
            ),
        ]

    # Use a low-confidence assist so it remains pending while linked to the confirmed shot.
    first = candidates()
    first[1] = events.CandidateEvent(
        type="assist",
        start_s=10.0,
        confidence=0.1,
        detector="d",
        detector_version="1",
        payload={},
        track_id=tid,
        related_index=0,
    )
    kept = runner.exclude_decided(conn, g["id"], first)
    assert [(c.type, c.related_index, c.related_event_id) for c in kept] == [("assist", None, confirmed["id"])]
    counts = events.replace_pending_auto_events(conn, g["id"], kept, {"assist": 0.8}, confirm=True)
    assert counts == {"confirmed": 0, "pending": 1}
    assist = events.list_events(conn, g["id"], type="assist")[0]
    assert assist["status"] == "pending" and assist["related_event_id"] == confirmed["id"]

    # A second redetect cycle preserves the link and does not duplicate the pending assist.
    second = [
        _shot(tid, confidence=0.9),
        events.CandidateEvent(
            type="assist",
            start_s=10.0,
            confidence=0.1,
            detector="d",
            detector_version="1",
            payload={},
            track_id=tid,
            related_index=0,
        ),
    ]
    kept2 = runner.exclude_decided(conn, g["id"], second)
    events.replace_pending_auto_events(conn, g["id"], kept2, {"assist": 0.8}, confirm=True)
    assists = events.list_events(conn, g["id"], type="assist")
    assert len(assists) == 1
    assert assists[0]["status"] == "pending" and assists[0]["related_event_id"] == confirmed["id"]


def test_replace_pending_repairs_confirmed_relation_to_regenerated_shot(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid, confidence=0.1), _assist(tid, 0)], {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    pending_assist = events.list_events(conn, g["id"], type="assist")[0]
    with conn:
        conn.execute(
            "UPDATE events SET status = 'confirmed', decided_at = datetime('now') WHERE id = ?",
            (pending_assist["id"],),
        )
    confirmed_assist = events.get_event(conn, pending_assist["id"])
    old_shot = events.list_events(conn, g["id"], type="shot")[0]
    assert confirmed_assist["related_event_id"] == old_shot["id"]

    events.replace_pending_auto_events(conn, g["id"], [_shot(tid, confidence=0.1)], {"shot": 0.85}, confirm=True)
    new_shot = events.list_events(conn, g["id"], type="shot")[0]
    assert new_shot["id"] != old_shot["id"]
    repaired = events.get_event(conn, confirmed_assist["id"])
    assert repaired["related_event_id"] == new_shot["id"]

    # When no regenerated row matches, the decided event keeps a null link.
    events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid, confidence=0.1, start_s=50.0)], {"shot": 0.85}, confirm=True
    )
    assert events.get_event(conn, confirmed_assist["id"])["related_event_id"] is None


def _linked_call(tid, type_, related_index, confidence=0.9):
    return events.CandidateEvent(
        type=type_,
        start_s=10.0,
        confidence=confidence,
        detector="d",
        detector_version="1",
        payload={},
        track_id=tid,
        related_index=related_index,
    )


def test_confirming_shot_promotes_linked_auto_calls_over_threshold(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            _shot(tid, confidence=0.5),
            _linked_call(tid, "assist", 0),
            _linked_call(tid, "rebound", 0, confidence=0.5),
        ],
        {"shot": 0.85, "assist": 0.8, "rebound": 0.8},
        confirm=True,
    )
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    assert all(e["status"] == "pending" for e in by_type.values())
    events.update_event(conn, by_type["shot"]["id"], {"status": "confirmed"})
    assert events.get_event(conn, by_type["assist"]["id"])["status"] == "confirmed"
    assert events.get_event(conn, by_type["rebound"]["id"])["status"] == "pending"
    # A custom threshold is honored.
    events.update_event(conn, by_type["shot"]["id"], {"status": "pending"})
    events.update_event(conn, by_type["shot"]["id"], {"status": "confirmed"}, thresholds={"shot": 0.85, "assist": 0.95})
    assert events.get_event(conn, by_type["assist"]["id"])["status"] == "pending"


def test_rejecting_shot_rejects_linked_auto_calls(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid), _linked_call(tid, "assist", 0)], {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    assert by_type["shot"]["status"] == by_type["assist"]["status"] == "confirmed"
    events.update_event(conn, by_type["shot"]["id"], {"status": "rejected"})
    assert events.get_event(conn, by_type["assist"]["id"])["status"] == "rejected"
    events.update_event(conn, by_type["shot"]["id"], {"status": "pending"})
    assert events.get_event(conn, by_type["assist"]["id"])["status"] == "pending"


def test_editing_shot_to_missed_rejects_linked_auto_assist(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid), _assist(tid, 0)], {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    shot = [e for e in events.list_events(conn, g["id"]) if e["type"] == "shot"][0]
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    assert shot["status"] == assist["status"] == "confirmed"
    events.update_event(conn, shot["id"], {"payload": {"made": False, "points": 2}})
    assert events.get_event(conn, assist["id"])["status"] == "rejected"


def _free_throw(tid, **kw):
    defaults = dict(type="free_throw", start_s=10.0, payload={"made": False}, track_id=tid, confidence=0.9)
    return make_candidate(**{**defaults, **kw})


def test_rebound_links_to_missed_free_throw(conn):
    g, p1, p2, tid = _ready(conn)
    counts = events.replace_pending_auto_events(
        conn,
        g["id"],
        [_free_throw(tid), _linked_call(tid, "rebound", 0)],
        {"free_throw": 0.85, "rebound": 0.8},
        confirm=True,
    )
    assert counts == {"confirmed": 2, "pending": 0}
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    assert by_type["rebound"]["related_event_id"] == by_type["free_throw"]["id"]


def test_related_event_id_links_rebound_to_missed_free_throw(conn):
    g, p1, p2, tid = _ready(conn)
    free_throw = events.create_manual_event(conn, g["id"], "free_throw", 10, {"made": False}, player_id=p1["id"])
    counts = events.replace_pending_auto_events(
        conn, g["id"], [_rebound_related(tid, free_throw["id"])], {"rebound": 0.8}, confirm=True
    )
    assert counts == {"confirmed": 1, "pending": 0}
    rebound = [e for e in events.list_events(conn, g["id"]) if e["type"] == "rebound"][0]
    assert rebound["related_event_id"] == free_throw["id"]

    events.delete_manual_event(conn, free_throw["id"])
    assert events.get_event(conn, rebound["id"])["status"] == "rejected"


def test_editing_free_throw_to_made_rejects_linked_auto_rebound(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [_free_throw(tid), _linked_call(tid, "rebound", 0)],
        {"free_throw": 0.85, "rebound": 0.8},
        confirm=True,
    )
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    assert by_type["free_throw"]["status"] == by_type["rebound"]["status"] == "confirmed"
    events.update_event(conn, by_type["free_throw"]["id"], {"payload": {"made": True}})
    assert events.get_event(conn, by_type["rebound"]["id"])["status"] == "rejected"
    events.update_event(conn, by_type["free_throw"]["id"], {"payload": {"made": False}})
    assert events.get_event(conn, by_type["rebound"]["id"])["status"] == "pending"


def test_reopening_confirmed_parent_does_not_resurrect_rejected_child(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [_shot(tid), _linked_call(tid, "assist", 0)], {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    events.update_event(conn, by_type["assist"]["id"], {"status": "rejected"})
    events.update_event(conn, by_type["shot"]["id"], {"status": "pending"})
    assert events.get_event(conn, by_type["assist"]["id"])["status"] == "rejected"
    events.update_event(conn, by_type["shot"]["id"], {"status": "confirmed"})
    assert events.get_event(conn, by_type["assist"]["id"])["status"] == "rejected"


def test_reopening_free_throw_reopens_pending_linked_rebound_for_redetect(conn):
    from hoopstats.pipeline import runner

    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [_free_throw(tid), _linked_call(tid, "rebound", 0, confidence=0.5)],
        {"free_throw": 0.85, "rebound": 0.8},
        confirm=True,
    )
    free_throw = [e for e in events.list_events(conn, g["id"]) if e["type"] == "free_throw"][0]
    rebound = [e for e in events.list_events(conn, g["id"]) if e["type"] == "rebound"][0]
    assert free_throw["status"] == "confirmed" and rebound["status"] == "pending"
    events.update_event(conn, free_throw["id"], {"status": "pending"})
    reopened = events.get_event(conn, rebound["id"])
    assert reopened["status"] == "pending" and reopened["reopened_at"] is not None
    kept = runner.exclude_decided(
        conn,
        g["id"],
        [_free_throw(tid), _linked_call(tid, "rebound", 0)],
    )
    assert kept == []


def test_confirming_and_rejecting_free_throw_cascades_linked_rebound(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [_free_throw(tid, confidence=0.5), _linked_call(tid, "rebound", 0)],
        {"free_throw": 0.85, "rebound": 0.8},
        confirm=True,
    )
    free_throw = [e for e in events.list_events(conn, g["id"]) if e["type"] == "free_throw"][0]
    rebound = [e for e in events.list_events(conn, g["id"]) if e["type"] == "rebound"][0]
    assert free_throw["status"] == rebound["status"] == "pending"
    events.update_event(conn, free_throw["id"], {"status": "confirmed"})
    assert events.get_event(conn, rebound["id"])["status"] == "confirmed"
    events.update_event(conn, free_throw["id"], {"status": "rejected"})
    assert events.get_event(conn, rebound["id"])["status"] == "rejected"
    events.update_event(conn, free_throw["id"], {"status": "pending"})
    assert events.get_event(conn, rebound["id"])["status"] == "pending"
