import json
import random
import sqlite3
import time
from dataclasses import replace

import pytest

from hoopstats import events, games, rosters, tracks
from hoopstats.events import CandidateEvent
from hoopstats.pipeline import runner
from tests.helpers import setup_game


def _reference_exclude_decided(conn, game_id, candidates):
    rows = conn.execute(
        "SELECT id, type, track_id, start_s FROM events "
        "WHERE game_id = ? AND source = 'auto' "
        "AND (status IN ('confirmed', 'rejected') OR (status = 'pending' AND reopened_at IS NOT NULL))",
        (game_id,),
    ).fetchall()
    decided = [(row["id"], row["type"], row["track_id"], row["start_s"]) for row in rows]
    dropped = {}
    for i, candidate in enumerate(candidates):
        matches = [
            (abs(candidate.start_s - start_s), event_id)
            for event_id, event_type, track_id, start_s in decided
            if candidate.type == event_type
            and (track_id is None or candidate.track_id == track_id)
            and abs(candidate.start_s - start_s) <= 0.5
        ]
        if matches:
            dropped[i] = min(matches)[1]
    kept_indices = [i for i in range(len(candidates)) if i not in dropped]
    kept_remap = {old_index: new_index for new_index, old_index in enumerate(kept_indices)}
    kept = []
    for i in kept_indices:
        candidate = candidates[i]
        if candidate.related_index is not None:
            idx = candidate.related_index
            if idx in dropped:
                candidate = replace(candidate, related_index=None, related_event_id=dropped[idx])
            elif idx in kept_remap:
                candidate = replace(candidate, related_index=kept_remap[idx])
            else:
                continue
        kept.append(candidate)
    return kept


