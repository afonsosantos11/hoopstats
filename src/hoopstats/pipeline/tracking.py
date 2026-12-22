import json
import math
import pickle
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

import cv2
import numpy as np

from hoopstats.config import Settings
from hoopstats.errors import Invalid
from hoopstats.games import game_team_ids, get_game
from hoopstats.pipeline import state
from hoopstats.pipeline.detect import Detector, detect_batch
from hoopstats.tracks import TRACK_KINDS

TRACK_FPS = 10.0
MIN_PLAYER_HITS = 5
MIN_BALL_HITS = 3
MAX_PLAYER_MISSES = 10
MAX_BALL_MISSES = 3
PLAYER_MIN_IOU = 0.3
BALL_MAX_CENTER_DIST = 60.0
COLOR_SAMPLE_INTERVAL_S = 0.5
JERSEY_SAMPLE_INTERVAL_S = 2.0
JERSEY_MAX_CROPS = 5
FAR_PLAYER_MIN_MEDIAN_PX = 40.0
REFEREE_MIN_DISTANCE = 35.0
CHECKPOINT_VERSION = 1
CHECKPOINT_INTERVAL_S = 5.0

_MIN_HITS = {"player": MIN_PLAYER_HITS, "ball": MIN_BALL_HITS}
_MAX_MISSES = {"player": MAX_PLAYER_MISSES, "ball": MAX_BALL_MISSES}


@dataclass
class TrackedTrack:
    kind: str
    boxes: list[tuple[float, float, float, float, float]]
    color_samples: list[np.ndarray]
    crops: list[tuple[float, np.ndarray]]
    team_id: int | None = None
    db_track_id: int | None = None


@dataclass
class TrackingResult:
    fps: float
    width: int
    height: int
    frames: int
    tracks: list[TrackedTrack]


@dataclass(frozen=True)
class ArtifactTrack:
    db_track_id: int
    kind: str
    team_id: int | None
    boxes: list[tuple[float, float, float, float, float]]


@dataclass(frozen=True)
class TrackingArtifact:
    fps: float
    width: int
    height: int
    frames: int
    tracks: list[ArtifactTrack]


def artifact_path(settings: Settings, game_id: int) -> Path:
    return state.tracking_artifact_path(settings, game_id)


def checkpoint_path(settings: Settings, game_id: int) -> Path:
    return state.tracking_checkpoint_path(settings, game_id)


def checkpoint_signature(
    path: Path,
    *,
    fps: float,
    width: int,
    height: int,
    model: str | None = None,
    imgsz: int | None = None,
    ball_conf: float | None = None,
    ball_max_center_dist: float | None = None,
    ball_max_misses: int | None = None,
) -> dict:
    stat = path.stat()
    signature = {
        "video_path": str(path),
        "video_mtime_ns": int(stat.st_mtime_ns),
        "video_size": int(stat.st_size),
        "fps": float(fps),
        "width": int(width),
        "height": int(height),
    }
    optional = {
        "model": model,
        "imgsz": imgsz,
        "ball_conf": ball_conf,
        "ball_max_center_dist": ball_max_center_dist,
        "ball_max_misses": ball_max_misses,
    }
    for key, value in optional.items():
        if value is not None:
            signature[key] = value
    return signature


def _valid_checkpoint_state(st) -> bool:
    if not isinstance(st, dict) or st.get("kind") not in ("player", "ball"):
        return False
    boxes = st.get("boxes")
    if not isinstance(boxes, list) or not boxes:
        return False
    for box in boxes:
        if not isinstance(box, tuple) or len(box) != 5:
            return False
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box):
            return False
    if isinstance(st.get("misses"), bool) or not isinstance(st.get("misses"), int):
        return False
    return isinstance(st.get("color_samples"), list) and isinstance(st.get("crops"), list)


