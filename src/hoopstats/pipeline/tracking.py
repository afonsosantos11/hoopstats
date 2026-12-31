import gc
import io
import json
import math
import os
import secrets
import shutil
import sqlite3
import stat
import struct
import threading
import time
from bisect import bisect_left
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from os import stat_result
from pathlib import Path

import cv2
import numpy as np

from hoopstats.config import Settings
from hoopstats.errors import Invalid
from hoopstats.games import game_team_ids, get_game
from hoopstats.pipeline import state
from hoopstats.pipeline.detect import Detector, detect_batch
from hoopstats.tracks import TRACK_KINDS

MIN_PLAYER_HITS = 5
MIN_BALL_HITS = 3
MAX_PLAYER_MISSES = 10
MAX_BALL_MISSES = 3
PLAYER_COLOR_WEIGHT = 1.0
PLAYER_COLOR_SCALE = 25.0
PLAYER_MAX_JUMP_FACTOR = 1.5
BALL_MAX_CENTER_DIST = 60.0
BALL_MAX_CENTER_DIST_REFERENCE_WIDTH = 640.0
BALL_STITCH_MAX_DIST = 20.0
COLOR_SAMPLE_INTERVAL_S = 0.5
STITCH_MAX_GAP_S = 2.0
STITCH_MAX_DIST_FACTOR = 2.0
STITCH_MAX_PRED_DIST_FACTOR = 1.5
STITCH_MAX_COLOR_DIST = 30.0
JERSEY_SAMPLE_INTERVAL_S = 2.0
JERSEY_MAX_CROPS = 5
FAR_PLAYER_MIN_MEDIAN_PX = 40.0
REFEREE_MIN_DISTANCE = 35.0
CHECKPOINT_VERSION = 6
FLAT_CHECKPOINT_VERSION = 5
LEGACY_CHECKPOINT_VERSION = 4
CHECKPOINT_INTERVAL_S = 5.0
OPEN_LOG_MAGIC = b"HSOPEN06"
_OPEN_LOG_HEADER = struct.Struct("<8sQ")

_MIN_HITS = {"player": MIN_PLAYER_HITS, "ball": MIN_BALL_HITS}
_MAX_MISSES = {"player": MAX_PLAYER_MISSES, "ball": MAX_BALL_MISSES}
_FARTHEST_BLOCK = 192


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


@dataclass(frozen=True)
class _ArtifactCacheEntry:
    artifact: TrackingArtifact
    sidecar_path: Path | None
    sidecar_signature: tuple[int, int, int, int] | None


_ARTIFACT_CACHE_MAX_ENTRIES = 8
_ARTIFACT_CACHE_LOCK = threading.Lock()
# Cached artifacts are shared read-only; callers must not mutate tracks or boxes.
_ARTIFACT_CACHE: OrderedDict[tuple[Path, int, int, int, int], _ArtifactCacheEntry] = OrderedDict()
# open state dict identity for v6 delta saves, keyed by checkpoint path; cleared on load/remove.
_CHECKPOINT_CACHE: dict[str, dict[int, tuple[dict, int]]] = {}
# last manifest generation/metadata validated by this process; reuse requires an exact match.
_CHECKPOINT_VALIDATED: dict[str, tuple[str, int, int, int, tuple]] = {}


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
    motion_ball: bool | None = None,
    ball_motion_version: str | None = None,
) -> dict:
    stat = path.stat()
    signature = {
        "video_path": str(path),
        "video_mtime_ns": int(stat.st_mtime_ns),
        "video_size": int(stat.st_size),
        "fps": float(fps),
        "width": int(width),
        "height": int(height),
        "player_assoc": 3,
        "ball_assoc": 1,
    }
    optional = {
        "model": model,
        "imgsz": imgsz,
        "ball_conf": ball_conf,
        "ball_max_center_dist": ball_max_center_dist,
        "ball_max_misses": ball_max_misses,
        "motion_ball": motion_ball,
        "ball_motion_version": ball_motion_version,
    }
    for key, value in optional.items():
        if value is not None:
            signature[key] = value
    return signature


def _checkpoint_arrays_path(path: Path) -> Path:
    return path.with_suffix(".npz")


def _checkpoint_shard_path(path: Path, index: int) -> Path:
    return path.with_name(f"{path.stem}.closed.{index:06d}.npz")


def _checkpoint_shard_paths(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.stem}.closed.*.npz"))


def _checkpoint_open_log_path(path: Path, generation: str) -> Path:
    return path.with_name(f"{path.stem}.open.{generation}.log")


def _checkpoint_open_log_paths(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.stem}.open.*.log"))


def _valid_open_generation(value: object) -> bool:
    return isinstance(value, str) and len(value) == 16 and all(c in "0123456789abcdef" for c in value)


def _checkpoint_temp_paths(path: Path) -> list[Path]:
    arrays_path = _checkpoint_arrays_path(path)
    return [
        path.with_name(f".{path.name}.tmp"),
        arrays_path.with_name(f".{arrays_path.name}.tmp"),
        arrays_path.with_name(f".{arrays_path.name}.bak"),
        *path.parent.glob(f".{path.stem}.closed.*.npz.tmp"),
        *path.parent.glob(f".{path.stem}.open.*.log.tmp"),
    ]


def _checkpoint_cache_key(path: Path) -> str:
    return str(path.resolve(strict=False))


def _forget_checkpoint(path: Path) -> None:
    key = _checkpoint_cache_key(path)
    _CHECKPOINT_CACHE.pop(key, None)
    _CHECKPOINT_VALIDATED.pop(key, None)


def _manifest_states_snapshot(states: dict[int, dict]) -> tuple:
    return tuple(
        sorted(
            (state_id, meta["kind"], meta["boxes"], meta["colors"], meta["crops"]) for state_id, meta in states.items()
        )
    )


def _remember_checkpoint_manifest(path: Path, open_log: dict, open_meta: dict) -> None:
    states: dict[int, dict] = {}
    for kind in ("player", "ball"):
        for meta in open_meta[kind]:
            states[meta["id"]] = {
                "kind": kind,
                "boxes": meta["box_count"],
                "colors": meta["color_count"],
                "crops": meta["crop_count"],
            }
    _CHECKPOINT_VALIDATED[_checkpoint_cache_key(path)] = (
        open_log["generation"],
        open_log["length"],
        open_log["records"],
        open_log["next_id"],
        _manifest_states_snapshot(states),
    )


def _seed_checkpoint_cache(path: Path, states: list[tuple[dict, int]]) -> None:
    key = _checkpoint_cache_key(path)
    previous = _CHECKPOINT_CACHE.get(key, {})
    cache = {id(state_dict): (state_dict, state_id) for state_dict, state_id in states}
    by_id = {state_id: state_dict for state_dict, state_id in states}
    for object_id, (state_obj, state_id) in previous.items():
        if object_id in cache:
            continue
        target = by_id.get(state_id)
        if target is None or state_obj["kind"] != target["kind"]:
            continue
        if (len(state_obj["boxes"]), len(state_obj["color_samples"]), len(state_obj["crops"])) != (
            len(target["boxes"]),
            len(target["color_samples"]),
            len(target["crops"]),
        ):
            continue
        cache[object_id] = (state_obj, state_id)
    _CHECKPOINT_CACHE[key] = cache


def _remove_checkpoint(path: Path) -> None:
    path.unlink(missing_ok=True)
    _checkpoint_arrays_path(path).unlink(missing_ok=True)
    for shard in _checkpoint_shard_paths(path):
        shard.unlink(missing_ok=True)
    for log in _checkpoint_open_log_paths(path):
        log.unlink(missing_ok=True)
    for tmp in _checkpoint_temp_paths(path):
        tmp.unlink(missing_ok=True)
    _forget_checkpoint(path)


def _write_npz(fh, arrays: dict[str, np.ndarray], *, compressed: bool) -> None:
    if compressed:
        np.savez_compressed(fh, **arrays)  # type: ignore[arg-type]
    else:
        np.savez(fh, **arrays)  # type: ignore[arg-type]