def _reference_replace_pending_auto_events(conn, game_id, candidates, thresholds, confirm=True):
    game = events.get_game(conn, game_id)
    game_teams = events.game_team_ids(game)
    validated = []
    for candidate in candidates:
        payload = events.validate_payload(candidate.type, candidate.payload)
        events._check_span(candidate.start_s, candidate.end_s)
        confidence = events._check_number(candidate.confidence, "confidence")
        if not 0 <= confidence <= 1:
            raise events.Invalid("confidence must be between 0 and 1")
        if candidate.related_index is not None and candidate.related_event_id is not None:
            raise events.Invalid("related_index and related_event_id are mutually exclusive")
        if candidate.track_id is not None:
            track = conn.execute("SELECT * FROM tracks WHERE id = ?", (candidate.track_id,)).fetchone()
            if track is None or track["game_id"] != game_id:
                raise events.Invalid(f"track {candidate.track_id} does not belong to game {game_id}")
            if track["team_id"] is not None and track["team_id"] not in game_teams:
                raise events.Invalid(f"track {candidate.track_id} belongs to a team outside game {game_id}")
        if candidate.team_id is not None and candidate.team_id not in game_teams:
            raise events.Invalid(f"team {candidate.team_id} does not belong to game {game_id}")
        validated.append((candidate, payload))

    for position, (candidate, _) in enumerate(validated):
        idx = candidate.related_index
        if idx is not None:
            if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(validated) or idx == position:
                raise events.Invalid("invalid related_index")
            if candidate.type not in ("assist", "rebound"):
                raise events.Invalid("only assist and rebound candidates can reference another event")
            parent_types = ("shot",) if candidate.type == "assist" else ("shot", "free_throw")
            if validated[idx][0].type not in parent_types:
                raise events.Invalid("assist/rebound candidates must reference a valid parent event")
        related_id = candidate.related_event_id
        if related_id is not None:
            if isinstance(related_id, bool) or not isinstance(related_id, int):
                raise events.Invalid("invalid related_event_id")
            if candidate.type not in ("assist", "rebound"):
                raise events.Invalid("only assist and rebound candidates can reference another event")
            target = conn.execute("SELECT game_id, type, status FROM events WHERE id = ?", (related_id,)).fetchone()
            if target is None or target["game_id"] != game_id:
                raise events.Invalid(f"event {related_id} does not belong to game {game_id}")
            parent_types = ("shot",) if candidate.type == "assist" else ("shot", "free_throw")
            if target["type"] not in parent_types:
                raise events.Invalid("assist/rebound candidates must reference a valid parent event")
            if target["status"] not in ("confirmed", "rejected"):
                raise events.Invalid(f"event {related_id} is not decided")

    counts = {"confirmed": 0, "pending": 0}
    with conn:
        pending_rows = conn.execute(
            """
            SELECT id, type, track_id, start_s FROM events
            WHERE game_id = ? AND source = 'auto' AND status = 'pending' AND reopened_at IS NULL
            """,
            (game_id,),
        ).fetchall()
        pending_by_id = {row["id"]: row for row in pending_rows}
        links_to_repair = []
        if pending_by_id:
            decided_rows = conn.execute(
                """
                SELECT id, type, track_id, start_s, related_event_id FROM events
                WHERE game_id = ? AND status IN ('confirmed', 'rejected') AND related_event_id IS NOT NULL
                """,
                (game_id,),
            ).fetchall()
            for row in decided_rows:
                old = pending_by_id.get(row["related_event_id"])
                if old is not None:
                    links_to_repair.append((row["id"], old["type"], old["track_id"], old["start_s"]))

        conn.execute(
            "DELETE FROM events WHERE game_id = ? AND source = 'auto' AND status = 'pending' AND reopened_at IS NULL",
            (game_id,),
        )
        ids = []
        inserted = []
        for candidate, payload in validated:
            cur = conn.execute(
                """
                INSERT INTO events
                    (game_id, type, status, source, confidence, detector, detector_version,
                     track_id, player_id, team_id, start_s, end_s, payload_json, related_event_id)
                VALUES (?, ?, 'pending', 'auto', ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    game_id,
                    candidate.type,
                    candidate.confidence,
                    candidate.detector,
                    candidate.detector_version,
                    candidate.track_id,
                    candidate.team_id,
                    candidate.start_s,
                    candidate.end_s,
                    json.dumps(payload),
                    candidate.related_event_id,
                ),
            )
            assert cur.lastrowid is not None
            new_id = cur.lastrowid
            ids.append(new_id)
            inserted.append((new_id, candidate.type, candidate.track_id, candidate.start_s))
        for position, (candidate, _) in enumerate(validated):
            if candidate.related_index is not None:
                conn.execute(
                    "UPDATE events SET related_event_id = ? WHERE id = ?",
                    (ids[candidate.related_index], ids[position]),
                )

        for decided_id, old_type, old_track_id, old_start_s in links_to_repair:
            matches = [
                (abs(start_s - old_start_s), new_id)
                for new_id, type_, track_id, start_s in inserted
                if type_ == old_type and track_id == old_track_id and abs(start_s - old_start_s) <= 0.5
            ]
            new_related = min(matches)[1] if matches else None
            conn.execute(
                "UPDATE events SET related_event_id = ? WHERE id = ?",
                (new_related, decided_id),
            )

        final_statuses = {}
        context = events._event_context(conn, game_id)
        for relational in (False, True):
            for position, (candidate, _) in enumerate(validated):
                has_relation = candidate.related_index is not None or candidate.related_event_id is not None
                if has_relation != relational:
                    continue
                row = conn.execute("SELECT * FROM events WHERE id = ?", (ids[position],)).fetchone()
                effective = events.effective_event(conn, row, context)
                threshold = thresholds.get(candidate.type, events.DEFAULT_THRESHOLD)
                resolvable = effective["player_id"] is not None or effective["team_id"] is not None
                confirmed = candidate.confidence >= threshold and resolvable
                if relational:
                    if candidate.related_index is not None:
                        target_confirmed = final_statuses[candidate.related_index] == "confirmed"
                    else:
                        target = conn.execute(
                            "SELECT status FROM events WHERE id = ?", (candidate.related_event_id,)
                        ).fetchone()
                        target_confirmed = target is not None and target["status"] == "confirmed"
                    confirmed = confirmed and target_confirmed
                status = "confirmed" if confirmed else "pending"
                final_statuses[position] = status
                if confirmed:
                    conn.execute(
                        "UPDATE events SET status = 'confirmed', decided_at = datetime('now') WHERE id = ?",
                        (ids[position],),
                    )
                counts[status] += 1
    return counts


def _clone_conn(conn):
    clone = sqlite3.connect(":memory:")
    clone.row_factory = sqlite3.Row
    clone.execute("PRAGMA foreign_keys=ON")
    conn.backup(clone)
    return clone


def _snapshot(conn):
    rows = conn.execute("SELECT * FROM events ORDER BY id").fetchall()
    snapshot = []
    for row in rows:
        item = dict(row)
        item["created_at"] = item["created_at"] is not None
        item["decided_at"] = item["decided_at"] is not None
        snapshot.append(item)
    return snapshot


def _insert_track(conn, game_id, team_id, segments):
    cur = conn.execute(
        "INSERT INTO tracks (game_id, kind, team_id) VALUES (?, 'player', ?)",
        (game_id, team_id),
    )
    assert cur.lastrowid is not None
    track_id = cur.lastrowid
    for start_s, end_s, player_id in segments:
        conn.execute(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            (track_id, start_s, end_s, player_id),
        )
    return track_id


def _insert_event(
    conn,
    game_id,
    *,
    type="shot",
    status="pending",
    source="auto",
    confidence=0.9,
    track_id=None,
    player_id=None,
    team_id=None,
    start_s=10.0,
    end_s=None,
    payload=None,
    related_event_id=None,
    reopened_at=None,
):
    if payload is None:
        if type == "shot":
            payload = {"made": True, "points": 2}
        elif type == "free_throw":
            payload = {"made": True}
        else:
            payload = {}
    cur = conn.execute(
        """
        INSERT INTO events
            (game_id, type, status, source, confidence, detector, detector_version,
             track_id, player_id, team_id, start_s, end_s, payload_json, related_event_id, reopened_at)
        VALUES (?, ?, ?, ?, ?, 'd', '1', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            game_id,
            type,
            status,
            source,
            confidence,
            track_id,
            player_id,
            team_id,
            start_s,
            end_s,
            json.dumps(payload),
            related_event_id,
            reopened_at,
        ),
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _candidate(type, payload, **kwargs):
    return CandidateEvent(
        type=type,
        start_s=kwargs.pop("start_s", 10.0),
        confidence=kwargs.pop("confidence", 0.9),
        detector=kwargs.pop("detector", "d"),
        detector_version=kwargs.pop("detector_version", "1"),
        payload=payload,
        **kwargs,
    )


def _seed_exclude_fixture(conn, rng):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    away = g["away_team_id"]
    other_game = games.create_game(conn, "Other", home, away)
    with conn:
        tr_home = _insert_track(conn, g["id"], home, [(0, 100, None)])
        tr_none = _insert_track(conn, g["id"], None, [(0, 100, None)])
        tr_away = _insert_track(conn, g["id"], away, [(0, 100, None)])
        types = ["shot", "shot", "assist", "rebound", "free_throw", "steal"]
        tracks_for_decided = [None, None, tr_home, tr_none, tr_away]
        times = [10.0, 10.0, 10.25, 10.5, 11.0, 11.5, 20.0, 20.0, 20.5, 30.0]
        for _ in range(rng.randint(12, 24)):
            source = rng.choice(["auto", "auto", "auto", "manual"])
            status = rng.choice(["confirmed", "rejected", "pending", "pending"])
            reopened = rng.choice([None, "2026-01-01 00:00:00"]) if status == "pending" else None
            _insert_event(
                conn,
                g["id"],
                type=rng.choice(types),
                status=status,
                source=source,
                track_id=rng.choice(tracks_for_decided),
                start_s=rng.choice(times) + rng.choice([-0.25, 0.0, 0.0, 0.25]),
                reopened_at=reopened,
            )
        for _ in range(3):
            _insert_event(
                conn,
                other_game["id"],
                type="shot",
                status="confirmed",
                source="auto",
                start_s=rng.choice(times),
            )
        candidates = []
        n = rng.randint(15, 30)
        candidate_types = ["shot", "shot", "assist", "rebound", "steal", "unknown"]
        candidate_tracks = [None, tr_home, tr_none, tr_away, 9999]
        for _ in range(n):
            start_s = rng.choice(times) + rng.choice([-0.5, -0.3, 0.0, 0.1, 0.5])
            candidates.append(
                _candidate(
                    rng.choice(candidate_types),
                    {"made": True, "points": 2},
                    start_s=start_s,
                    confidence=rng.random(),
                    track_id=rng.choice(candidate_tracks),
                    team_id=rng.choice([None, home, away]),
                )
            )
        for candidate in candidates:
            if rng.random() < 0.5:
                candidate.related_index = rng.randint(-1, n)
                candidate.related_event_id = rng.choice([None, 1, 2, 3])
    return g["id"], candidates


@pytest.mark.parametrize("seed", range(12))
def test_exclude_decided_matches_reference_randomized(conn, seed):
    rng = random.Random(seed)
    game_id, candidates = _seed_exclude_fixture(conn, rng)
    expected = _reference_exclude_decided(conn, game_id, candidates)
    actual = runner.exclude_decided(conn, game_id, candidates)
    assert actual == expected


def test_exclude_decided_handles_boundaries_ties_and_nonfinite_times(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        _insert_event(conn, g["id"], status="confirmed", source="auto", track_id=None, start_s=10.0)
        _insert_event(conn, g["id"], status="confirmed", source="auto", track_id=tr, start_s=10.0)
        _insert_event(conn, g["id"], status="rejected", source="auto", track_id=tr, start_s=10.5)
        tie_low = _insert_event(conn, g["id"], status="confirmed", source="auto", track_id=None, start_s=20.0)
        tie_high = _insert_event(conn, g["id"], status="confirmed", source="auto", track_id=None, start_s=21.0)
    assert tie_low < tie_high
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=10.5, track_id=tr),
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, track_id=9999),
        _candidate("shot", {"made": True, "points": 2}, start_s=20.5, track_id=None),
        _candidate("shot", {"made": True, "points": 2}, start_s=float("nan"), track_id=tr),
        _candidate("shot", {"made": True, "points": 2}, start_s=float("inf"), track_id=tr),
        _candidate("shot", {"made": True, "points": 2}, start_s=10.5, track_id=None),
    ]
    expected = _reference_exclude_decided(conn, g["id"], candidates)
    actual = runner.exclude_decided(conn, g["id"], candidates)
    assert actual == expected
    assert len(actual) == 2 and actual[0] is candidates[3] and actual[1] is candidates[4]


