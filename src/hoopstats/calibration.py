import json
import math
import sqlite3

import numpy as np

from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.games import COURT_STANDARDS, get_game


def _clean_points(points: list[dict]) -> list[dict]:
    if not isinstance(points, list) or len(points) < 4:
        raise Invalid("calibration needs at least 4 points")
    clean = []
    for point in points:
        if not isinstance(point, dict):
            raise Invalid("calibration point must be an object")
        if any(isinstance(point.get(key), bool) for key in ("u", "v", "x", "y")):
            raise Invalid("calibration point needs numeric u, v, x and y")
        try:
            values = {key: float(point[key]) for key in ("u", "v", "x", "y")}
        except (KeyError, TypeError, ValueError) as exc:
            raise Invalid("calibration point needs numeric u, v, x and y") from exc
        if not all(math.isfinite(value) for value in values.values()):
            raise Invalid("calibration point values must be finite")
        clean.append(values)
    return clean


def compute_homography(points: list[dict]) -> list[list[float]]:
    """Fit an image ``(u, v)`` to court ``(x, y)`` homography from >= 4 points.

    Uses the direct linear transform: each correspondence contributes two rows
    to ``A h = 0``, solved by the smallest right singular vector using SVD.
    """
    clean = _clean_points(points)
    rows = []
    for p in clean:
        u, v, x, y = p["u"], p["v"], p["x"], p["y"]
        # Cross-multiplying x = (H[0] @ [u, v, 1]) / (H[2] @ [u, v, 1]) gives two linear rows.
        rows.append([u, v, 1.0, 0.0, 0.0, 0.0, -x * u, -x * v, -x])
        rows.append([0.0, 0.0, 0.0, u, v, 1.0, -y * u, -y * v, -y])
    A = np.array(rows, dtype=float)
    # Fewer than 8 independent equations leaves the homography undetermined up to scale.
    if np.linalg.matrix_rank(A) < 8:
        raise Invalid("degenerate calibration points")
    # For exactly four points A is 8x9, so full_matrices is needed for all 9 right singular vectors.
    h = np.linalg.svd(A, full_matrices=A.shape[0] < A.shape[1])[2][-1]
    H = h.reshape(3, 3)
    # Fix the projective scale for stable storage when the bottom-right entry is nonzero.
    if abs(H[2, 2]) > 1e-12:
        H = H / H[2, 2]
    return H.tolist()


def project(homography: list[list[float]], u: float, v: float) -> tuple[float, float]:
    """Project an image point ``(u, v)`` to court coordinates via a homography."""
    h = homography
    # Homogeneous coordinates require dividing both numerators by the third component.
    denom = h[2][0] * u + h[2][1] * v + h[2][2]
    if abs(denom) < 1e-12:
        raise Invalid("point projects to infinity")
    x = (h[0][0] * u + h[0][1] * v + h[0][2]) / denom
    y = (h[1][0] * u + h[1][1] * v + h[1][2]) / denom
    return (x, y)


def _preset_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "court_standard": row["court_standard"],
        "points": json.loads(row["points_json"]),
        "homography": json.loads(row["homography_json"]),
    }


def _clean_preset_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise Invalid("preset name must not be empty")
    return name.strip()


def create_preset(
    conn: sqlite3.Connection,
    name: str,
    court_standard: str,
    points: list[dict],
) -> dict:
    name = _clean_preset_name(name)
    if court_standard not in COURT_STANDARDS:
        raise Invalid(f"unknown court standard {court_standard!r}")
    clean = _clean_points(points)
    homography = compute_homography(clean)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO camera_presets (name, court_standard, points_json, homography_json) VALUES (?, ?, ?, ?)",
                (name, court_standard, json.dumps(clean), json.dumps(homography)),
            )
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"preset {name!r} already exists") from exc
    return {
        "id": cur.lastrowid,
        "name": name,
        "court_standard": court_standard,
        "points": clean,
        "homography": homography,
    }