def _write_shard_file(shard_path: Path, arrays: dict[str, np.ndarray], *, compressed: bool) -> None:
    tmp = shard_path.with_name(f".{shard_path.name}.tmp")
    try:
        with tmp.open("wb") as fh:
            _write_npz(fh, arrays, compressed=compressed)
        tmp.replace(shard_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _write_checkpoint_files(path: Path, meta: dict, arrays: dict[str, np.ndarray], *, compressed: bool) -> None:
    arrays_path = _checkpoint_arrays_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_json = path.with_name(f".{path.name}.tmp")
    tmp_npz = arrays_path.with_name(f".{arrays_path.name}.tmp")
    backup_npz = arrays_path.with_name(f".{arrays_path.name}.bak")
    meta_text = json.dumps(meta, allow_nan=False)
    old_stat = path.stat() if path.exists() else None
    backed_up = False
    try:
        with tmp_npz.open("wb") as fh:
            _write_npz(fh, arrays, compressed=compressed)
        tmp_json.write_text(meta_text)
        if arrays_path.exists():
            shutil.copyfile(arrays_path, backup_npz)
            backed_up = True
        tmp_npz.replace(arrays_path)
        try:
            tmp_json.replace(path)
        except BaseException:
            try:
                new_stat = path.stat()
                committed = path.read_text() == meta_text and (
                    old_stat is None
                    or (new_stat.st_ino, new_stat.st_mtime_ns) != (old_stat.st_ino, old_stat.st_mtime_ns)
                )
            except OSError:
                committed = False
            if not committed:
                if backed_up:
                    os.replace(backup_npz, arrays_path)
                else:
                    arrays_path.unlink(missing_ok=True)
            raise
    except BaseException:
        tmp_json.unlink(missing_ok=True)
        tmp_npz.unlink(missing_ok=True)
        backup_npz.unlink(missing_ok=True)
        raise
    backup_npz.unlink(missing_ok=True)


def _remove_unreferenced_shards(path: Path, shards: list[dict]) -> None:
    referenced = {_checkpoint_shard_path(path, shard["index"]) for shard in shards}
    for shard_path in _checkpoint_shard_paths(path):
        if shard_path in referenced:
            continue
        try:
            shard_path.unlink(missing_ok=True)
        except OSError:
            pass
    for tmp in _checkpoint_temp_paths(path):
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _remove_unreferenced_open_logs(path: Path, keep_generation: str | None) -> None:
    keep = _checkpoint_open_log_path(path, keep_generation) if keep_generation is not None else None
    for log_path in _checkpoint_open_log_paths(path):
        if log_path == keep:
            continue
        try:
            log_path.unlink(missing_ok=True)
        except OSError:
            pass


def _save_closed_shards(
    path: Path,
    closed: list[dict],
    new_closed: list[dict],
    shards: list[dict],
    persisted_closed: int,
    *,
    write_shard: Callable[[Path, int, list[dict]], dict],
) -> tuple[list[dict], int]:
    shards = list(shards)
    persisted_closed += len(new_closed)
    if not new_closed:
        return shards, persisted_closed
    next_index = max((shard["index"] for shard in shards), default=-1) + 1
    pending = new_closed
    level = 0
    # Size-tiered compaction: merge adjacent equal-level shards only, keeping total rewrite work O(N log N).
    while shards and shards[-1].get("level", 0) == level:
        left = shards.pop()
        start = sum(int(existing.get("count", 0)) for existing in shards)
        pending = closed[start : start + int(left["count"]) + len(pending)]
        level += 1
    merged = dict(write_shard(path, next_index, pending))
    merged["level"] = level
    shards.append(merged)
    return shards, persisted_closed


def _flatten_checkpoint_states(states: list[dict]) -> tuple[list[dict], dict[str, np.ndarray]]:
    metas: list[dict] = []
    box_rows: list[tuple[float, ...]] = []
    color_rows: list[np.ndarray] = []
    crop_data = bytearray()
    crop_offsets = [0]
    crop_shapes: list[tuple[int, ...]] = []
    for st in states:
        state_boxes = st["boxes"]
        box_rows.extend(state_boxes)
        samples = st["color_samples"]
        color_rows.extend(samples)
        crop_times = []
        state_crop_dtypes: list[str] = []
        custom_crop_dtype = False
        state_crops = st["crops"]
        for t, crop in state_crops:
            crop_times.append(float(t))
            arr = np.asarray(crop)
            if arr.dtype.hasobject:
                raise ValueError
            if arr.dtype != np.uint8:
                custom_crop_dtype = True
            state_crop_dtypes.append(arr.dtype.str)
            crop_data.extend(arr.tobytes(order="C"))
            crop_offsets.append(len(crop_data))
            crop_shapes.append(tuple(int(v) for v in arr.shape))
        state_meta = {
            "kind": st["kind"],
            "misses": st["misses"],
            "last_color_t": st["last_color_t"],
            "last_crop_t": st["last_crop_t"],
            "box_count": len(state_boxes),
            "color_count": len(samples),
            "crop_count": len(state_crops),
            "crop_times": crop_times,
        }
        if custom_crop_dtype:
            state_meta["crop_dtypes"] = state_crop_dtypes
        metas.append(state_meta)
    boxes = np.asarray(box_rows, dtype=np.float64) if box_rows else np.empty((0, 5), dtype=np.float64)
    colors = np.asarray(color_rows, dtype=np.float64) if color_rows else np.empty((0, 3), dtype=np.float64)
    arrays: dict[str, np.ndarray] = {
        "boxes": boxes,
        "colors": colors,
        "crop_data": np.frombuffer(crop_data, dtype=np.uint8) if crop_data else np.empty(0, dtype=np.uint8),
        "crop_offsets": np.asarray(crop_offsets, dtype=np.int64),
        "crop_shapes": (
            np.asarray(crop_shapes, dtype=np.int64).reshape(-1, 3) if crop_shapes else np.empty((0, 3), dtype=np.int64)
        ),
    }
    return metas, arrays


def _load_flat_states(metas: object, npz, *, allow_empty_boxes: bool = False) -> list[dict]:
    if not isinstance(metas, list):
        raise ValueError
    boxes = npz["boxes"]
    colors = npz["colors"]
    crop_data = npz["crop_data"]
    crop_offsets = npz["crop_offsets"]
    crop_shapes = npz["crop_shapes"]
    if not isinstance(boxes, np.ndarray) or boxes.dtype != np.float64 or boxes.ndim != 2 or boxes.shape[1] != 5:
        raise ValueError
    if not isinstance(colors, np.ndarray) or colors.dtype != np.float64 or colors.ndim != 2 or colors.shape[1] != 3:
        raise ValueError
    if not isinstance(crop_data, np.ndarray) or crop_data.dtype != np.uint8 or crop_data.ndim != 1:
        raise ValueError
    if (
        not isinstance(crop_offsets, np.ndarray)
        or crop_offsets.dtype != np.int64
        or crop_offsets.ndim != 1
        or crop_offsets.shape[0] < 1
    ):
        raise ValueError
    if (
        not isinstance(crop_shapes, np.ndarray)
        or crop_shapes.dtype != np.int64
        or crop_shapes.ndim != 2
        or crop_shapes.shape[1] != 3
    ):
        raise ValueError
    if crop_offsets.shape[0] != crop_shapes.shape[0] + 1:
        raise ValueError
    if boxes.size and not np.isfinite(boxes).all():
        raise ValueError
    if colors.size and not np.isfinite(colors).all():
        raise ValueError

    offsets = crop_offsets.tolist()
    shapes = crop_shapes.tolist()
    data_size = crop_data.shape[0]
    if offsets[0] != 0 or offsets[-1] != data_size:
        raise ValueError
    crop_data = np.ascontiguousarray(crop_data)
    blob = memoryview(crop_data)
    all_boxes = list(zip(*boxes.T.tolist(), strict=True)) if boxes.shape[0] else []
    all_colors = list(colors)
    total_boxes = boxes.shape[0]
    total_colors = colors.shape[0]
    total_crops = crop_shapes.shape[0]
    uint8_dtype = np.dtype(np.uint8)
    loaded: list[dict] = []
    box_offset = 0
    color_offset = 0
    crop_index = 0
    for meta in metas:
        if not isinstance(meta, dict):
            raise ValueError
        kind = meta["kind"]
        if kind not in ("player", "ball"):
            raise ValueError
        misses = meta["misses"]
        if type(misses) is not int or misses < 0:
            raise ValueError
        box_count = meta["box_count"]
        if (
            type(box_count) is not int
            or box_count < 0
            or (box_count == 0 and not allow_empty_boxes)
            or box_offset + box_count > total_boxes
        ):
            raise ValueError
        color_count = meta["color_count"]
        if type(color_count) is not int or color_count < 0 or color_offset + color_count > total_colors:
            raise ValueError
        crop_count = meta["crop_count"]
        if type(crop_count) is not int or crop_count < 0 or crop_index + crop_count > total_crops:
            raise ValueError
        crop_times = meta["crop_times"]
        if not isinstance(crop_times, list) or len(crop_times) != crop_count:
            raise ValueError
        last_color_t = meta["last_color_t"]
        last_crop_t = meta["last_crop_t"]
        for value in (last_color_t, last_crop_t):
            if value is not None and (
                (type(value) is not int and type(value) is not float) or not math.isfinite(value)
            ):
                raise ValueError
        raw_dtypes = meta.get("crop_dtypes")
        state_dtypes = None
        if raw_dtypes is not None:
            if not isinstance(raw_dtypes, list) or len(raw_dtypes) != crop_count:
                raise ValueError
            state_dtypes = []
            for name in raw_dtypes:
                if not isinstance(name, str):
                    raise ValueError
                try:
                    dtype = np.dtype(name)
                except (TypeError, ValueError) as exc:
                    raise ValueError from exc
                if dtype.hasobject or dtype.itemsize <= 0:
                    raise ValueError
                state_dtypes.append(dtype)
        state_boxes = all_boxes[box_offset : box_offset + box_count]
        box_offset += box_count
        state_colors = all_colors[color_offset : color_offset + color_count]
        color_offset += color_count
        crops = []
        for local_index, t in enumerate(crop_times):
            if (type(t) is not int and type(t) is not float) or not math.isfinite(t):
                raise ValueError
            start = offsets[crop_index]
            end = offsets[crop_index + 1]
            height, width, channels = shapes[crop_index]
            if start < 0 or end < start or end > data_size or height < 0 or width < 0 or channels != 3:
                raise ValueError
            dtype = uint8_dtype if state_dtypes is None else state_dtypes[local_index]
            count = height * width * channels
            if end - start != count * dtype.itemsize:
                raise ValueError
            crop = np.frombuffer(blob[start:end], dtype=dtype, count=count).reshape((height, width, channels)).copy()
            crops.append((float(t), crop))
            crop_index += 1
        loaded.append(
            {
                "kind": kind,
                "boxes": state_boxes,
                "misses": misses,
                "last_color_t": last_color_t,
                "last_crop_t": last_crop_t,
                "color_samples": state_colors,
                "crops": crops,
            }
        )
    if box_offset != total_boxes or color_offset != total_colors or crop_index != total_crops:
        raise ValueError
    return loaded


def _write_closed_shard(path: Path, index: int, states: list[dict]) -> dict:
    closed_meta, arrays = _flatten_checkpoint_states(states)
    document = json.dumps(
        {"version": FLAT_CHECKPOINT_VERSION, "closed": closed_meta}, allow_nan=False, separators=(",", ":")
    )
    arrays["meta"] = np.array(document.encode())
    _write_shard_file(_checkpoint_shard_path(path, index), arrays, compressed=False)
    return {"index": index, "count": len(states)}


def _load_closed_shard(path: Path, shard: object) -> list[dict]:
    if not isinstance(shard, dict):
        raise ValueError
    index = shard["index"]
    count = shard["count"]
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (index, count)):
        raise ValueError
    with np.load(_checkpoint_shard_path(path, index), allow_pickle=False) as npz:
        raw = npz["meta"]
        if raw.ndim != 0 or raw.dtype.kind != "S":
            raise ValueError
        raw_bytes = raw.item()
        if not isinstance(raw_bytes, bytes):
            raise ValueError
        document = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(document, dict) or document.get("version") != FLAT_CHECKPOINT_VERSION:
            raise ValueError
        closed_meta = document["closed"]
        if not isinstance(closed_meta, list) or len(closed_meta) != count:
            raise ValueError
        return _load_flat_states(closed_meta, npz)