def _seed_replace_fixture(conn, rng):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    away = g["away_team_id"]
    odd = rosters.create_team(conn, "Odd")
    p3 = rosters.add_player(conn, odd["id"], "Odd", "99")
    other_game = games.create_game(conn, "Other", home, away)
    with conn:
        tr_a = _insert_track(
            conn,
            g["id"],
            home,
            [(0, 15, p1["id"]), (10, 30, p2["id"]), (30, 100, None)],
        )
        tr_b = _insert_track(conn, g["id"], None, [(0, 100, None)])
        tr_c = _insert_track(conn, g["id"], away, [(0, 100, p2["id"])])
        tr_d = _insert_track(conn, g["id"], home, [(0, 100, p3["id"])])
        tr_other = _insert_track(conn, other_game["id"], home, [(0, 100, None)])
        valid_tracks = [None, tr_a, tr_b, tr_c, tr_d]
        valid_teams = [None, home, away]

        existing_targets = []
        for status in ("confirmed", "rejected"):
            for i in range(2):
                existing_targets.append(
                    _insert_event(
                        conn,
                        g["id"],
                        type="shot",
                        status=status,
                        source="auto",
                        track_id=tr_a,
                        team_id=home,
                        start_s=50.0 + i,
                    )
                )
        free_throw_target = _insert_event(
            conn,
            g["id"],
            type="free_throw",
            status="confirmed",
            source="auto",
            track_id=tr_a,
            team_id=home,
            start_s=54.0,
            payload={"made": False},
        )
        non_shot_target = _insert_event(
            conn,
            g["id"],
            type="rebound",
            status="confirmed",
            source="auto",
            track_id=tr_a,
            team_id=home,
            start_s=60.0,
        )
        pending_target = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr_a,
            team_id=home,
            start_s=61.0,
        )
        other_game_target = _insert_event(
            conn,
            other_game["id"],
            type="shot",
            status="confirmed",
            source="auto",
            track_id=tr_other,
            start_s=62.0,
        )

        old_pending = []
        pending_times = [10.0, 20.0, 20.0, 30.5, 40.0, 55.0]
        for i in range(rng.randint(3, 6)):
            old_type = rng.choice(["shot", "rebound", "assist"])
            old_id = _insert_event(
                conn,
                g["id"],
                type=old_type,
                status="pending",
                source="auto",
                track_id=rng.choice(valid_tracks),
                team_id=rng.choice(valid_teams),
                start_s=pending_times[i % len(pending_times)],
                payload={"made": True, "points": 2} if old_type == "shot" else {},
            )
            old_pending.append(old_id)
        reopened_id = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr_a,
            team_id=home,
            start_s=25.0,
            reopened_at="2026-01-01 00:00:00",
        )

        repair_rows = []
        for i in range(rng.randint(2, 5)):
            repair_rows.append(
                _insert_event(
                    conn,
                    g["id"],
                    type=rng.choice(["assist", "rebound", "shot"]),
                    status=rng.choice(["confirmed", "rejected"]),
                    source=rng.choice(["auto", "auto", "manual"]),
                    track_id=tr_a,
                    team_id=home,
                    start_s=70.0 + i,
                    related_event_id=rng.choice(old_pending),
                )
            )
        _insert_event(
            conn,
            g["id"],
            type="assist",
            status="confirmed",
            source="auto",
            track_id=tr_a,
            team_id=home,
            start_s=80.0,
            related_event_id=reopened_id,
        )
        other_pending = _insert_event(
            conn,
            other_game["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr_other,
            start_s=10.0,
        )
        _insert_event(
            conn,
            other_game["id"],
            type="assist",
            status="confirmed",
            source="auto",
            track_id=tr_other,
            start_s=11.0,
            related_event_id=other_pending,
        )

        candidates = []
        n = rng.randint(10, 20)
        candidate_types = [
            "shot",
            "shot",
            "shot",
            "assist",
            "assist",
            "rebound",
            "free_throw",
            "steal",
            "block",
        ]
        times = [5.0, 10.0, 10.25, 10.5, 15.0, 20.0, 20.5, 25.5, 30.0, 30.5, 40.0, 55.0]
        for _ in range(n):
            event_type = rng.choice(candidate_types)
            if event_type == "shot":
                payload = {"made": rng.choice([True, False]), "points": rng.choice([2, 3])}
                if rng.random() < 0.5:
                    payload["x"] = rng.uniform(0, 50)
                    payload["y"] = rng.uniform(0, 50)
            elif event_type == "free_throw":
                payload = {"made": rng.choice([True, False])}
            else:
                payload = {}
            start_s = rng.choice(times) + rng.choice([-0.5, -0.25, 0.0, 0.25, 0.5])
            start_s = max(0.0, start_s)
            end_s = None
            if event_type in ("shot", "free_throw") and rng.random() < 0.5:
                end_s = start_s + rng.choice([0.1, 0.5, 2.0])
            candidates.append(
                _candidate(
                    event_type,
                    payload,
                    start_s=start_s,
                    end_s=end_s,
                    confidence=rng.choice([0.1, 0.5, 0.79, 0.8, 0.85, 0.9, 1.0]),
                    track_id=rng.choice(valid_tracks),
                    team_id=rng.choice(valid_teams),
                    detector=rng.choice(["d", "traj"]),
                    detector_version=rng.choice(["1", "2"]),
                )
            )
        shot_positions = [i for i, candidate in enumerate(candidates) if candidate.type == "shot"]
        free_throw_positions = [i for i, candidate in enumerate(candidates) if candidate.type == "free_throw"]
        for candidate in candidates:
            if candidate.type not in ("assist", "rebound"):
                continue
            relation_kind = rng.choice(["index", "event", "none"])
            if relation_kind == "index":
                parent_positions = (
                    shot_positions if candidate.type == "assist" else [*shot_positions, *free_throw_positions]
                )
                if parent_positions:
                    candidate.related_index = rng.choice(parent_positions)
            elif relation_kind == "event":
                target_pool = existing_targets if candidate.type == "assist" else [*existing_targets, free_throw_target]
                candidate.related_event_id = rng.choice(target_pool)
        thresholds = {
            "shot": rng.choice([0.5, 0.8, 0.85, 0.95]),
            "assist": rng.choice([0.5, 0.8, 0.85, 0.95]),
            "rebound": rng.choice([0.5, 0.8, 0.85, 0.95]),
        }
        fixture = {
            "repair_rows": repair_rows,
            "old_pending": old_pending,
            "reopened_id": reopened_id,
            "existing_targets": existing_targets,
            "non_shot_target": non_shot_target,
            "pending_target": pending_target,
            "other_game_target": other_game_target,
            "tr_a": tr_a,
            "tr_b": tr_b,
            "tr_c": tr_c,
            "tr_d": tr_d,
            "tr_other": tr_other,
            "other_game_id": other_game["id"],
            "invalid_track_id": tr_other,
            "outside_track_id": _insert_track(conn, g["id"], odd["id"], [(0, 100, None)]),
            "outside_team_id": odd["id"],
            "home": home,
            "away": away,
        }
    return g["id"], candidates, thresholds, fixture


@pytest.mark.parametrize("seed", range(12))
def test_replace_pending_matches_reference_randomized(conn, seed):
    rng = random.Random(seed)
    game_id, candidates, thresholds, _ = _seed_replace_fixture(conn, rng)
    reference_conn = _clone_conn(conn)
    expected_counts = _reference_replace_pending_auto_events(
        reference_conn, game_id, candidates, thresholds, confirm=True
    )
    actual_counts = events.replace_pending_auto_events(conn, game_id, candidates, thresholds, confirm=True)
    assert actual_counts == expected_counts
    assert _snapshot(conn) == _snapshot(reference_conn)


def test_replace_pending_handles_forward_related_index_and_sequence_gap(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    tr = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=home)["id"]
    with conn:
        gone = _insert_event(conn, g["id"], type="shot", status="confirmed", source="auto", track_id=tr, start_s=0.0)
        conn.execute("DELETE FROM events WHERE id = ?", (gone,))
    candidates = [
        _candidate(
            "assist",
            {},
            start_s=10.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
            related_index=1,
        ),
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=10.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        ),
        _candidate(
            "assist",
            {},
            start_s=11.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
            related_index=1,
        ),
    ]
    reference_conn = _clone_conn(conn)
    expected = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    actual = events.replace_pending_auto_events(conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True)
    assert actual == expected
    assert _snapshot(conn) == _snapshot(reference_conn)


