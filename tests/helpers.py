from hoopstats import games, rosters
from hoopstats.events import CandidateEvent


def linear_period_at(periods, t):
    for period in periods:
        if period["start_s"] <= t < period["end_s"]:
            return period["label"]
    return None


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
