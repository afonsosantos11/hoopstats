from hoopstats import games, rosters
from hoopstats.events import CandidateEvent

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]


def setup_game(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p1 = rosters.add_player(conn, h["id"], "Ana", "23")
    p2 = rosters.add_player(conn, a["id"], "Bea", "11")
    return g, p1, p2


def make_candidate(*, confidence=0.9, start_s=10.0, type="shot", payload=None, track_id=None, team_id=None):
    return CandidateEvent(
        type=type,
        start_s=start_s,
        confidence=confidence,
        detector="test",
        detector_version="1",
        payload={"made": True, "points": 2} if payload is None else payload,
        track_id=track_id,
        team_id=team_id,
    )