def _invalid_cases(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    odd = rosters.create_team(conn, "Odd")
    other_game = games.create_game(conn, "Other", home, g["away_team_id"])
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, p1["id"])])
        tr_other = _insert_track(conn, other_game["id"], home, [(0, 100, None)])
        outside_track = _insert_track(conn, g["id"], odd["id"], [(0, 100, None)])
        confirmed_shot = _insert_event(
            conn, g["id"], type="shot", status="confirmed", source="auto", track_id=tr, start_s=5.0
        )
        rejected_shot = _insert_event(
            conn, g["id"], type="shot", status="rejected", source="auto", track_id=tr, start_s=6.0
        )
        pending_shot = _insert_event(
            conn, g["id"], type="shot", status="pending", source="auto", track_id=tr, start_s=7.0
        )
        rebound_event = _insert_event(
            conn, g["id"], type="rebound", status="confirmed", source="auto", track_id=tr, start_s=8.0
        )
        confirmed_free_throw = _insert_event(
            conn,
            g["id"],
            type="free_throw",
            status="confirmed",
            source="auto",
            track_id=tr,
            start_s=8.5,
            payload={"made": False},
        )
        other_shot = _insert_event(conn, other_game["id"], type="shot", status="confirmed", source="auto", start_s=9.0)
    good_shot = {"made": True, "points": 2}
    shot = _candidate("shot", good_shot, start_s=10.0, track_id=tr, team_id=home)
    cases = [
        ("unknown_type", [_candidate("wat", {})]),
        ("negative_start", [_candidate("shot", good_shot, start_s=-1.0)]),
        ("nan_start", [_candidate("shot", good_shot, start_s=float("nan"))]),
        ("bool_start", [_candidate("shot", good_shot, start_s=True)]),
        ("end_not_after", [_candidate("shot", good_shot, start_s=10.0, end_s=10.0)]),
        ("end_nan", [_candidate("shot", good_shot, start_s=10.0, end_s=float("nan"))]),
        ("confidence_bool", [_candidate("shot", good_shot, confidence=True)]),
        ("confidence_str", [_candidate("shot", good_shot, confidence="0.5")]),
        ("confidence_high", [_candidate("shot", good_shot, confidence=1.1)]),
        ("confidence_nan", [_candidate("shot", good_shot, confidence=float("nan"))]),
        (
            "mutually_exclusive",
            [
                shot,
                _candidate(
                    "assist",
                    {},
                    track_id=tr,
                    team_id=home,
                    related_index=0,
                    related_event_id=confirmed_shot,
                ),
            ],
        ),
        ("missing_track", [_candidate("shot", good_shot, track_id=999999)]),
        ("other_game_track", [_candidate("shot", good_shot, track_id=tr_other)]),
        ("outside_team_track", [_candidate("shot", good_shot, track_id=outside_track)]),
        ("outside_team", [_candidate("shot", good_shot, team_id=odd["id"])]),
        ("related_index_bool", [shot, _candidate("assist", {}, related_index=True)]),
        ("related_index_negative", [shot, _candidate("assist", {}, related_index=-1)]),
        ("related_index_out_of_range", [shot, _candidate("assist", {}, related_index=2)]),
        ("related_index_self", [_candidate("assist", {}, related_index=0)]),
        (
            "related_index_target_not_shot",
            [_candidate("rebound", {}), _candidate("assist", {}, related_index=0)],
        ),
        (
            "related_index_assist_to_free_throw",
            [
                _candidate("free_throw", {"made": False}, track_id=tr, team_id=home),
                _candidate("assist", {}, track_id=tr, team_id=home, related_index=0),
            ],
        ),
        (
            "related_index_rebound_to_non_parent",
            [
                _candidate("rebound", {}, track_id=tr, team_id=home),
                _candidate("rebound", {}, track_id=tr, team_id=home, related_index=0),
            ],
        ),
        ("related_index_on_shot", [shot, _candidate("shot", good_shot, related_index=0)]),
        ("related_event_id_bool", [_candidate("assist", {}, related_event_id=True)]),
        ("related_event_id_str", [_candidate("assist", {}, related_event_id="1")]),
        ("related_event_id_missing", [_candidate("assist", {}, related_event_id=999999)]),
        ("related_event_id_other_game", [_candidate("assist", {}, related_event_id=other_shot)]),
        ("related_event_id_not_shot", [_candidate("assist", {}, related_event_id=rebound_event)]),
        ("related_event_id_pending", [_candidate("assist", {}, related_event_id=pending_shot)]),
        ("related_event_id_on_shot", [_candidate("shot", good_shot, related_event_id=confirmed_shot)]),
        (
            "payload_before_track",
            [
                _candidate("shot", {"made": True, "points": 4}, track_id=tr),
                _candidate("shot", good_shot, track_id=999999),
            ],
        ),
        (
            "track_before_payload",
            [
                _candidate("shot", good_shot, track_id=999999),
                _candidate("shot", {"made": True, "points": 4}, track_id=tr),
            ],
        ),
        (
            "missing_event_before_structural",
            [
                _candidate("assist", {}, related_event_id=999999),
                _candidate("assist", {}, related_index=-1),
            ],
        ),
        (
            "structural_before_missing_event",
            [
                _candidate("assist", {}, related_index=-1),
                _candidate("assist", {}, related_event_id=999999),
            ],
        ),
        (
            "track_before_relation",
            [
                _candidate("assist", {}, related_event_id=999999),
                _candidate("shot", good_shot, track_id=999999),
            ],
        ),
        (
            "valid_rejected_target",
            [shot, _candidate("assist", {}, track_id=tr, team_id=home, related_event_id=rejected_shot)],
        ),
        (
            "valid_free_throw_target",
            [_candidate("rebound", {}, track_id=tr, team_id=home, related_event_id=confirmed_free_throw)],
        ),
        (
            "valid_free_throw_index",
            [
                _candidate("free_throw", {"made": False}, track_id=tr, team_id=home),
                _candidate("rebound", {}, track_id=tr, team_id=home, related_index=0),
            ],
        ),
    ]
    return g["id"], cases