def list_presets(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM camera_presets ORDER BY id").fetchall()
    return [_preset_dict(row) for row in rows]


def update_preset(conn: sqlite3.Connection, preset_id: int, name: str) -> dict:
    if conn.execute("SELECT 1 FROM camera_presets WHERE id = ?", (preset_id,)).fetchone() is None:
        raise NotFound(f"preset {preset_id} not found")
    name = _clean_preset_name(name)
    try:
        with conn:
            conn.execute("UPDATE camera_presets SET name = ? WHERE id = ?", (name, preset_id))
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"preset {name!r} already exists") from exc
    row = conn.execute("SELECT * FROM camera_presets WHERE id = ?", (preset_id,)).fetchone()
    return _preset_dict(row)


def delete_preset(conn: sqlite3.Connection, preset_id: int) -> None:
    if conn.execute("SELECT 1 FROM camera_presets WHERE id = ?", (preset_id,)).fetchone() is None:
        raise NotFound(f"preset {preset_id} not found")
    with conn:
        conn.execute("DELETE FROM camera_presets WHERE id = ?", (preset_id,))


def _clean_homography(homography: object) -> list[list[float]]:
    if not isinstance(homography, (list, tuple)) or len(homography) != 3:
        raise Invalid("homography must be a 3x3 matrix")
    clean = []
    for row in homography:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise Invalid("homography must be a 3x3 matrix")
        values = []
        for value in row:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise Invalid("homography values must be numbers")
            value = float(value)
            if not math.isfinite(value):
                raise Invalid("homography values must be finite")
            values.append(value)
        clean.append(values)
    return clean


def store_auto_calibration(
    conn: sqlite3.Connection,
    game_id: int,
    points: list[dict],
    homography: list[list[float]],
    *,
    quality: float,
) -> dict:
    get_game(conn, game_id)
    if isinstance(quality, bool) or not isinstance(quality, (int, float)):
        raise Invalid("quality must be a number")
    quality = float(quality)
    if not math.isfinite(quality) or not 0.0 <= quality <= 1.0:
        raise Invalid("quality must be finite and between 0 and 1")
    clean_points = _clean_points(points)
    clean_homography = _clean_homography(homography)
    calibration = {
        "source": "auto",
        "points": clean_points,
        "homography": clean_homography,
        "preset_id": None,
        "quality": quality,
    }
    with conn:
        conn.execute(
            "UPDATE games SET calibration_json = ?, camera_preset_id = NULL WHERE id = ?",
            (json.dumps(calibration), game_id),
        )
    return get_game(conn, game_id)


def set_game_calibration(
    conn: sqlite3.Connection,
    game_id: int,
    *,
    points: list[dict] | None = None,
    preset_id: int | None = None,
) -> dict:
    game = get_game(conn, game_id)
    if (points is None) == (preset_id is None):
        raise Invalid("provide exactly one of points or preset_id")
    if preset_id is not None:
        row = conn.execute("SELECT * FROM camera_presets WHERE id = ?", (preset_id,)).fetchone()
        if row is None:
            raise NotFound(f"preset {preset_id} not found")
        preset = _preset_dict(row)
        if preset["court_standard"] != game["court_standard"]:
            raise Invalid(
                f"preset court standard {preset['court_standard']!r} does not match game {game['court_standard']!r}"
            )
        calibration = {
            "source": "preset",
            "points": preset["points"],
            "homography": preset["homography"],
            "preset_id": preset_id,
        }
        camera_preset_id = preset_id
    else:
        assert points is not None
        clean = _clean_points(points)
        calibration = {
            "source": "manual",
            "points": clean,
            "homography": compute_homography(clean),
            "preset_id": None,
        }
        camera_preset_id = None
    with conn:
        conn.execute(
            "UPDATE games SET calibration_json = ?, camera_preset_id = ? WHERE id = ?",
            (json.dumps(calibration), camera_preset_id, game_id),
        )
    return get_game(conn, game_id)