def _checkpoint_state_meta_v4(st: dict, index: int, arrays: dict) -> dict:
    if st["color_samples"]:
        arrays[f"color_{index}"] = np.stack(st["color_samples"])
    crop_times = []
    for crop_index, (t, crop) in enumerate(st["crops"]):
        arrays[f"crop_{index}_{crop_index}"] = crop
        crop_times.append(float(t))
    return {
        "kind": st["kind"],
        "boxes": [[float(v) for v in box] for box in st["boxes"]],
        "misses": st["misses"],
        "last_color_t": st["last_color_t"],
        "last_crop_t": st["last_crop_t"],
        "n_color": len(st["color_samples"]),
        "crop_times": crop_times,
    }


def _load_checkpoint_state_v4(meta: object, index: int, npz) -> dict:
    if not isinstance(meta, dict):
        raise ValueError
    kind = meta["kind"]
    if kind not in ("player", "ball"):
        raise ValueError
    boxes_raw = meta["boxes"]
    if not isinstance(boxes_raw, list) or not boxes_raw:
        raise ValueError
    boxes = []
    for box in boxes_raw:
        if not isinstance(box, list) or len(box) != 5:
            raise ValueError
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in box):
            raise ValueError
        boxes.append(tuple(float(v) for v in box))
    misses = meta["misses"]
    if isinstance(misses, bool) or not isinstance(misses, int) or misses < 0:
        raise ValueError
    n_color = meta["n_color"]
    if isinstance(n_color, bool) or not isinstance(n_color, int) or n_color < 0:
        raise ValueError
    color_samples = []
    if n_color:
        colors = npz[f"color_{index}"]
        if colors.ndim != 2 or colors.shape != (n_color, 3):
            raise ValueError
        color_samples = [np.asarray(row, dtype=float) for row in colors]
    crop_times = meta["crop_times"]
    if not isinstance(crop_times, list):
        raise ValueError
    crops = []
    for crop_index, t in enumerate(crop_times):
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t):
            raise ValueError
        crop = npz[f"crop_{index}_{crop_index}"]
        if crop.ndim != 3 or crop.shape[2] != 3:
            raise ValueError
        crops.append((float(t), crop.copy()))
    last_color_t = meta["last_color_t"]
    last_crop_t = meta["last_crop_t"]
    for value in (last_color_t, last_crop_t):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
        ):
            raise ValueError
    return {
        "kind": kind,
        "boxes": boxes,
        "misses": misses,
        "last_color_t": last_color_t,
        "last_crop_t": last_crop_t,
        "color_samples": color_samples,
        "crops": crops,
    }


def _write_closed_shard_v4(path: Path, index: int, states: list[dict]) -> dict:
    arrays: dict[str, np.ndarray] = {}
    closed_meta = [_checkpoint_state_meta_v4(state, local_index, arrays) for local_index, state in enumerate(states)]
    arrays["meta"] = np.array(json.dumps({"closed": closed_meta}, allow_nan=False))
    _write_shard_file(_checkpoint_shard_path(path, index), arrays, compressed=True)
    return {"index": index, "count": len(states)}


def _load_closed_shard_v4(path: Path, shard: object) -> list[dict]:
    if not isinstance(shard, dict):
        raise ValueError
    index = shard["index"]
    count = shard["count"]
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (index, count)):
        raise ValueError
    with np.load(_checkpoint_shard_path(path, index), allow_pickle=False) as npz:
        raw = npz["meta"]
        if raw.ndim != 0:
            raise ValueError
        closed_meta = json.loads(str(raw.item()))["closed"]
        if not isinstance(closed_meta, list) or len(closed_meta) != count:
            raise ValueError
        return [_load_checkpoint_state_v4(meta, local_index, npz) for local_index, meta in enumerate(closed_meta)]


def _open_state_meta_v6(st: dict, state_id: int) -> dict:
    crop_times = []
    crop_dtypes = []
    custom_crop_dtype = False
    for t, crop in st["crops"]:
        crop_times.append(float(t))
        arr = np.asarray(crop)
        if arr.dtype.hasobject:
            raise ValueError
        if arr.dtype != np.uint8:
            custom_crop_dtype = True
        crop_dtypes.append(arr.dtype.str)
    meta = {
        "id": int(state_id),
        "kind": st["kind"],
        "misses": st["misses"],
        "last_color_t": st["last_color_t"],
        "last_crop_t": st["last_crop_t"],
        "box_count": len(st["boxes"]),
        "color_count": len(st["color_samples"]),
        "crop_count": len(st["crops"]),
        "crop_times": crop_times,
    }
    if custom_crop_dtype:
        meta["crop_dtypes"] = crop_dtypes
    return meta


def _validate_v6_state_meta(meta: object, kind: str, next_id: int) -> dict:
    if not isinstance(meta, dict):
        raise ValueError
    state_id = meta["id"]
    if type(state_id) is not int or state_id <= 0 or state_id >= next_id:
        raise ValueError
    if meta["kind"] != kind:
        raise ValueError
    misses = meta["misses"]
    if type(misses) is not int or misses < 0:
        raise ValueError
    box_count = meta["box_count"]
    if type(box_count) is not int or box_count <= 0:
        raise ValueError
    color_count = meta["color_count"]
    if type(color_count) is not int or color_count < 0:
        raise ValueError
    crop_count = meta["crop_count"]
    if type(crop_count) is not int or crop_count < 0:
        raise ValueError
    crop_times = meta["crop_times"]
    if not isinstance(crop_times, list) or len(crop_times) != crop_count:
        raise ValueError
    for value in crop_times:
        if (type(value) is not int and type(value) is not float) or not math.isfinite(value):
            raise ValueError
    last_color_t = meta["last_color_t"]
    last_crop_t = meta["last_crop_t"]
    for value in (last_color_t, last_crop_t):
        if value is not None and ((type(value) is not int and type(value) is not float) or not math.isfinite(value)):
            raise ValueError
    raw_dtypes = meta.get("crop_dtypes")
    state_dtypes = None
    if raw_dtypes is not None:
        if not isinstance(raw_dtypes, list) or len(raw_dtypes) != crop_count:
            raise ValueError
        state_dtypes = []
        for name in raw_dtypes:
            if not isinstance(name, str):
                raise ValueError
            try:
                dtype = np.dtype(name)
            except (TypeError, ValueError) as exc:
                raise ValueError from exc
            if dtype.hasobject or dtype.itemsize <= 0:
                raise ValueError
            state_dtypes.append(dtype)
    return {
        "id": state_id,
        "misses": misses,
        "last_color_t": last_color_t,
        "last_crop_t": last_crop_t,
        "box_count": box_count,
        "color_count": color_count,
        "crop_count": crop_count,
        "crop_times": crop_times,
        "crop_dtypes": state_dtypes,
    }


def _encode_open_delta(entries: list[tuple[int, dict]]) -> bytes:
    metas, arrays = _flatten_checkpoint_states([st for _sid, st in entries])
    for meta, (state_id, _st) in zip(metas, entries, strict=True):
        meta["id"] = state_id
    arrays["meta"] = np.array(
        json.dumps({"version": 1, "states": metas}, allow_nan=False, separators=(",", ":")).encode()
    )
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)  # type: ignore[arg-type]
    payload = buffer.getvalue()
    return _OPEN_LOG_HEADER.pack(OPEN_LOG_MAGIC, len(payload)) + payload


def _read_open_log_manifest(path: Path, payload: dict) -> dict | None:
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict) or raw.get("version") != CHECKPOINT_VERSION:
            return None
        if raw.get("signature") != payload["signature"]:
            return None
        if (
            raw.get("fps") != float(payload["fps"])
            or raw.get("width") != int(payload["width"])
            or raw.get("height") != int(payload["height"])
        ):
            return None
        log = raw["open_log"]
        if not isinstance(log, dict):
            return None
        generation = log["generation"]
        length = log["length"]
        records = log["records"]
        next_id = log["next_id"]
        if not _valid_open_generation(generation):
            return None
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (length, records)):
            return None
        if isinstance(next_id, bool) or not isinstance(next_id, int) or next_id < 1:
            return None
        if (records == 0) != (length == 0):
            return None
        open_meta = raw["open_states"]
        if not isinstance(open_meta, dict) or set(open_meta) != {"player", "ball"}:
            return None
        states: dict[int, dict] = {}
        for kind in ("player", "ball"):
            entries = open_meta[kind]
            if not isinstance(entries, list):
                return None
            for meta in entries:
                if not isinstance(meta, dict) or meta.get("kind") != kind:
                    return None
                state_id = meta["id"]
                if isinstance(state_id, bool) or not isinstance(state_id, int) or state_id <= 0:
                    return None
                if state_id >= next_id or state_id in states:
                    return None
                counts = (meta["box_count"], meta["color_count"], meta["crop_count"])
                if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in counts):
                    return None
                states[state_id] = {
                    "kind": kind,
                    "boxes": counts[0],
                    "colors": counts[1],
                    "crops": counts[2],
                }
        log_path = _checkpoint_open_log_path(path, generation)
        if not log_path.is_file() or log_path.stat().st_size < length:
            return None
        validated = _CHECKPOINT_VALIDATED.get(_checkpoint_cache_key(path))
        if validated != (generation, length, records, next_id, _manifest_states_snapshot(states)):
            return None
        return {
            "generation": generation,
            "length": length,
            "records": records,
            "next_id": next_id,
            "states": states,
        }
    except Exception:
        return None