def test_replace_pending_validation_errors_match_reference(conn):
    game_id, cases = _invalid_cases(conn)
    for name, candidates in cases:
        actual_conn = _clone_conn(conn)
        reference_conn = _clone_conn(conn)
        actual_error = None
        reference_error = None
        try:
            events.replace_pending_auto_events(actual_conn, game_id, candidates, {"shot": 0.85}, confirm=True)
        except Exception as exc:
            actual_error = (type(exc), str(exc))
        try:
            _reference_replace_pending_auto_events(reference_conn, game_id, candidates, {"shot": 0.85}, confirm=True)
        except Exception as exc:
            reference_error = (type(exc), str(exc))
        assert actual_error == reference_error, name
        if not name.startswith("valid_"):
            assert actual_error is not None, name
        assert _snapshot(actual_conn) == _snapshot(reference_conn), name


def test_exclude_decided_duplicate_time_uses_smallest_event_id(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        specific_low = _insert_event(conn, g["id"], status="confirmed", source="auto", track_id=tr, start_s=10.0)
        wildcard_high = _insert_event(conn, g["id"], status="confirmed", source="auto", track_id=None, start_s=10.0)
        duplicate_same_bucket = _insert_event(
            conn, g["id"], status="confirmed", source="auto", track_id=tr, start_s=10.0
        )
    assert specific_low < wildcard_high < duplicate_same_bucket
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, track_id=tr),
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, track_id=9999),
        _candidate("assist", {}, start_s=20.0, related_index=0),
        _candidate("assist", {}, start_s=20.0, related_index=1),
    ]
    expected = _reference_exclude_decided(conn, g["id"], candidates)
    actual = runner.exclude_decided(conn, g["id"], candidates)
    assert actual == expected
    assert [(c.related_index, c.related_event_id) for c in actual] == [
        (None, specific_low),
        (None, wildcard_high),
    ]


def test_replace_pending_repairs_duplicate_and_overlap_ties(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        old_dup = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=10.0,
        )
        old_tie = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=20.5,
        )
        old_none = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=None,
            team_id=home,
            start_s=30.0,
        )
        repair_dup = _insert_event(
            conn,
            g["id"],
            type="assist",
            status="confirmed",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=100.0,
            related_event_id=old_dup,
        )
        repair_tie = _insert_event(
            conn,
            g["id"],
            type="assist",
            status="rejected",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=101.0,
            related_event_id=old_tie,
        )
        repair_none = _insert_event(
            conn,
            g["id"],
            type="assist",
            status="confirmed",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=102.0,
            related_event_id=old_none,
        )
    candidates = [
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=10.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        ),
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=10.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        ),
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=20.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        ),
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=21.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        ),
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=30.0,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        ),
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=30.0,
            confidence=0.9,
            track_id=None,
            team_id=home,
        ),
    ]
    reference_conn = _clone_conn(conn)
    expected = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    actual = events.replace_pending_auto_events(conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True)
    assert actual == expected
    assert _snapshot(conn) == _snapshot(reference_conn)
    new_ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM events WHERE game_id = ? AND source = 'auto' AND type = 'shot' ORDER BY id",
            (g["id"],),
        ).fetchall()
    ]
    assert len(new_ids) == len(candidates)
    related = {
        row["id"]: row["related_event_id"]
        for row in conn.execute(
            "SELECT id, related_event_id FROM events WHERE id IN (?, ?, ?)",
            (repair_dup, repair_tie, repair_none),
        )
    }
    assert related[repair_dup] == new_ids[0]
    assert related[repair_tie] == new_ids[2]
    assert related[repair_none] == new_ids[5]


