"""Seed a temporary HoopStats data dir for the browser e2e test.

Usage: python tests/e2e/seed.py <data_dir> <video_path>
The video fixture is generated with ffmpeg (VP9/WebM so Chromium plays it).
"""

import shutil
import subprocess
import sys
from pathlib import Path

from hoopstats import calibration, events, games, rosters, tracks
from hoopstats.config import Settings
from hoopstats.db import open_db


def make_video(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=960x540:rate=5",
            "-t",
            "8",
            "-c:v",
            "libvpx-vp9",
            "-b:v",
            "0",
            "-crf",
            "42",
            "-deadline",
            "realtime",
            "-cpu-used",
            "8",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


def seed(data_dir: Path, video_path: Path) -> None:
    shutil.rmtree(data_dir, ignore_errors=True)
    settings = Settings(data_dir=data_dir)
    conn = open_db(data_dir)
    try:
        home = rosters.create_team(conn, "Harbor City")
        away = rosters.create_team(conn, "Northside")
        hp = [
            rosters.add_player(conn, home["id"], n, num)
            for n, num in [
                ("Ana Ferreira", "23"),
                ("Mila Costa", "11"),
                ("Dee Santos", "7"),
                ("Eva Silva", "34"),
                ("Lu Rocha", "4"),
            ]
        ]
        ap = [
            rosters.add_player(conn, away["id"], n, num)
            for n, num in [
                ("Bea Lima", "11"),
                ("Eve Rocha", "7"),
                ("Cy Mendes", "25"),
                ("Isa Prado", "3"),
                ("Noa Reis", "21"),
            ]
        ]
        g = games.create_game(conn, "Harbor City vs Northside", home["id"], away["id"], "FIBA")
        gdir = games.game_dir(settings, g["id"])
        gdir.mkdir(parents=True, exist_ok=True)
        shutil.copy(video_path, gdir / "source.webm")
        with conn:
            conn.execute(
                "UPDATE games SET video_path = ?, duration_s = ?, fps = ?, status = 'ready' WHERE id = ?",
                (f"games/{g['id']}/source.webm", 8.0, 15.0, g["id"]),
            )
        games.set_periods(
            conn,
            g["id"],
            [
                {"label": "Q1", "start_s": 0, "end_s": 600},
                {"label": "Q2", "start_s": 600, "end_s": 1200},
                {"label": "Q3", "start_s": 1200, "end_s": 1800},
                {"label": "Q4", "start_s": 1800, "end_s": 2400},
            ],
        )
        calibration.set_game_calibration(
            conn,
            g["id"],
            points=[
                {"u": 100, "v": 500, "x": 0, "y": 0},
                {"u": 900, "v": 500, "x": 28, "y": 0},
                {"u": 900, "v": 200, "x": 28, "y": 15},
                {"u": 100, "v": 200, "x": 0, "y": 15},
            ],
        )
        games.set_capabilities(
            conn,
            g["id"],
            {
                "calibration": {"available": True, "source": "manual", "quality": 0.91},
                "camera_moved": False,
                "hoop_visible": True,
                "tracking": {
                    "player_tracks": 3,
                    "ball_detected": True,
                    "far_players_small": False,
                    "fps": 10.0,
                    "batch_size": 8,
                    "device": "cuda:0",
                    "model": "yolo11n.pt",
                    "imgsz": 640,
                    "ball_conf": 0.10,
                },
                "jersey_ocr": True,
                "detectors": {"shot": True, "assist": True, "rebound": True},
                "manual_only": ["free_throw", "steal", "block", "turnover", "foul"],
            },
        )
        games.update_game(
            conn,
            g["id"],
            tracking_fps=10.0,
            tracking_batch_size=8,
            tracking_device="cuda:0",
            tracking_model="yolo11s.pt",
            tracking_imgsz=1280,
            tracking_ball_conf=0.08,
        )

        def manual(type_, start, player=None, team=None, payload=None):
            events.create_manual_event(
                conn,
                g["id"],
                type_,
                start,
                payload or {},
                player_id=player["id"] if player else None,
                team_id=team["id"] if team else None,
            )

        manual("shot", 40, hp[0], payload={"made": True, "points": 3, "x": 24.5, "y": 4.2})
        manual("shot", 85, hp[2], payload={"made": False, "points": 2, "x": 6.1, "y": 9.8})
        manual("shot", 130, ap[0], payload={"made": True, "points": 2, "x": 4.0, "y": 6.5})
        manual("shot", 175, ap[2], payload={"made": True, "points": 2, "x": 24.9, "y": 8.1})
        manual("rebound", 178, hp[3])
        manual("shot", 240, hp[1], payload={"made": True, "points": 3, "x": 25.2, "y": 12.0})
        manual("assist", 241, hp[2])
        manual("steal", 300, ap[1])
        manual("foul", 320, hp[4])
        manual("free_throw", 321, hp[4], payload={"made": True})
        manual("free_throw", 340, hp[4], payload={"made": False})
        manual("turnover", 380, ap[3])

        t1 = tracks.create_track(conn, g["id"], "player", 520, 560, home["id"])
        tracks.assign_segment_player(conn, t1["segments"][0]["id"], hp[2]["id"])
        t2 = tracks.create_track(conn, g["id"], "player", 440, 620, home["id"])
        t3 = tracks.create_track(conn, g["id"], "player", 480, 660, away["id"])
        tracks.create_track(conn, g["id"], "ball", 0, 8, None)

        C = events.CandidateEvent
        cands = [
            C(
                "shot",
                462.0,
                0.80,
                "trajectory-shot",
                "1",
                {"made": True, "points": 3, "x": 23.6, "y": 11.8},
                track_id=t2["id"],
            ),
            C(
                "shot",
                600.0,
                0.75,
                "trajectory-shot",
                "1",
                {"made": False, "points": 3, "x": 25.0, "y": 7.5},
                track_id=t2["id"],
            ),
            C(
                "shot",
                505.0,
                0.72,
                "trajectory-shot",
                "1",
                {"made": False, "points": 2, "x": 5.2, "y": 7.4},
                track_id=t3["id"],
                end_s=508.0,
            ),
            C("rebound", 520.0, 0.60, "putback-rebound", "1", {}, track_id=t1["id"]),
            C("rebound", 640.0, 0.60, "putback-rebound", "1", {}, track_id=t3["id"]),
            C("assist", 465.0, 0.70, "pass-assist", "1", {}, track_id=t2["id"], related_index=0),
        ]
        events.replace_pending_auto_events(conn, g["id"], cands, settings.thresholds, confirm=True)
    finally:
        conn.close()


if __name__ == "__main__":
    data_dir = Path(sys.argv[1])
    video = Path(sys.argv[2])
    make_video(video)
    seed(data_dir, video)
    print(f"seeded {data_dir} with game 1")