def _write_open_log_base(log_path: Path, data: bytes) -> None:
    tmp = log_path.with_name(f".{log_path.name}.tmp")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
        tmp.replace(log_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _append_open_log(log_path: Path, committed_length: int, data: bytes) -> None:
    with log_path.open("r+b") as fh:
        fh.truncate(committed_length)
        fh.seek(committed_length)
        fh.write(data)


def _load_open_states_v6(
    path: Path, open_meta: dict, open_log: object
) -> tuple[dict[str, list[dict]], list[tuple[dict, int]]]:
    if not isinstance(open_log, dict) or set(open_log) != {"generation", "length", "records", "next_id"}:
        raise ValueError
    generation = open_log["generation"]
    length = open_log["length"]
    records = open_log["records"]
    next_id = open_log["next_id"]
    if not _valid_open_generation(generation):
        raise ValueError
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (length, records)):
        raise ValueError
    if isinstance(next_id, bool) or not isinstance(next_id, int) or next_id < 1:
        raise ValueError
    if (records == 0) != (length == 0):
        raise ValueError
    log_path = _checkpoint_open_log_path(path, generation)
    if not log_path.is_file():
        raise ValueError
    with log_path.open("rb") as fh:
        data = fh.read(length)
    if len(data) != length:
        raise ValueError
    accum: dict[int, dict] = {}
    offset = 0
    record_count = 0
    header_size = _OPEN_LOG_HEADER.size
    while offset < length:
        if offset + header_size > length:
            raise ValueError
        magic, payload_length = _OPEN_LOG_HEADER.unpack_from(data, offset)
        if magic != OPEN_LOG_MAGIC or payload_length == 0:
            raise ValueError
        start = offset + header_size
        end = start + payload_length
        if end > length:
            raise ValueError
        with np.load(io.BytesIO(data[start:end]), allow_pickle=False) as npz:
            raw = npz["meta"]
            if raw.ndim != 0 or raw.dtype.kind != "S":
                raise ValueError
            raw_bytes = raw.item()
            if not isinstance(raw_bytes, bytes):
                raise ValueError
            document = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(document, dict) or document.get("version") != 1:
                raise ValueError
            entries = document["states"]
            if not isinstance(entries, list) or not entries:
                raise ValueError
            entry_ids = []
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError
                state_id = entry["id"]
                if type(state_id) is not int or state_id <= 0 or state_id >= next_id:
                    raise ValueError
                entry_ids.append(state_id)
            if len(set(entry_ids)) != len(entry_ids):
                raise ValueError
            loaded_delta = _load_flat_states(entries, npz, allow_empty_boxes=True)
        for state_id, delta in zip(entry_ids, loaded_delta, strict=True):
            kind = delta["kind"]
            target = accum.get(state_id)
            if target is None:
                target = {"kind": kind, "boxes": [], "color_samples": [], "crops": []}
                accum[state_id] = target
            elif target["kind"] != kind:
                raise ValueError
            target["boxes"].extend(delta["boxes"])
            target["color_samples"].extend(delta["color_samples"])
            target["crops"].extend(delta["crops"])
        offset = end
        record_count += 1
    if record_count != records:
        raise ValueError
    open_states: dict[str, list[dict]] = {"player": [], "ball": []}
    state_pairs: list[tuple[dict, int]] = []
    seen_ids = set()
    uint8_dtype = np.dtype(np.uint8)
    for kind in ("player", "ball"):
        for meta in open_meta[kind]:
            fields = _validate_v6_state_meta(meta, kind, next_id)
            state_id = fields["id"]
            if state_id in seen_ids:
                raise ValueError
            seen_ids.add(state_id)
            accumulated = accum.get(state_id)
            if accumulated is None or accumulated["kind"] != kind:
                raise ValueError
            boxes = accumulated["boxes"]
            colors = accumulated["color_samples"]
            crops = accumulated["crops"]
            if (
                len(boxes) != fields["box_count"]
                or len(colors) != fields["color_count"]
                or len(crops) != fields["crop_count"]
            ):
                raise ValueError
            crop_times = fields["crop_times"]
            if [t for t, _crop in crops] != crop_times:
                raise ValueError
            state_dtypes = fields["crop_dtypes"]
            for crop_index, (_t, crop) in enumerate(crops):
                expected = state_dtypes[crop_index] if state_dtypes is not None else uint8_dtype
                if crop.dtype != expected:
                    raise ValueError
            state_dict = {
                "kind": kind,
                "boxes": boxes,
                "misses": fields["misses"],
                "last_color_t": fields["last_color_t"],
                "last_crop_t": fields["last_crop_t"],
                "color_samples": colors,
                "crops": crops,
            }
            open_states[kind].append(state_dict)
            state_pairs.append((state_dict, state_id))
    return open_states, state_pairs


def _load_checkpoint_files(
    path: Path, arrays_path: Path, *, signature: dict, fps: float, width: int, height: int
) -> dict | None:
    try:
        payload = json.loads(path.read_text())
        if not isinstance(payload, dict):
            return None
        version = payload.get("version")
        if isinstance(version, bool) or not isinstance(version, int):
            return None
        if version not in (CHECKPOINT_VERSION, FLAT_CHECKPOINT_VERSION, LEGACY_CHECKPOINT_VERSION):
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
        open_meta = payload["open_states"]
        closed_shards = payload["closed_shards"]
        closed_count = payload["closed_count"]
        if not isinstance(open_meta, dict) or set(open_meta) != {"player", "ball"}:
            return None
        if any(not isinstance(open_meta[kind], list) for kind in ("player", "ball")):
            return None
        if not isinstance(closed_shards, list):
            return None
        if isinstance(closed_count, bool) or not isinstance(closed_count, int) or closed_count < 0:
            return None
        state_pairs: list[tuple[dict, int]] = []
        if version == CHECKPOINT_VERSION:
            open_states, state_pairs = _load_open_states_v6(path, open_meta, payload["open_log"])
        elif version == FLAT_CHECKPOINT_VERSION:
            if not arrays_path.is_file():
                return None
            with np.load(arrays_path, allow_pickle=False) as npz:
                loaded_open = _load_flat_states(open_meta["player"] + open_meta["ball"], npz)
            split = len(open_meta["player"])
            open_states = {
                "player": loaded_open[:split],
                "ball": loaded_open[split:],
            }
        else:
            if not arrays_path.is_file():
                return None
            open_states = {"player": [], "ball": []}
            index = 0
            with np.load(arrays_path, allow_pickle=False) as npz:
                for kind in ("player", "ball"):
                    for meta in open_meta[kind]:
                        open_states[kind].append(_load_checkpoint_state_v4(meta, index, npz))
                        index += 1
        closed = []
        shard_indexes = set()
        for shard in closed_shards:
            if not isinstance(shard, dict) or shard.get("index") in shard_indexes:
                raise ValueError
            shard_indexes.add(shard["index"])
            if version in (CHECKPOINT_VERSION, FLAT_CHECKPOINT_VERSION):
                closed.extend(_load_closed_shard(path, shard))
            else:
                closed.extend(_load_closed_shard_v4(path, shard))
        if len(closed) != closed_count:
            return None
    except Exception:
        return None
    payload["open_states"] = open_states
    payload["closed"] = closed
    if version == CHECKPOINT_VERSION:
        _seed_checkpoint_cache(path, state_pairs)
        _remember_checkpoint_manifest(path, payload["open_log"], open_meta)
    else:
        _forget_checkpoint(path)
    return payload


def _load_checkpoint(path: Path, *, signature: dict, fps: float, width: int, height: int) -> dict | None:
    if not path.is_file():
        _forget_checkpoint(path)
        return None
    arrays_path = _checkpoint_arrays_path(path)
    # Loading builds many long-lived containers; pausing cyclic GC avoids repeated heap scans.
    gc_enabled = gc.isenabled()
    if gc_enabled:
        gc.disable()
    try:
        loaded = _load_checkpoint_files(path, arrays_path, signature=signature, fps=fps, width=width, height=height)
    finally:
        if gc_enabled:
            gc.enable()
    if loaded is None:
        _forget_checkpoint(path)
    return loaded