def test_replace_pending_empty_candidates_clears_pending_and_unlinks_decided(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        old_pending = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=10.0,
        )
        reopened = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=15.0,
            reopened_at="2026-01-01 00:00:00",
        )
        decided = _insert_event(
            conn,
            g["id"],
            type="assist",
            status="confirmed",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=20.0,
            related_event_id=old_pending,
        )
    reference_conn = _clone_conn(conn)
    expected = _reference_replace_pending_auto_events(reference_conn, g["id"], [], {"shot": 0.85}, confirm=True)
    actual = events.replace_pending_auto_events(conn, g["id"], [], {"shot": 0.85}, confirm=True)
    assert actual == expected == {"confirmed": 0, "pending": 0}
    assert _snapshot(conn) == _snapshot(reference_conn)
    assert conn.execute("SELECT COUNT(*) FROM events WHERE id = ?", (old_pending,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events WHERE id = ?", (reopened,)).fetchone()[0] == 1
    related = conn.execute("SELECT related_event_id FROM events WHERE id = ?", (decided,)).fetchone()[0]
    assert related is None


def test_replace_pending_uses_returning_ids_with_trigger_side_effects(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        base_target = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="confirmed",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=1.0,
        )
        conn.execute(
            """
            CREATE TRIGGER side_effect AFTER INSERT ON events
            WHEN NEW.source = 'auto' AND NEW.type = 'shot' AND NEW.start_s >= 10.0
            BEGIN
                INSERT INTO events
                    (game_id, type, status, source, confidence, detector, detector_version,
                     start_s, payload_json)
                VALUES (NEW.game_id, 'foul', 'rejected', 'auto', 0.5, 'd', '1', 999.0, '{}');
            END
            """
        )
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, track_id=tr, team_id=home),
        _candidate("assist", {}, start_s=10.0, track_id=tr, team_id=home, related_index=0, confidence=0.9),
        _candidate("assist", {}, start_s=11.0, track_id=tr, team_id=home, related_event_id=base_target),
        _candidate("shot", {"made": True, "points": 2}, start_s=11.0, track_id=tr, team_id=home),
        _candidate("rebound", {}, start_s=12.0, track_id=tr, team_id=home, related_index=3, confidence=0.9),
        _candidate("shot", {"made": True, "points": 2}, start_s=12.0, track_id=tr, team_id=home),
        _candidate("assist", {}, start_s=12.0, track_id=tr, team_id=home, related_index=5, confidence=0.9),
    ]
    reference_conn = _clone_conn(conn)
    expected = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8, "rebound": 0.8}, confirm=True
    )
    actual = events.replace_pending_auto_events(
        conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8, "rebound": 0.8}, confirm=True
    )
    assert actual == expected
    assert _snapshot(conn) == _snapshot(reference_conn)
    new_shot_ids = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM events WHERE game_id = ? AND type = 'shot' AND start_s >= 10 AND start_s < 20 ORDER BY id",
            (g["id"],),
        ).fetchall()
    ]
    assert len(new_shot_ids) == 3
    linked = conn.execute(
        "SELECT id, start_s, related_event_id FROM events WHERE game_id = ? AND type IN ('assist', 'rebound') "
        "AND start_s >= 10 AND start_s < 20 ORDER BY id",
        (g["id"],),
    ).fetchall()
    assert [(row["start_s"], row["related_event_id"]) for row in linked] == [
        (10.0, new_shot_ids[0]),
        (11.0, base_target),
        (12.0, new_shot_ids[1]),
        (12.0, new_shot_ids[2]),
    ]
    assert conn.execute("SELECT COUNT(*) FROM events WHERE type = 'foul'").fetchone()[0] == 3


def test_replace_pending_status_update_triggers_match_reference_order(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        target = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="rejected",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=50.0,
        )
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, track_id=tr, team_id=home),
        _candidate("assist", {}, start_s=11.0, track_id=tr, team_id=home, related_event_id=target, confidence=0.9),
    ]
    reference_conn = _clone_conn(conn)
    for c in (conn, reference_conn):
        c.execute(
            f"""
            CREATE TEMP TRIGGER promote_target AFTER UPDATE OF status ON events
            WHEN NEW.status = 'confirmed' AND OLD.status = 'pending'
                AND NEW.type = 'shot' AND NEW.start_s = 10.0
            BEGIN
                UPDATE events SET status = 'confirmed' WHERE id = {target};
            END
            """
        )
    expected = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    actual = events.replace_pending_auto_events(conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True)
    assert actual == expected == {"confirmed": 2, "pending": 0}
    assert _snapshot(conn) == _snapshot(reference_conn)
    assert conn.execute("SELECT status FROM events WHERE id = ?", (target,)).fetchone()[0] == "confirmed"