def _load_checkpoint(path: Path, *, signature: dict, fps: float, width: int, height: int) -> dict | None:
    # Checkpoints are local trusted files written by _save_checkpoint below; a corrupt or foreign file is ignored.
    if not path.is_file():
        return None
    try:
        with path.open("rb") as fh:
            payload = pickle.load(fh)
    except Exception:
        return None
    try:
        if not isinstance(payload, dict) or payload.get("version") != CHECKPOINT_VERSION:
            return None
        if payload.get("signature") != signature:
            return None
        if (
            payload.get("fps") != float(fps)
            or payload.get("width") != int(width)
            or payload.get("height") != int(height)
        ):
            return None
        frames_done = payload["frames_done"]
        frames_count = payload["frames_count"]
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (frames_done, frames_count)):
            return None
        open_states = payload["open_states"]
        closed = payload["closed"]
        if not isinstance(open_states, dict) or set(open_states) != {"player", "ball"}:
            return None
        if any(not isinstance(open_states[kind], list) for kind in ("player", "ball")):
            return None
        if not isinstance(closed, list):
            return None
        if any(not _valid_checkpoint_state(st) for st in [*open_states["player"], *open_states["ball"], *closed]):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return payload


def _save_checkpoint(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with tmp.open("wb") as fh:
            pickle.dump(payload, fh, protocol=pickle.HIGHEST_PROTOCOL)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _valid_bbox(bbox) -> tuple[float, float, float, float] | None:
    try:
        x0, y0, x1, y1 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    iw = min(ax1, bx1) - max(ax0, bx0)
    ih = min(ay1, by1) - max(ay0, by0)
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union


def _center_dist(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return math.hypot((a[0] + a[2] - b[0] - b[2]) / 2, (a[1] + a[3] - b[1] - b[3]) / 2)


def _sample_player(state_dict: dict, frame: np.ndarray, bbox: tuple[float, float, float, float], t: float) -> None:
    x0, y0, x1, y1 = bbox
    w, h = x1 - x0, y1 - y0
    fh, fw = frame.shape[:2]
    cx0 = max(0, math.floor(x0 + 0.25 * w))
    cx1 = min(fw, math.ceil(x0 + 0.75 * w))
    cy0 = max(0, math.floor(y0 + 0.15 * h))
    cy1 = min(fh, math.ceil(y0 + 0.5 * h))
    if cx1 - cx0 < 4 or cy1 - cy0 < 4:
        return
    crop = frame[cy0:cy1, cx0:cx1]
    if state_dict["last_color_t"] is None or t - state_dict["last_color_t"] >= COLOR_SAMPLE_INTERVAL_S:
        lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(axis=0)
        state_dict["color_samples"].append(lab)
        state_dict["last_color_t"] = t
    if (state_dict["last_crop_t"] is None or t - state_dict["last_crop_t"] >= JERSEY_SAMPLE_INTERVAL_S) and len(
        state_dict["crops"]
    ) < JERSEY_MAX_CROPS:
        state_dict["crops"].append((float(t), crop.copy()))
        state_dict["last_crop_t"] = t


def _new_state(kind: str, t: float, bbox: tuple[float, float, float, float]) -> dict:
    return {
        "kind": kind,
        "boxes": [(float(t), *bbox)],
        "misses": 0,
        "last_color_t": None,
        "last_crop_t": None,
        "color_samples": [],
        "crops": [],
    }


def _batched(frames: Iterable[tuple[int, float, np.ndarray]], size: int):
    it = iter(frames)
    while True:
        chunk = list(islice(it, size))
        if not chunk:
            return
        yield chunk


def track_video(
    frames: Iterable[tuple[int, float, np.ndarray]],
    detector: Detector,
    *,
    fps: float,
    width: int,
    height: int,
    batch_size: int = 1,
    progress: Callable[[int], None] | None = None,
    checkpoint_path: Path | None = None,
    checkpoint_signature: dict | None = None,
    checkpoint_interval_s: float = CHECKPOINT_INTERVAL_S,
    ball_max_center_dist: float = BALL_MAX_CENTER_DIST,
    ball_max_misses: int = MAX_BALL_MISSES,
) -> TrackingResult:
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise Invalid("batch_size must be a positive integer")
    if (
        isinstance(checkpoint_interval_s, bool)
        or not isinstance(checkpoint_interval_s, (int, float))
        or not math.isfinite(checkpoint_interval_s)
        or checkpoint_interval_s < 0
    ):
        raise Invalid("checkpoint_interval_s must be a non-negative finite number")
    if (
        isinstance(ball_max_center_dist, bool)
        or not isinstance(ball_max_center_dist, (int, float))
        or not math.isfinite(ball_max_center_dist)
        or ball_max_center_dist <= 0
    ):
        raise Invalid("ball_max_center_dist must be a positive finite number")
    if isinstance(ball_max_misses, bool) or not isinstance(ball_max_misses, int) or ball_max_misses < 1:
        raise Invalid("ball_max_misses must be a positive integer")
    open_states: dict[str, list[dict]] = {"player": [], "ball": []}
    closed: list[dict] = []
    frames_count = 0
    signature = checkpoint_signature if checkpoint_signature is not None else {}
    if checkpoint_path is not None:
        loaded = _load_checkpoint(checkpoint_path, signature=signature, fps=fps, width=width, height=height)
        if loaded is not None:
            frames_count = loaded["frames_count"]
            open_states = loaded["open_states"]
            closed = loaded["closed"]
            frames = islice(frames, loaded["frames_done"], None)
            if progress is not None and frames_count > 0:
                progress(frames_count)
    last_checkpoint = time.monotonic()
    for chunk in _batched(frames, batch_size):
        detections_batch = detect_batch(detector, [frame for _idx, _t, frame in chunk])
        for (_idx, t, frame), frame_detections in zip(chunk, detections_batch, strict=True):
            frames_count += 1
            t = float(t)
            detections: dict[str, list[tuple[float, float, float, float]]] = {"player": [], "ball": []}
            for det in frame_detections:
                if det.label not in detections:
                    continue
                bbox = _valid_bbox(det.bbox)
                if bbox is not None:
                    detections[det.label].append(bbox)
            for kind in ("player", "ball"):
                kind_states = open_states[kind]
                pairs = []
                for di, bbox in enumerate(detections[kind]):
                    for si, st in enumerate(kind_states):
                        last = st["boxes"][-1][1:]
                        if kind == "player":
                            score = _iou(last, bbox)
                            if score < PLAYER_MIN_IOU:
                                continue
                        else:
                            dist = _center_dist(last, bbox)
                            if dist > ball_max_center_dist:
                                continue
                            score = 1.0 / (1.0 + dist)
                        pairs.append((score, di, si))
                pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
                matched_dets: set[int] = set()
                matched_states: set[int] = set()
                for _score, di, si in pairs:
                    if di in matched_dets or si in matched_states:
                        continue
                    matched_dets.add(di)
                    matched_states.add(si)
                    st = kind_states[si]
                    bbox = detections[kind][di]
                    st["boxes"].append((t, *bbox))
                    st["misses"] = 0
                    if kind == "player":
                        _sample_player(st, frame, bbox, t)
                remaining = []
                for si, st in enumerate(kind_states):
                    if si in matched_states:
                        remaining.append(st)
                        continue
                    st["misses"] += 1
                    max_misses = ball_max_misses if kind == "ball" else _MAX_MISSES[kind]
                    if st["misses"] > max_misses:
                        if len(st["boxes"]) >= _MIN_HITS[kind]:
                            closed.append(st)
                    else:
                        remaining.append(st)
                for di, bbox in enumerate(detections[kind]):
                    if di in matched_dets:
                        continue
                    st = _new_state(kind, t, bbox)
                    if kind == "player":
                        _sample_player(st, frame, bbox, t)
                    remaining.append(st)
                open_states[kind] = remaining
        if progress is not None:
            progress(frames_count)
        if checkpoint_path is not None:
            now = time.monotonic()
            if checkpoint_interval_s == 0 or now - last_checkpoint >= checkpoint_interval_s:
                _save_checkpoint(
                    checkpoint_path,
                    {
                        "version": CHECKPOINT_VERSION,
                        "signature": signature,
                        "fps": float(fps),
                        "width": int(width),
                        "height": int(height),
                        "batch_size": batch_size,
                        "frames_done": frames_count,
                        "frames_count": frames_count,
                        "open_states": open_states,
                        "closed": closed,
                    },
                )
                last_checkpoint = now
    for kind in ("player", "ball"):
        for st in open_states[kind]:
            if len(st["boxes"]) >= _MIN_HITS[kind]:
                closed.append(st)
    if checkpoint_path is not None:
        checkpoint_path.unlink(missing_ok=True)
    result_tracks = [
        TrackedTrack(
            kind=st["kind"],
            boxes=st["boxes"],
            color_samples=st["color_samples"],
            crops=st["crops"],
        )
        for st in closed
    ]
    return TrackingResult(fps=fps, width=width, height=height, frames=frames_count, tracks=result_tracks)


def classify_teams(result: TrackingResult, *, home_team_id: int, away_team_id: int) -> None:
    players = [t for t in result.tracks if t.kind == "player" and t.color_samples]
    if len(players) < 2:
        return
    features = [np.median(np.stack(t.color_samples), axis=0).astype(float) for t in players]
    best = (-1.0, 0, 1)
    for i in range(len(features)):
        for j in range(i + 1, len(features)):
            dist = float(np.sum((features[i] - features[j]) ** 2))
            if dist > best[0]:
                best = (dist, i, j)
    centers = np.stack([features[best[1]], features[best[2]]])
    for _ in range(20):
        labels = [int(np.argmin([np.sum((f - c) ** 2) for c in centers])) for f in features]
        if len(set(labels)) < 2:
            break
        centers = np.stack(
            [np.mean([f for f, lab in zip(features, labels, strict=True) if lab == k], axis=0) for k in (0, 1)]
        )
    if tuple(centers[1]) < tuple(centers[0]):
        centers = centers[::-1]
    for track, feature in zip(players, features, strict=True):
        dists = [float(np.linalg.norm(feature - c)) for c in centers]
        nearest = 0 if dists[0] <= dists[1] else 1
        if min(dists) > REFEREE_MIN_DISTANCE:
            track.kind = "referee"
            track.team_id = None
        else:
            track.team_id = home_team_id if nearest == 0 else away_team_id


def store_tracks(conn, game_id: int, result: TrackingResult) -> None:
    game = get_game(conn, game_id)
    team_ids = game_team_ids(game)
    spans: list[tuple[float, float]] = []
    for track in result.tracks:
        if track.kind not in TRACK_KINDS:
            raise Invalid(f"unknown track kind {track.kind!r}")
        start_s = track.boxes[0][0]
        end_s = float(track.boxes[-1][0] + 1.0 / result.fps)
        if not math.isfinite(start_s) or not math.isfinite(end_s):
            raise Invalid("track bounds must be finite")
        if start_s < 0:
            raise Invalid("start_s must be >= 0")
        if end_s <= start_s:
            raise Invalid("end_s must be greater than start_s")
        if track.team_id is not None and track.team_id not in team_ids:
            raise Invalid(f"team {track.team_id} does not belong to game {game_id}")
        spans.append((start_s, end_s))
    with conn:
        for track, (start_s, end_s) in zip(result.tracks, spans, strict=True):
            cur = conn.execute(
                "INSERT INTO tracks (game_id, kind, team_id) VALUES (?, ?, ?)",
                (game_id, track.kind, track.team_id),
            )
            conn.execute(
                "INSERT INTO track_segments (track_id, start_s, end_s) VALUES (?, ?, ?)",
                (cur.lastrowid, start_s, end_s),
            )
            track.db_track_id = cur.lastrowid


def _write_artifact_file(settings: Settings, game_id: int, artifact: TrackingArtifact) -> Path:
    path = artifact_path(settings, game_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "fps": float(artifact.fps),
        "width": int(artifact.width),
        "height": int(artifact.height),
        "frames": int(artifact.frames),
        "tracks": [
            {
                "db_track_id": t.db_track_id,
                "kind": t.kind,
                "team_id": t.team_id,
                "boxes": [[float(v) for v in box] for box in t.boxes],
            }
            for t in artifact.tracks
        ],
    }
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(json.dumps(payload, allow_nan=False))
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def artifact_from_result(result: TrackingResult) -> TrackingArtifact:
    return TrackingArtifact(
        fps=float(result.fps),
        width=int(result.width),
        height=int(result.height),
        frames=int(result.frames),
        tracks=[
            ArtifactTrack(t.db_track_id, t.kind, t.team_id, list(t.boxes))
            for t in result.tracks
            if t.db_track_id is not None
        ],
    )


def write_artifact(settings: Settings, game_id: int, result: TrackingResult) -> Path:
    return _write_artifact_file(settings, game_id, artifact_from_result(result))


def write_result_artifact(
    conn,
    settings: Settings,
    game_id: int,
    result: TrackingResult,
    *,
    initial: TrackingArtifact | None = None,
) -> TrackingArtifact:
    rows = conn.execute("SELECT id, team_id FROM tracks WHERE game_id = ?", (game_id,)).fetchall()
    current = {row["id"]: row["team_id"] for row in rows}
    artifact = TrackingArtifact(
        fps=float(result.fps),
        width=int(result.width),
        height=int(result.height),
        frames=int(result.frames),
        tracks=[
            ArtifactTrack(t.db_track_id, t.kind, current.get(t.db_track_id, t.team_id), list(t.boxes))
            for t in result.tracks
            if t.db_track_id is not None
        ],
    )
    if initial is None or artifact != initial:
        _write_artifact_file(settings, game_id, artifact)
    return artifact


def update_artifact_teams(settings: Settings, conn, game_id: int, artifact: TrackingArtifact) -> TrackingArtifact:
    rows = conn.execute("SELECT id, team_id FROM tracks WHERE game_id = ?", (game_id,)).fetchall()
    current = {row["id"]: row["team_id"] for row in rows}
    updated = TrackingArtifact(
        fps=artifact.fps,
        width=artifact.width,
        height=artifact.height,
        frames=artifact.frames,
        tracks=[
            ArtifactTrack(t.db_track_id, t.kind, current.get(t.db_track_id, t.team_id), t.boxes)
            for t in artifact.tracks
        ],
    )
    _write_artifact_file(settings, game_id, updated)
    return updated


def load_artifact(settings: Settings, game_id: int) -> TrackingArtifact | None:
    path = artifact_path(settings, game_id)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise Invalid("tracking artifact is corrupt") from exc
    try:
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise ValueError
        fps = raw["fps"]
        width = raw["width"]
        height = raw["height"]
        frames = raw["frames"]
        if (
            isinstance(fps, bool)
            or not isinstance(fps, (int, float))
            or not math.isfinite(fps)
            or fps <= 0
            or any(isinstance(v, bool) or not isinstance(v, int) for v in (width, height, frames))
            or width <= 0
            or height <= 0
            or frames < 0
        ):
            raise ValueError
        artifact_tracks = []
        for item in raw["tracks"]:
            db_track_id = item["db_track_id"]
            kind = item["kind"]
            team_id = item["team_id"]
            if isinstance(db_track_id, bool) or not isinstance(db_track_id, int):
                raise ValueError
            if kind not in TRACK_KINDS:
                raise ValueError
            if team_id is not None and (isinstance(team_id, bool) or not isinstance(team_id, int)):
                raise ValueError
            boxes = []
            for box in item["boxes"]:
                if not isinstance(box, list) or len(box) != 5:
                    raise ValueError
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box):
                    raise ValueError
                values = (float(box[0]), float(box[1]), float(box[2]), float(box[3]), float(box[4]))
                if not all(math.isfinite(v) for v in values):
                    raise ValueError
                boxes.append(values)
            artifact_tracks.append(ArtifactTrack(db_track_id, kind, team_id, boxes))
    except (KeyError, TypeError, ValueError) as exc:
        raise Invalid("tracking artifact is corrupt") from exc
    return TrackingArtifact(fps=fps, width=width, height=height, frames=frames, tracks=artifact_tracks)