def _save_checkpoint(
    path: Path,
    payload: dict,
    *,
    closed_shards: list[dict],
    persisted_closed: int,
    version: int = CHECKPOINT_VERSION,
) -> tuple[list[dict], int]:
    if version == LEGACY_CHECKPOINT_VERSION:
        return _save_checkpoint_v4(path, payload, closed_shards=closed_shards, persisted_closed=persisted_closed)
    if version == FLAT_CHECKPOINT_VERSION:
        return _save_checkpoint_v5(path, payload, closed_shards=closed_shards, persisted_closed=persisted_closed)
    if version != CHECKPOINT_VERSION:
        raise ValueError
    closed = payload["closed"]
    new_closed = closed[persisted_closed:]
    shards, persisted_closed = _save_closed_shards(
        path, closed, new_closed, closed_shards, persisted_closed, write_shard=_write_closed_shard
    )
    previous = _read_open_log_manifest(path, payload)
    cache_key = _checkpoint_cache_key(path)
    cache = _CHECKPOINT_CACHE.get(cache_key, {})
    if previous is None:
        generation = secrets.token_hex(8)
        committed_length = 0
        records = 0
        next_id = 1
        previous_states: dict[int, dict] = {}
    else:
        generation = previous["generation"]
        committed_length = previous["length"]
        records = previous["records"]
        next_id = previous["next_id"]
        previous_states = previous["states"]
    open_meta: dict[str, list[dict]] = {"player": [], "ball": []}
    delta_entries: list[tuple[int, dict]] = []
    state_pairs: list[tuple[dict, int]] = []
    seen_ids: set[int] = set()
    for kind in ("player", "ball"):
        for st in payload["open_states"][kind]:
            state_id = None
            previous_counts = (0, 0, 0)
            cached = cache.get(id(st))
            if cached is not None and cached[0] is st and cached[1] in previous_states and cached[1] not in seen_ids:
                candidate = cached[1]
                previous_meta = previous_states[candidate]
                counts = (previous_meta["boxes"], previous_meta["colors"], previous_meta["crops"])
                if (
                    previous_meta["kind"] == st["kind"]
                    and counts[0] <= len(st["boxes"])
                    and counts[1] <= len(st["color_samples"])
                    and counts[2] <= len(st["crops"])
                ):
                    state_id = candidate
                    previous_counts = counts
            if state_id is None:
                state_id = next_id
                next_id += 1
            seen_ids.add(state_id)
            new_boxes = st["boxes"][previous_counts[0] :]
            new_colors = st["color_samples"][previous_counts[1] :]
            new_crops = st["crops"][previous_counts[2] :]
            if new_boxes or new_colors or new_crops:
                delta_entries.append(
                    (
                        state_id,
                        {
                            **st,
                            "boxes": new_boxes,
                            "color_samples": new_colors,
                            "crops": new_crops,
                        },
                    )
                )
            open_meta[kind].append(_open_state_meta_v6(st, state_id))
            state_pairs.append((st, state_id))
    record = _encode_open_delta(delta_entries) if delta_entries else b""
    new_log_path = None
    if previous is None:
        new_log_path = _checkpoint_open_log_path(path, generation)
        new_length = len(record)
        new_records = 1 if record else 0
    elif record:
        _append_open_log(_checkpoint_open_log_path(path, generation), committed_length, record)
        new_length = committed_length + len(record)
        new_records = records + 1
    else:
        new_length = committed_length
        new_records = records
    meta = {
        "version": CHECKPOINT_VERSION,
        "signature": payload["signature"],
        "fps": payload["fps"],
        "width": payload["width"],
        "height": payload["height"],
        "batch_size": payload["batch_size"],
        "frames_done": payload["frames_done"],
        "frames_count": payload["frames_count"],
        "open_states": open_meta,
        "open_log": {
            "generation": generation,
            "length": new_length,
            "records": new_records,
            "next_id": next_id,
        },
        "closed_shards": shards,
        "closed_count": persisted_closed,
    }
    meta_text = json.dumps(meta, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_json = path.with_name(f".{path.name}.tmp")
    manifest_committed = False
    try:
        if new_log_path is not None:
            _write_open_log_base(new_log_path, record)
        tmp_json.write_text(meta_text)
        try:
            tmp_json.replace(path)
        except BaseException:
            try:
                manifest_committed = path.is_file() and path.read_text() == meta_text
            except OSError:
                manifest_committed = False
            raise
    except BaseException:
        if new_log_path is not None and not manifest_committed:
            new_log_path.unlink(missing_ok=True)
        tmp_json.unlink(missing_ok=True)
        raise
    _remove_unreferenced_shards(path, shards)
    _remove_unreferenced_open_logs(path, generation)
    _checkpoint_arrays_path(path).unlink(missing_ok=True)
    _seed_checkpoint_cache(path, state_pairs)
    _remember_checkpoint_manifest(path, meta["open_log"], open_meta)
    return shards, persisted_closed


def _save_checkpoint_v5(
    path: Path,
    payload: dict,
    *,
    closed_shards: list[dict],
    persisted_closed: int,
) -> tuple[list[dict], int]:
    closed = payload["closed"]
    new_closed = closed[persisted_closed:]
    shards, persisted_closed = _save_closed_shards(
        path, closed, new_closed, closed_shards, persisted_closed, write_shard=_write_closed_shard
    )
    flat_states = [st for kind in ("player", "ball") for st in payload["open_states"][kind]]
    state_metas, arrays = _flatten_checkpoint_states(flat_states)
    split = len(payload["open_states"]["player"])
    open_meta = {"player": state_metas[:split], "ball": state_metas[split:]}
    meta = {
        "version": FLAT_CHECKPOINT_VERSION,
        "signature": payload["signature"],
        "fps": payload["fps"],
        "width": payload["width"],
        "height": payload["height"],
        "batch_size": payload["batch_size"],
        "frames_done": payload["frames_done"],
        "frames_count": payload["frames_count"],
        "open_states": open_meta,
        "closed_shards": shards,
        "closed_count": persisted_closed,
    }
    _write_checkpoint_files(path, meta, arrays, compressed=False)
    _remove_unreferenced_shards(path, shards)
    _remove_unreferenced_open_logs(path, None)
    _forget_checkpoint(path)
    return shards, persisted_closed


def _save_checkpoint_v4(
    path: Path,
    payload: dict,
    *,
    closed_shards: list[dict],
    persisted_closed: int,
) -> tuple[list[dict], int]:
    closed = payload["closed"]
    new_closed = closed[persisted_closed:]
    shards, persisted_closed = _save_closed_shards(
        path, closed, new_closed, closed_shards, persisted_closed, write_shard=_write_closed_shard_v4
    )
    arrays: dict[str, np.ndarray] = {}
    open_meta: dict[str, list[dict]] = {"player": [], "ball": []}
    index = 0
    for kind in ("player", "ball"):
        for st in payload["open_states"][kind]:
            open_meta[kind].append(_checkpoint_state_meta_v4(st, index, arrays))
            index += 1
    meta = {
        "version": LEGACY_CHECKPOINT_VERSION,
        "signature": payload["signature"],
        "fps": payload["fps"],
        "width": payload["width"],
        "height": payload["height"],
        "batch_size": payload["batch_size"],
        "frames_done": payload["frames_done"],
        "frames_count": payload["frames_count"],
        "open_states": open_meta,
        "closed_shards": shards,
        "closed_count": persisted_closed,
    }
    _write_checkpoint_files(path, meta, arrays, compressed=True)
    _remove_unreferenced_shards(path, shards)
    _remove_unreferenced_open_logs(path, None)
    _forget_checkpoint(path)
    return shards, persisted_closed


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


def _torso_crop(frame: np.ndarray, bbox: tuple[float, float, float, float]) -> np.ndarray | None:
    x0, y0, x1, y1 = bbox
    w, h = x1 - x0, y1 - y0
    fh, fw = frame.shape[:2]
    cx0 = max(0, math.floor(x0 + 0.25 * w))
    cx1 = min(fw, math.ceil(x0 + 0.75 * w))
    cy0 = max(0, math.floor(y0 + 0.15 * h))
    cy1 = min(fh, math.ceil(y0 + 0.5 * h))
    if cx1 - cx0 < 4 or cy1 - cy0 < 4:
        return None
    return frame[cy0:cy1, cx0:cx1]


def _lab_mean(crop: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    if lab.dtype != np.uint8:
        return lab.reshape(-1, 3).mean(axis=0)
    area = lab.shape[0] * lab.shape[1]
    # cv2.mean scales by 1/area; recover the exact integer sum before dividing.
    return np.rint(np.asarray(cv2.mean(lab)[:3], dtype=np.float64) * area) / area


def _predicted_center(boxes: list[tuple[float, float, float, float, float]], t: float) -> tuple[float, float]:
    last = boxes[-1]
    lx, ly = (last[1] + last[3]) / 2, (last[2] + last[4]) / 2
    if len(boxes) < 2:
        return lx, ly
    prev = boxes[-2]
    dt = last[0] - prev[0]
    if dt <= 0:
        return lx, ly
    px, py = (prev[1] + prev[3]) / 2, (prev[2] + prev[4]) / 2
    gap = t - last[0]
    return lx + (lx - px) / dt * gap, ly + (ly - py) / dt * gap


def _predicted_box(
    boxes: list[tuple[float, float, float, float, float]], t: float
) -> tuple[float, float, float, float] | None:
    if len(boxes) < 2:
        return None
    last = boxes[-1]
    # Smooth velocity across a few recent observations so a single jittery or merged box does not zero it out.
    prev = boxes[-min(len(boxes), 4)]
    dt = last[0] - prev[0]
    gap = t - last[0]
    if dt <= 0 or gap <= 0 or gap > 0.5:
        return None
    lx0, ly0, lx1, ly1 = last[1:]
    px0, py0, px1, py1 = prev[1:]
    dx = ((lx0 + lx1) - (px0 + px1)) * 0.5 / dt * gap
    dy = ((ly0 + ly1) - (py0 + py1)) * 0.5 / dt * gap
    w, h = lx1 - lx0, ly1 - ly0
    # Bound each axis by its own box dimension so a tall box cannot slide sideways by its height.
    dx = min(max(dx, -w), w)
    dy = min(max(dy, -h), h)
    return (lx0 + dx, ly0 + dy, lx1 + dx, ly1 + dy)


_MISSING = object()


def _player_score(
    state_dict: dict,
    last_box: tuple[float, float, float, float],
    bbox: tuple[float, float, float, float],
    feature: np.ndarray | None,
    t: float | None = None,
    *,
    predicted_box: tuple[float, float, float, float] | None | object = _MISSING,
) -> float | None:
    """Score a player detection against a live track.

    Uses the smoothed, per-axis-clamped ``_predicted_box`` (handling gaps up to 0.5 s)
    for centre distance and keeps IoU against the last box so gap prediction cannot
    inflate overlap scores. The jump gate still measures against both last and predicted
    centres at ``1.5 * box height``.
    """
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    last_cx, last_cy = (last_box[0] + last_box[2]) / 2, (last_box[1] + last_box[3]) / 2
    dist = math.hypot(cx - last_cx, cy - last_cy)
    if predicted_box is _MISSING:
        predicted = _predicted_box(state_dict["boxes"], t) if t is not None else None
    elif isinstance(predicted_box, tuple):
        predicted = predicted_box
    else:
        predicted = None
    if predicted is not None:
        px, py = (predicted[0] + predicted[2]) / 2, (predicted[1] + predicted[3]) / 2
        dist = min(dist, math.hypot(cx - px, cy - py))
    height = max(last_box[3] - last_box[1], bbox[3] - bbox[1], 8.0)
    if dist > PLAYER_MAX_JUMP_FACTOR * height:
        return None
    score = 0.5 * _iou(last_box, bbox) + 1.0 / (1.0 + 2.0 * dist / height)
    if feature is not None and state_dict["color_samples"]:
        last = state_dict["color_samples"][-1]
        dx = float(feature[0]) - float(last[0])
        dy = float(feature[1]) - float(last[1])
        dz = float(feature[2]) - float(last[2])
        distance = math.sqrt(dx * dx + dy * dy + dz * dz)
        score += PLAYER_COLOR_WEIGHT / (1.0 + distance / PLAYER_COLOR_SCALE)
    return score


def _sample_player(
    state_dict: dict,
    frame: np.ndarray,
    bbox: tuple[float, float, float, float],
    t: float,
    *,
    crop: np.ndarray | None | object = _MISSING,
    feature: np.ndarray | None | object = _MISSING,
) -> None:
    if crop is _MISSING:
        crop = _torso_crop(frame, bbox)
    if crop is None:
        return
    assert isinstance(crop, np.ndarray)
    if state_dict["last_color_t"] is None or t - state_dict["last_color_t"] >= COLOR_SAMPLE_INTERVAL_S:
        state_dict["color_samples"].append(_lab_mean(crop) if feature is _MISSING else feature)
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


def _track_median_color(track: TrackedTrack) -> np.ndarray | None:
    if not track.color_samples:
        return None
    return np.median(np.stack(track.color_samples), axis=0).astype(float)


def _merge_stitched_tracks(
    group: list[TrackedTrack],
    next_of: dict[int, int],
    prev_of: dict[int, int],
    *,
    max_crops: int | None = None,
) -> list[TrackedTrack]:
    merged: list[TrackedTrack] = []
    seen: set[int] = set()
    for i in range(len(group)):
        if i in prev_of:
            continue
        chain: list[TrackedTrack] = []
        cur: int | None = i
        while cur is not None and cur not in seen:
            seen.add(cur)
            chain.append(group[cur])
            cur = next_of.get(cur)
        if len(chain) == 1:
            merged.append(chain[0])
            continue
        boxes: list[tuple[float, float, float, float, float]] = []
        color_samples: list[np.ndarray] = []
        crops: list[tuple[float, np.ndarray]] = []
        for track in chain:
            boxes.extend(track.boxes)
            color_samples.extend(track.color_samples)
            crops.extend(track.crops)
        crops.sort(key=lambda crop: crop[0])
        if max_crops is not None and len(crops) > max_crops:
            if max_crops <= 1:
                crops = crops[:max_crops]
            else:
                step = (len(crops) - 1) / (max_crops - 1)
                crops = [crops[round(i * step)] for i in range(max_crops)]
        merged.append(
            TrackedTrack(
                kind=chain[0].kind,
                boxes=sorted(boxes, key=lambda box: box[0]),
                color_samples=color_samples,
                crops=crops,
            )
        )
    return merged


def _stitch_player_tracks(tracks: list[TrackedTrack]) -> list[TrackedTrack]:
    players = [t for t in tracks if t.kind == "player" and t.boxes]
    if len(players) < 2:
        return tracks
    others = [t for t in tracks if t.kind != "player" or not t.boxes]
    colors = {id(t): _track_median_color(t) for t in players}
    ends = sorted(range(len(players)), key=lambda i: players[i].boxes[-1][0])
    end_times = [players[i].boxes[-1][0] for i in ends]
    candidates: list[tuple[float, float, float, int, int]] = []
    for si, later in enumerate(players):
        b0 = later.boxes[0]
        t_start = b0[0]
        hb = b0[4] - b0[2]
        cb = colors[id(later)]
        lo = bisect_left(end_times, t_start - STITCH_MAX_GAP_S)
        hi = bisect_left(end_times, t_start)
        for epos in range(lo, hi):
            ei = ends[epos]
            earlier = players[ei]
            if earlier is later:
                continue
            gap = t_start - earlier.boxes[-1][0]
            if gap <= 0 or gap > STITCH_MAX_GAP_S:
                continue
            ca = colors[id(earlier)]
            color_dist = 0.0
            if ca is not None and cb is not None:
                color_dist = float(np.linalg.norm(ca - cb))
                if color_dist > STITCH_MAX_COLOR_DIST:
                    continue
            a_last = earlier.boxes[-1][1:]
            b_first = b0[1:]
            dist = math.hypot(
                (a_last[0] + a_last[2]) / 2 - (b_first[0] + b_first[2]) / 2,
                (a_last[1] + a_last[3]) / 2 - (b_first[1] + b_first[3]) / 2,
            )
            height = max(a_last[3] - a_last[1], hb, 8.0)
            if dist > STITCH_MAX_DIST_FACTOR * height:
                continue
            predicted_x, predicted_y = _predicted_center(earlier.boxes, t_start)
            pred_dist = math.hypot(
                (b_first[0] + b_first[2]) / 2 - predicted_x,
                (b_first[1] + b_first[3]) / 2 - predicted_y,
            )
            if pred_dist > STITCH_MAX_PRED_DIST_FACTOR * height:
                continue
            candidates.append((gap, dist / height, color_dist, ei, si))
    candidates.sort()
    next_of: dict[int, int] = {}
    prev_of: dict[int, int] = {}
    for _gap, _nd, _cd, ei, si in candidates:
        if ei in next_of or si in prev_of:
            continue
        next_of[ei] = si
        prev_of[si] = ei
    merged = _merge_stitched_tracks(players, next_of, prev_of, max_crops=JERSEY_MAX_CROPS)
    return others + merged


def _stitch_ball_tracks(tracks: list[TrackedTrack], *, fps: float, width: int) -> list[TrackedTrack]:
    balls = [t for t in tracks if t.kind == "ball" and t.boxes]
    if len(balls) < 2:
        return tracks
    others = [t for t in tracks if t.kind != "ball" or not t.boxes]
    max_gap = STITCH_MAX_GAP_S
    # Keep stitching independent of HOOPSTATS_BALL_MAX_MISSES so lowering the live miss
    # tolerance still splits short-gap tracks instead of re-merging them.
    min_gap = (MAX_BALL_MISSES + 1) / fps
    gate = BALL_STITCH_MAX_DIST * width / BALL_MAX_CENTER_DIST_REFERENCE_WIDTH
    ends = sorted(range(len(balls)), key=lambda i: balls[i].boxes[-1][0])
    end_times = [balls[i].boxes[-1][0] for i in ends]
    candidates: list[tuple[float, float, int, int]] = []
    for li, later in enumerate(balls):
        b0 = later.boxes[0]
        t_start = b0[0]
        lo = bisect_left(end_times, t_start - max_gap)
        hi = bisect_left(end_times, t_start)
        for epos in range(lo, hi):
            ei = ends[epos]
            earlier = balls[ei]
            if earlier is later:
                continue
            gap = t_start - earlier.boxes[-1][0]
            if gap <= min_gap or gap > max_gap:
                continue
            predicted_x, predicted_y = _predicted_center(earlier.boxes, t_start)
            cx, cy = (b0[1] + b0[3]) / 2, (b0[2] + b0[4]) / 2
            dist = math.hypot(cx - predicted_x, cy - predicted_y)
            if dist > gate:
                continue
            candidates.append((gap, dist, ei, li))
    candidates.sort()
    next_of: dict[int, int] = {}
    prev_of: dict[int, int] = {}
    for _gap, _dist, ei, li in candidates:
        if ei in next_of or li in prev_of:
            continue
        next_of[ei] = li
        prev_of[li] = ei
    merged = _merge_stitched_tracks(balls, next_of, prev_of)
    return others + merged


def track_video(
    frames: (Iterable[tuple[int, float, np.ndarray]] | Callable[[int], Iterable[tuple[int, float, np.ndarray]]]),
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
    ball_max_center_dist: float | None = None,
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
    if ball_max_center_dist is None:
        ball_max_center_dist = BALL_MAX_CENTER_DIST * width / BALL_MAX_CENTER_DIST_REFERENCE_WIDTH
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
    closed_shards: list[dict] = []
    persisted_closed = 0
    frames_count = 0
    signature = checkpoint_signature if checkpoint_signature is not None else {}
    loaded = None
    checkpoint_version = CHECKPOINT_VERSION
    if checkpoint_path is not None:
        loaded = _load_checkpoint(checkpoint_path, signature=signature, fps=fps, width=width, height=height)
    start_frame = 0
    if loaded is not None:
        frames_count = loaded["frames_count"]
        open_states = loaded["open_states"]
        closed = loaded["closed"]
        closed_shards = loaded["closed_shards"]
        persisted_closed = len(closed)
        start_frame = loaded["frames_done"]
        checkpoint_version = loaded["version"]
        if progress is not None and frames_count > 0:
            progress(frames_count)
    if callable(frames):
        frames = frames(start_frame)
    elif start_frame:
        frames = islice(frames, start_frame, None)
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
            player_crops = []
            player_features = []
            for bbox in detections["player"]:
                crop = _torso_crop(frame, bbox)
                player_crops.append(crop)
                player_features.append(_lab_mean(crop) if crop is not None else None)
            for kind in ("player", "ball"):
                kind_states = open_states[kind]
                if kind == "player":
                    predicted_boxes = [_predicted_box(st["boxes"], t) for st in kind_states]
                else:
                    predicted_centers = [_predicted_center(st["boxes"], t) for st in kind_states]
                pairs = []
                for di, bbox in enumerate(detections[kind]):
                    for si, st in enumerate(kind_states):
                        last = st["boxes"][-1][1:]
                        if kind == "player":
                            score = _player_score(
                                st, last, bbox, player_features[di], t, predicted_box=predicted_boxes[si]
                            )
                            if score is None:
                                continue
                        else:
                            predicted_x, predicted_y = predicted_centers[si]
                            cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
                            dist = min(
                                math.hypot(cx - predicted_x, cy - predicted_y),
                                _center_dist(last, bbox),
                            )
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
                        _sample_player(st, frame, bbox, t, crop=player_crops[di], feature=player_features[di])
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
                        _sample_player(st, frame, bbox, t, crop=player_crops[di], feature=player_features[di])
                    remaining.append(st)
                open_states[kind] = remaining
        if progress is not None:
            progress(frames_count)
        if checkpoint_path is not None:
            now = time.monotonic()
            if checkpoint_interval_s == 0 or now - last_checkpoint >= checkpoint_interval_s:
                closed_shards, persisted_closed = _save_checkpoint(
                    checkpoint_path,
                    {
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
                    closed_shards=closed_shards,
                    persisted_closed=persisted_closed,
                    version=checkpoint_version,
                )
                last_checkpoint = now
    for kind in ("player", "ball"):
        for st in open_states[kind]:
            if len(st["boxes"]) >= _MIN_HITS[kind]:
                closed.append(st)
    if checkpoint_path is not None:
        _remove_checkpoint(checkpoint_path)
    result_tracks = [
        TrackedTrack(
            kind=st["kind"],
            boxes=st["boxes"],
            color_samples=st["color_samples"],
            crops=st["crops"],
        )
        for st in closed
    ]
    result_tracks = _stitch_player_tracks(result_tracks)
    result_tracks = _stitch_ball_tracks(result_tracks, fps=fps, width=width)
    return TrackingResult(fps=fps, width=width, height=height, frames=frames_count, tracks=result_tracks)


def _team_features(players: list[TrackedTrack]) -> np.ndarray:
    groups: dict[int, list[int]] = {}
    for index, track in enumerate(players):
        groups.setdefault(len(track.color_samples), []).append(index)
    features = np.empty((len(players), 3), dtype=float)
    for indices in groups.values():
        samples = np.stack([players[index].color_samples for index in indices])
        features[indices] = np.median(samples, axis=1)
    return features


def _chunked_farthest_pair(features: np.ndarray) -> tuple[int, int]:
    # Chunked farthest-pair search keeps the n² work vectorized without allocating an n² matrix.
    n = len(features)
    norms = np.einsum("ij,ij->i", features, features)
    best_dist = -1.0
    best_i, best_j = 0, 1
    chunk = 256
    for start in range(0, n - 1, chunk):
        end = min(start + chunk, n - 1)
        d2 = features[start:end] @ features.T
        d2 *= -2.0
        d2 += norms[start:end, None]
        d2 += norms[None, :]
        flat = int(np.argmax(d2))
        row, col = divmod(flat, n)
        dist = float(d2[row, col])
        if dist > best_dist:
            best_dist = dist
            best_i, best_j = start + row, col
    if best_dist <= 0.0:
        best_i, best_j = 0, 1
    return best_i, best_j


def _farthest_pair(features: np.ndarray) -> tuple[int, int]:
    n = len(features)
    if n <= _FARTHEST_BLOCK or not np.isfinite(features).all():
        return _chunked_farthest_pair(features)
    mean = features.mean(axis=0)
    seed_a = int(np.argmax(np.sum((features - mean) ** 2, axis=1)))
    seed_b = int(np.argmax(np.sum((features - features[seed_a]) ** 2, axis=1)))
    if seed_a == seed_b:
        return 0, 1
    best_i, best_j = (seed_a, seed_b) if seed_a < seed_b else (seed_b, seed_a)
    diff = features[best_i] - features[best_j]
    best_dist = float(diff @ diff)
    if best_dist <= 0.0:
        return 0, 1

    axis = features[seed_b] - features[seed_a]
    order = np.argsort(features @ axis, kind="stable")
    sorted_features = features[order]
    block_size = _FARTHEST_BLOCK
    blocks = [sorted_features[start : start + block_size] for start in range(0, n, block_size)]
    block_mins = np.stack([block.min(axis=0) for block in blocks])
    block_maxs = np.stack([block.max(axis=0) for block in blocks])
    # Exact float64 upper bounds on squared distance for every block pair.
    spread_forward = block_maxs[None, :, :] - block_mins[:, None, :]
    spread_backward = block_maxs[:, None, :] - block_mins[None, :, :]
    bounds = np.sum(np.maximum(spread_forward, spread_backward) ** 2, axis=2)
    # Float32 GEMM seeds survivors cheaply; the exact float64 pass can only add work, never lose the best pair.
    nb = len(blocks)
    for dtype in (np.float32, np.float64):
        centered = (sorted_features - features[seed_a]).astype(dtype)
        norms = np.einsum("ij,ij->i", centered, centered)
        for bi in range(nb):
            si = bi * block_size
            ei = min(si + block_size, n)
            block_x = centered[si:ei]
            norms_x = norms[si:ei]
            for bj in range(bi, nb):
                if bounds[bi, bj] <= best_dist:
                    continue
                sj = bj * block_size
                ej = min(sj + block_size, n)
                if bi == bj and ej - sj < 2:
                    continue
                d2 = block_x @ centered[sj:ej].T
                d2 *= -2.0
                d2 += norms_x[:, None]
                d2 += norms[sj:ej][None, :]
                if bi == bj:
                    np.fill_diagonal(d2, -np.inf)
                flat = int(np.argmax(d2))
                row, col = divmod(flat, d2.shape[1])
                i = int(order[si + row])
                j = int(order[sj + col])
                if i == j:
                    continue
                diff = features[i] - features[j]
                dist = float(diff @ diff)
                if dist > best_dist:
                    best_dist = dist
                    best_i, best_j = (i, j) if i < j else (j, i)
    return best_i, best_j


def classify_teams(result: TrackingResult, *, home_team_id: int, away_team_id: int) -> None:
    players = [t for t in result.tracks if t.kind == "player" and t.color_samples]
    n = len(players)
    if n < 2:
        return
    features = _team_features(players)
    best_i, best_j = _farthest_pair(features)
    centers = features[[best_i, best_j]].copy()
    for _ in range(20):
        d0 = np.sum((features - centers[0]) ** 2, axis=1)
        d1 = np.sum((features - centers[1]) ** 2, axis=1)
        labels = d0 > d1
        if labels.all() or not labels.any():
            break
        centers = np.stack([features[~labels].mean(axis=0), features[labels].mean(axis=0)])
    if tuple(centers[1]) < tuple(centers[0]):
        centers = centers[::-1]
    dists = np.linalg.norm(features[:, None, :] - centers[None, :, :], axis=2)
    nearest = np.where(dists[:, 0] <= dists[:, 1], 0, 1)
    min_dists = dists.min(axis=1)
    for track, nearest_i, min_dist in zip(players, nearest.tolist(), min_dists.tolist(), strict=True):
        if min_dist > REFEREE_MIN_DISTANCE:
            track.kind = "referee"
            track.team_id = None
        else:
            track.team_id = home_team_id if nearest_i == 0 else away_team_id


def store_tracks(conn, game_id: int, result: TrackingResult) -> None:
    game = get_game(conn, game_id)
    team_ids = game_team_ids(game)
    if (
        isinstance(result.fps, bool)
        or not isinstance(result.fps, (int, float))
        or not math.isfinite(result.fps)
        or result.fps <= 0
    ):
        raise Invalid("fps must be a finite positive number")
    spans: list[tuple[float, float]] = []
    for track in result.tracks:
        if track.kind not in TRACK_KINDS:
            raise Invalid(f"unknown track kind {track.kind!r}")
        if not track.boxes:
            raise Invalid("track must contain at least one box")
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
    getlimit = getattr(conn, "getlimit", None)
    variable_limit = getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) if getlimit is not None else 999
    chunk_rows = max(1, variable_limit // 3)
    track_sql_cache: dict[int, str] = {}
    ids: list[int] = []
    with conn:
        for offset in range(0, len(result.tracks), chunk_rows):
            chunk = result.tracks[offset : offset + chunk_rows]
            sql = track_sql_cache.get(len(chunk))
            if sql is None:
                sql = (
                    "INSERT INTO tracks (game_id, kind, team_id) VALUES "  # nosec B608
                    + ",".join(["(?, ?, ?)"] * len(chunk))
                    + " RETURNING id"
                )
                track_sql_cache[len(chunk)] = sql
            params: list[object] = []
            for track in chunk:
                params.extend((game_id, track.kind, track.team_id))
            returned_ids = [row["id"] for row in conn.execute(sql, params).fetchall()]
            assert len(returned_ids) == len(chunk)
            # RETURNING row order is unspecified; AUTOINCREMENT rowids increase in VALUES order.
            returned_ids.sort()
            ids.extend(returned_ids)
        assert len(ids) == len(result.tracks)
        for offset in range(0, len(ids), chunk_rows):
            id_chunk = ids[offset : offset + chunk_rows]
            span_chunk = spans[offset : offset + chunk_rows]
            sql = "INSERT INTO track_segments (track_id, start_s, end_s) VALUES " + ",".join(  # nosec B608
                ["(?, ?, ?)"] * len(id_chunk)
            )
            params = []
            for track_id, (start_s, end_s) in zip(id_chunk, span_chunk, strict=True):
                params.extend((track_id, start_s, end_s))
            conn.execute(sql, params)
    for track, track_id in zip(result.tracks, ids, strict=True):
        track.db_track_id = track_id


def _write_artifact_file(settings: Settings, game_id: int, artifact: TrackingArtifact) -> Path:
    path = artifact_path(settings, game_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    counts = [len(t.boxes) for t in artifact.tracks]
    total = sum(counts)
    boxes_arr = np.empty((total, 5), dtype=np.float64)
    offset = 0
    for track, count in zip(artifact.tracks, counts, strict=True):
        if count:
            boxes_arr[offset : offset + count] = track.boxes
        offset += count
    if not np.isfinite(boxes_arr).all():
        raise Invalid("tracking artifact boxes must be finite")
    boxes_name = f"{state.TRACKING_BOXES_PREFIX}{secrets.token_hex(8)}{state.TRACKING_BOXES_SUFFIX}"
    boxes_path = path.with_name(boxes_name)
    boxes_tmp = path.with_name(f".{boxes_name}.tmp")
    manifest_tmp = path.with_name(f".{path.name}.tmp")
    old_sidecars = state.tracking_artifact_sidecar_paths(settings, game_id)
    payload = {
        "version": 2,
        "fps": float(artifact.fps),
        "width": int(artifact.width),
        "height": int(artifact.height),
        "frames": int(artifact.frames),
        "boxes_file": boxes_name,
        "tracks": [
            {
                "db_track_id": t.db_track_id,
                "kind": t.kind,
                "team_id": t.team_id,
                "box_count": count,
            }
            for t, count in zip(artifact.tracks, counts, strict=True)
        ],
    }
    committed = False
    try:
        with boxes_tmp.open("wb") as fh:
            np.save(fh, boxes_arr, allow_pickle=False)
        boxes_tmp.replace(boxes_path)
        manifest_tmp.write_text(json.dumps(payload, allow_nan=False))
        manifest_tmp.replace(path)
        committed = True
    except BaseException:
        boxes_tmp.unlink(missing_ok=True)
        manifest_tmp.unlink(missing_ok=True)
        if not committed:
            boxes_path.unlink(missing_ok=True)
        raise
    for old in old_sidecars:
        if old != boxes_path:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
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


def reconcile_artifact_teams(conn, game_id: int, artifact: TrackingArtifact) -> TrackingArtifact:
    """Overlay current track teams from the database without rewriting the artifact file."""
    rows = conn.execute("SELECT id, team_id FROM tracks WHERE game_id = ?", (game_id,)).fetchall()
    current = {row["id"]: row["team_id"] for row in rows}
    return TrackingArtifact(
        fps=artifact.fps,
        width=artifact.width,
        height=artifact.height,
        frames=artifact.frames,
        tracks=[
            ArtifactTrack(t.db_track_id, t.kind, current.get(t.db_track_id, t.team_id), t.boxes)
            for t in artifact.tracks
        ],
    )


def write_result_artifact(
    conn,
    settings: Settings,
    game_id: int,
    result: TrackingResult,
) -> TrackingArtifact:
    artifact = reconcile_artifact_teams(conn, game_id, artifact_from_result(result))
    _write_artifact_file(settings, game_id, artifact)
    return artifact


def update_artifact_teams(settings: Settings, conn, game_id: int, artifact: TrackingArtifact) -> TrackingArtifact:
    updated = reconcile_artifact_teams(conn, game_id, artifact)
    _write_artifact_file(settings, game_id, updated)
    return updated


def _artifact_header(raw: dict) -> tuple[float, int, int, int]:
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
    return float(fps), width, height, frames


def _artifact_track_meta(item: object) -> tuple[int, str, int | None]:
    if not isinstance(item, dict):
        raise ValueError
    db_track_id = item["db_track_id"]
    kind = item["kind"]
    team_id = item["team_id"]
    if isinstance(db_track_id, bool) or not isinstance(db_track_id, int):
        raise ValueError
    if kind not in TRACK_KINDS:
        raise ValueError
    if team_id is not None and (isinstance(team_id, bool) or not isinstance(team_id, int)):
        raise ValueError
    return db_track_id, kind, team_id


def _load_v1_artifact(raw: dict) -> TrackingArtifact:
    fps, width, height, frames = _artifact_header(raw)
    artifact_tracks = []
    if not isinstance(raw["tracks"], list):
        raise ValueError
    for item in raw["tracks"]:
        db_track_id, kind, team_id = _artifact_track_meta(item)
        boxes = []
        previous_t = None
        for box in item["boxes"]:
            if not isinstance(box, list) or len(box) != 5:
                raise ValueError
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box):
                raise ValueError
            values = (float(box[0]), float(box[1]), float(box[2]), float(box[3]), float(box[4]))
            if not all(math.isfinite(v) for v in values):
                raise ValueError
            if values[0] < 0 or values[3] <= values[1] or values[4] <= values[2]:
                raise ValueError
            if previous_t is not None and values[0] < previous_t:
                raise ValueError
            previous_t = values[0]
            boxes.append(values)
        artifact_tracks.append(ArtifactTrack(db_track_id, kind, team_id, boxes))
    return TrackingArtifact(fps=fps, width=width, height=height, frames=frames, tracks=artifact_tracks)


def _load_v2_artifact(path: Path, raw: dict) -> TrackingArtifact:
    fps, width, height, frames = _artifact_header(raw)
    boxes_name = raw["boxes_file"]
    if (
        not isinstance(boxes_name, str)
        or Path(boxes_name).name != boxes_name
        or not boxes_name.startswith(state.TRACKING_BOXES_PREFIX)
        or not boxes_name.endswith(state.TRACKING_BOXES_SUFFIX)
    ):
        raise ValueError
    raw_tracks = raw["tracks"]
    if not isinstance(raw_tracks, list):
        raise ValueError
    metas = []
    total = 0
    for item in raw_tracks:
        db_track_id, kind, team_id = _artifact_track_meta(item)
        box_count = item["box_count"]
        if isinstance(box_count, bool) or not isinstance(box_count, int) or box_count < 0:
            raise ValueError
        metas.append((db_track_id, kind, team_id, box_count))
        total += box_count
    boxes_path = path.with_name(boxes_name)
    if not boxes_path.is_file():
        raise ValueError
    boxes_arr = np.load(boxes_path, allow_pickle=False)
    try:
        if (
            not isinstance(boxes_arr, np.ndarray)
            or boxes_arr.dtype != np.float64
            or boxes_arr.ndim != 2
            or boxes_arr.shape[1] != 5
            or boxes_arr.shape[0] != total
            or not np.isfinite(boxes_arr).all()
        ):
            raise ValueError
        artifact_tracks = []
        offset = 0
        for db_track_id, kind, team_id, box_count in metas:
            chunk = boxes_arr[offset : offset + box_count]
            # Transpose columns so zip builds the row tuples in C.
            boxes = list(map(tuple, zip(*chunk.T.tolist(), strict=True)))
            artifact_tracks.append(ArtifactTrack(db_track_id, kind, team_id, boxes))
            offset += box_count
    finally:
        close = getattr(boxes_arr, "close", None)
        if close is not None:
            close()
    return TrackingArtifact(fps=fps, width=width, height=height, frames=frames, tracks=artifact_tracks)


def _file_signature(st: stat_result) -> tuple[int, int, int, int]:
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _artifact_cache_drop(path: Path) -> None:
    with _ARTIFACT_CACHE_LOCK:
        for key in [k for k in _ARTIFACT_CACHE if k[0] == path]:
            del _ARTIFACT_CACHE[key]


def _artifact_cache_get(key: tuple[Path, int, int, int, int]) -> TrackingArtifact | None:
    with _ARTIFACT_CACHE_LOCK:
        entry = _ARTIFACT_CACHE.get(key)
        if entry is None:
            return None
        if entry.sidecar_path is not None:
            try:
                sidecar = entry.sidecar_path.stat()
            except OSError:
                _ARTIFACT_CACHE.pop(key, None)
                return None
            if not stat.S_ISREG(sidecar.st_mode) or _file_signature(sidecar) != entry.sidecar_signature:
                _ARTIFACT_CACHE.pop(key, None)
                return None
        _ARTIFACT_CACHE.move_to_end(key)
        return entry.artifact


def _artifact_cache_put(key: tuple[Path, int, int, int, int], entry: _ArtifactCacheEntry) -> None:
    with _ARTIFACT_CACHE_LOCK:
        for old_key in [k for k in _ARTIFACT_CACHE if k[0] == key[0]]:
            del _ARTIFACT_CACHE[old_key]
        _ARTIFACT_CACHE[key] = entry
        while len(_ARTIFACT_CACHE) > _ARTIFACT_CACHE_MAX_ENTRIES:
            _ARTIFACT_CACHE.popitem(last=False)


def load_artifact(settings: Settings, game_id: int) -> TrackingArtifact | None:
    path = artifact_path(settings, game_id)
    resolved = path.resolve()
    try:
        st = path.stat()
    except OSError:
        _artifact_cache_drop(resolved)
        return None
    if not stat.S_ISREG(st.st_mode):
        _artifact_cache_drop(resolved)
        return None
    key = (resolved, st.st_mtime_ns, st.st_size, st.st_ino, st.st_dev)
    cached = _artifact_cache_get(key)
    if cached is not None:
        return cached
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        _artifact_cache_drop(resolved)
        raise Invalid("tracking artifact is corrupt") from exc
    try:
        if not isinstance(raw, dict):
            raise ValueError
        version = raw.get("version")
        if version == 1:
            artifact = _load_v1_artifact(raw)
            sidecar_path = None
            sidecar_signature = None
        elif version == 2:
            artifact = _load_v2_artifact(path, raw)
            sidecar_path = path.with_name(raw["boxes_file"])
            sidecar_st = sidecar_path.stat()
            if not stat.S_ISREG(sidecar_st.st_mode):
                raise ValueError
            sidecar_signature = _file_signature(sidecar_st)
        else:
            raise ValueError
    except (KeyError, TypeError, ValueError, OSError, EOFError) as exc:
        _artifact_cache_drop(resolved)
        raise Invalid("tracking artifact is corrupt") from exc
    _artifact_cache_put(key, _ArtifactCacheEntry(artifact, sidecar_path, sidecar_signature))
    return artifact