@pytest.mark.parametrize("failure", ["insert", "update", "status", "delete"])
def test_replace_pending_rolls_back_on_sql_failure(conn, failure):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, None)])
        old_pending = _insert_event(
            conn,
            g["id"],
            type="shot",
            status="pending",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=10.0,
        )
        repair = _insert_event(
            conn,
            g["id"],
            type="assist",
            status="confirmed",
            source="auto",
            track_id=tr,
            team_id=home,
            start_s=90.0,
            related_event_id=old_pending,
        )
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, track_id=tr, team_id=home),
        _candidate("assist", {}, start_s=10.0, track_id=tr, team_id=home, related_index=0, confidence=0.9),
        _candidate("shot", {"made": True, "points": 2}, start_s=11.0, track_id=tr, team_id=home),
    ]
    triggers = {
        "insert": """
            CREATE TRIGGER fail_op BEFORE INSERT ON events
            WHEN NEW.start_s = 11.0
            BEGIN
                SELECT RAISE(ABORT, 'injected insert failure');
            END;
        """,
        "update": f"""
            CREATE TRIGGER fail_op BEFORE UPDATE OF related_event_id ON events
            WHEN OLD.id = {repair}
            BEGIN
                SELECT RAISE(ABORT, 'injected update failure');
            END;
        """,
        "status": """
            CREATE TRIGGER fail_op BEFORE UPDATE OF status ON events
            WHEN NEW.status = 'confirmed' AND OLD.status = 'pending' AND OLD.start_s = 11.0
            BEGIN
                SELECT RAISE(ABORT, 'injected status failure');
            END;
        """,
        "delete": """
            CREATE TRIGGER fail_op BEFORE DELETE ON events
            WHEN OLD.id IN (SELECT id FROM events WHERE status = 'pending' AND source = 'auto')
            BEGIN
                SELECT RAISE(ABORT, 'injected delete failure');
            END;
        """,
    }
    actual_conn = _clone_conn(conn)
    reference_conn = _clone_conn(conn)
    for c in (actual_conn, reference_conn):
        c.execute(triggers[failure])
        c.commit()
    before_actual = _snapshot(actual_conn)
    before_reference = _snapshot(reference_conn)
    actual_error = None
    reference_error = None
    try:
        events.replace_pending_auto_events(actual_conn, g["id"], candidates, {"shot": 0.85}, confirm=True)
    except Exception as exc:
        actual_error = (type(exc), str(exc))
    try:
        _reference_replace_pending_auto_events(reference_conn, g["id"], candidates, {"shot": 0.85}, confirm=True)
    except Exception as exc:
        reference_error = (type(exc), str(exc))
    assert actual_error == reference_error
    assert actual_error is not None
    assert _snapshot(actual_conn) == before_actual
    assert _snapshot(reference_conn) == before_reference
    for c in (actual_conn, reference_conn):
        c.execute("DROP TRIGGER fail_op")
        c.commit()
    actual_after = events.replace_pending_auto_events(actual_conn, g["id"], candidates, {"shot": 0.85}, confirm=True)
    reference_after = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85}, confirm=True
    )
    assert actual_after == reference_after
    assert _snapshot(actual_conn) == _snapshot(reference_conn)


@pytest.mark.skipif(not hasattr(sqlite3.Connection, "setlimit"), reason="SQLite runtime limits unavailable")
def test_replace_pending_respects_low_sqlite_variable_limit(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        track_ids = []
        for _ in range(130):
            track_ids.append(_insert_track(conn, g["id"], home, [(0, 100, p1["id"])]))
        targets = []
        for i in range(80):
            targets.append(
                _insert_event(
                    conn,
                    g["id"],
                    type="shot",
                    status="confirmed",
                    source="auto",
                    track_id=track_ids[0],
                    team_id=home,
                    start_s=500.0 + i,
                )
            )
    candidates = [
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=10.0 + i,
            confidence=0.9,
            track_id=track_ids[i],
            team_id=home,
        )
        for i in range(130)
    ]
    candidates.extend(
        _candidate(
            "assist",
            {},
            start_s=20.0 + i,
            confidence=0.9,
            track_id=track_ids[i],
            team_id=home,
            related_event_id=targets[i],
        )
        for i in range(80)
    )
    candidates.extend(
        _candidate(
            "rebound",
            {},
            start_s=30.0 + i,
            confidence=0.9,
            track_id=track_ids[i],
            team_id=home,
            related_index=i,
        )
        for i in range(80)
    )
    reference_conn = _clone_conn(conn)
    reference_conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 70)
    conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 70)
    expected = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8, "rebound": 0.8}, confirm=True
    )
    actual = events.replace_pending_auto_events(
        conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8, "rebound": 0.8}, confirm=True
    )
    assert actual == expected == {"confirmed": 290, "pending": 0}
    assert _snapshot(conn) == _snapshot(reference_conn)


def test_replace_pending_old_sqlite_uses_per_row_related_updates(conn, monkeypatch):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100, p1["id"])])
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=10.0, confidence=0.9, track_id=tr, team_id=home),
        _candidate("assist", {}, start_s=11.0, confidence=0.9, track_id=tr, team_id=home, related_index=0),
    ]
    reference_conn = _clone_conn(conn)
    expected = _reference_replace_pending_auto_events(
        reference_conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True
    )
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 32, 0))
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        actual = events.replace_pending_auto_events(
            conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True
        )
    finally:
        conn.set_trace_callback(None)
    assert actual == expected == {"confirmed": 2, "pending": 0}
    assert _snapshot(conn) == _snapshot(reference_conn)
    assert not any("WITH upd" in statement for statement in statements)


def test_exclude_decided_large_fixture_is_linear(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100000, p1["id"])])
        n = 5000
        conn.executemany(
            """
            INSERT INTO events
                (game_id, type, status, source, confidence, detector, detector_version,
                 track_id, team_id, start_s, payload_json)
            VALUES (?, 'shot', 'confirmed', 'auto', 0.9, 'd', '1', ?, ?, ?, '{"made": true, "points": 2}')
            """,
            [(g["id"], tr, home, float(i)) for i in range(n)],
        )
    candidates = [
        _candidate(
            "shot",
            {"made": True, "points": 2},
            start_s=float(i) + 0.1,
            confidence=0.9,
            track_id=tr,
            team_id=home,
        )
        for i in range(n)
    ]
    statements = []
    conn.set_trace_callback(statements.append)
    started = time.perf_counter()
    kept = runner.exclude_decided(conn, g["id"], candidates)
    elapsed = time.perf_counter() - started
    conn.set_trace_callback(None)
    assert kept == []
    assert len(statements) <= 5
    assert elapsed < 1.0


def test_replace_pending_large_fixture_statement_count_and_links(conn):
    g, p1, p2 = setup_game(conn)
    home = g["home_team_id"]
    with conn:
        tr = _insert_track(conn, g["id"], home, [(0, 100000, p1["id"])])
        pairs = 1000
        repairs = 500
        old_pending_ids = []
        for i in range(pairs):
            old_pending_ids.append(
                _insert_event(
                    conn,
                    g["id"],
                    type="shot",
                    status="pending",
                    source="auto",
                    track_id=tr,
                    team_id=home,
                    start_s=5.0 + i,
                )
            )
        repair_ids = []
        for i in range(repairs):
            repair_ids.append(
                _insert_event(
                    conn,
                    g["id"],
                    type="assist",
                    status="confirmed",
                    source="auto",
                    track_id=tr,
                    team_id=home,
                    start_s=10000.0 + i,
                    related_event_id=old_pending_ids[i],
                )
            )
    candidates = []
    for i in range(pairs):
        candidates.append(
            _candidate(
                "shot",
                {"made": True, "points": 2},
                start_s=5.1 + i,
                confidence=0.9,
                track_id=tr,
                team_id=home,
            )
        )
        candidates.append(
            _candidate(
                "assist",
                {},
                start_s=5.1 + i,
                confidence=0.9,
                track_id=tr,
                team_id=home,
                related_index=i * 2,
            )
        )
    statements = []
    conn.set_trace_callback(statements.append)
    started = time.perf_counter()
    counts = events.replace_pending_auto_events(conn, g["id"], candidates, {"shot": 0.85, "assist": 0.8}, confirm=True)
    elapsed = time.perf_counter() - started
    conn.set_trace_callback(None)
    assert counts == {"confirmed": 2000, "pending": 0}
    assert elapsed < 1.0
    assert len(statements) < 6000
    update_statements = [s for s in statements if "UPDATE events" in s]
    assert 0 < len(update_statements) <= 16
    assert not any(
        blocked in statement
        for statement in statements
        for blocked in ("SELECT * FROM tracks WHERE id = ?", "SELECT * FROM events WHERE id = ?")
    )
    old_rows = conn.execute(
        "SELECT COUNT(*) FROM events WHERE id IN ({})".format(",".join("?" * len(old_pending_ids))),
        old_pending_ids,
    ).fetchone()[0]
    assert old_rows == 0
    new_shots = conn.execute(
        "SELECT id FROM events WHERE game_id = ? AND source = 'auto' AND type = 'shot' AND start_s >= 5",
        (g["id"],),
    ).fetchall()
    assert len(new_shots) == pairs
    for i, repair_id in enumerate(repair_ids):
        related = conn.execute("SELECT related_event_id FROM events WHERE id = ?", (repair_id,)).fetchone()[0]
        assert related == new_shots[i]["id"]


def test_replace_pending_segment_index_matches_linear_fallback(conn, monkeypatch):
    g, p1, p2 = setup_game(conn)
    clean_segments = []
    cursor = 0.0
    for i in range(12):
        width = 8.0 + (i % 3)
        clean_segments.append((cursor, cursor + width, p1["id"] if i % 2 == 0 else p2["id"]))
        cursor += width + (2.0 if i % 4 == 0 else 0.0)
    malformed_segments = [
        (20.0, 40.0, p1["id"]),
        (0.0, 25.0, p2["id"]),
        (10.0, 15.0, p1["id"]),
        (12.0, 35.0, p2["id"]),
        (50.0, 30.0, p1["id"]),
        (70.0, 80.0, None),
        (65.0, 75.0, p2["id"]),
        (60.0, 60.0, p1["id"]),
        (80.0, 90.0, p2["id"]),
    ]
    short_segments = [(0.0, 10.0, p1["id"]), (10.0, 20.0, None), (20.0, 30.0, p2["id"])]
    with conn:
        clean = _insert_track(conn, g["id"], None, clean_segments)
        malformed = _insert_track(conn, g["id"], None, malformed_segments)
        short = _insert_track(conn, g["id"], None, short_segments)
    track_times = {
        clean: sorted({t for s, e, _ in clean_segments for t in (s, (s + e) / 2.0, e)} | {0.0, cursor + 1.0}),
        malformed: sorted(
            {t for s, e, _ in malformed_segments for t in (s, (s + e) / 2.0, e)}
            | {0.0, 5.0, 10.0, 12.0, 20.0, 25.0, 30.0, 35.0, 40.0, 50.0, 65.0, 70.0, 75.0, 80.0, 90.0}
        ),
        short: [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0],
    }
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=t, confidence=0.9, track_id=track_id)
        for track_id, times in track_times.items()
        for t in times
    ]

    indexed_flags = []
    resolve_calls = []
    original_resolve = events._resolve_segment

    def record_resolve(context, track_id, t):
        result = original_resolve(context, track_id, t)
        resolve_calls.append((track_id, t, result))
        indexed_flags.append(bool(context.get("_segment_index")))
        return result

    built_indexes = []
    original_build = events._build_segment_index

    def spy_build(segments):
        result = original_build(segments)
        built_indexes.append(result)
        return result

    monkeypatch.setattr(events, "_build_segment_index", spy_build)
    monkeypatch.setattr(events, "_resolve_segment", record_resolve)
    indexed_conn = _clone_conn(conn)
    indexed_counts = events.replace_pending_auto_events(indexed_conn, g["id"], candidates, {"shot": 0.85}, confirm=True)
    assert built_indexes and set(built_indexes[0]) == {clean}
    assert indexed_flags and all(indexed_flags)
    indexed_calls = list(resolve_calls)
    assert any(result is not None for _, _, result in indexed_calls)
    assert any(result is None for _, _, result in indexed_calls)
    assert indexed_counts["confirmed"] > 0 and indexed_counts["pending"] > 0

    indexed_flags.clear()
    resolve_calls.clear()
    monkeypatch.setattr(events, "_build_segment_index", lambda segments: {})
    linear_conn = _clone_conn(conn)
    linear_counts = events.replace_pending_auto_events(linear_conn, g["id"], candidates, {"shot": 0.85}, confirm=True)
    assert indexed_flags and not any(indexed_flags)
    assert resolve_calls == indexed_calls
    assert linear_counts == indexed_counts
    assert _snapshot(linear_conn) == _snapshot(indexed_conn)


def test_replace_pending_large_contiguous_segment_index_correctness(conn):
    g, p1, p2 = setup_game(conn)
    n = 20_000
    with conn:
        tr = _insert_track(
            conn,
            g["id"],
            None,
            [(i * 10.0, i * 10.0 + 8.0, p1["id"] if i % 2 == 0 else p2["id"]) for i in range(n)],
        )
    candidates = [
        _candidate("shot", {"made": True, "points": 2}, start_s=i * 10.0 + 2.0, confidence=0.9, track_id=tr)
        for i in range(n)
    ]
    candidates.extend(
        [
            _candidate("shot", {"made": True, "points": 2}, start_s=8.0, confidence=0.9, track_id=tr),
            _candidate("shot", {"made": True, "points": 2}, start_s=n * 10.0 + 1.0, confidence=0.9, track_id=tr),
        ]
    )
    counts = events.replace_pending_auto_events(conn, g["id"], candidates, {"shot": 0.85}, confirm=True)
    assert counts == {"confirmed": n, "pending": 2}
