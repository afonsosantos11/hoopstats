import inspect
import logging
import math
import statistics
import time
from dataclasses import replace

from hoopstats import calibration, events, games, tracks
from hoopstats.config import Settings
from hoopstats.errors import Invalid
from hoopstats.events import CandidateEvent
from hoopstats.pipeline import ball, court, detect, detectors, geometry, identity, state, tracking, video
from hoopstats.pipeline.detectors import DetectorContext
from hoopstats.pipeline.tracking import ArtifactTrack

MANUAL_ONLY_EVENTS = ["free_throw", "steal", "block", "turnover", "foul"]

logger = logging.getLogger(__name__)


def _build_detector(
    factory,
    device: str | None,
    *,
    model_name: str | None = None,
    imgsz: int | None = None,
    ball_conf: float | None = None,
    tensorrt: bool | None = None,
    engine_dir=None,
):
    """Build a detector from a factory, passing only the options it accepts.

    Real and fake detector factories have different signatures: positional-only,
    positional-or-keyword, keyword-only, or a catch-all ``**kwargs``. Inspecting
    the signature lets tracking options reach factories that support them without
    breaking custom or test factories that do not.
    """
    wanted = {
        "device": device,
        "model_name": model_name,
        "imgsz": imgsz,
        "ball_conf": ball_conf,
        "tensorrt": tensorrt,
        "engine_dir": engine_dir,
    }
    wanted = {name: value for name, value in wanted.items() if value is not None}
    if not wanted:
        return factory()
    try:
        params = list(inspect.signature(factory).parameters.values())
    except (TypeError, ValueError):
        # Builtins and some C callables expose no inspectable signature.
        return factory()
    by_name = {param.name: param for param in params}
    has_var_kwargs = any(param.kind is inspect.Parameter.VAR_KEYWORD for param in params)
    kwargs = {}
    positional: dict[int, object] = {}
    for name, value in wanted.items():
        param = by_name.get(name)
        if param is None:
            # Unknown names are fine only when the factory accepts **kwargs.
            if has_var_kwargs:
                kwargs[name] = value
            continue
        if param.kind is inspect.Parameter.POSITIONAL_ONLY:
            index = params.index(param)
            before = params[:index]
            if all(
                p.kind is inspect.Parameter.POSITIONAL_ONLY
                and (p.name in wanted or p.default is not inspect.Parameter.empty)
                for p in before
            ):
                # Positional-only values need earlier slots filled with options or defaults.
                for slot, p in enumerate(params[: index + 1]):
                    if p.name in wanted:
                        positional[slot] = wanted[p.name]
                    elif p.kind is inspect.Parameter.POSITIONAL_ONLY and p.default is not inspect.Parameter.empty:
                        positional[slot] = p.default
        elif param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
            # Both positional-or-keyword and keyword-only params can be passed by name.
            kwargs[name] = value
    args: tuple = ()
    if positional:
        last = max(positional)
        if all(slot in positional for slot in range(last + 1)):
            args = tuple(positional[slot] for slot in range(last + 1))
    return factory(*args, **kwargs)


def build_capabilities(
    *,
    calibration: dict | None,
    camera_moved: bool,
    width: int,
    height: int,
    court_standard: str,
    tracks: list[ArtifactTrack],
    jersey_ocr: bool,
    tracking_fps: float | None = None,
    tracking_batch_size: int | None = None,
    tracking_device: str | None = None,
    tracking_model: str | None = None,
    tracking_imgsz: int | None = None,
    tracking_ball_conf: float | None = None,
) -> dict:
    player_tracks = [t for t in tracks if t.kind == "player"]
    ball_detected = any(t.kind == "ball" for t in tracks)
    far_players_small = any(
        bool(t.boxes) and statistics.median([b[4] - b[2] for b in t.boxes]) < tracking.FAR_PLAYER_MIN_MEDIAN_PX
        for t in player_tracks
    )
    hoop_visible = False
    if calibration is not None:
        try:
            hoop_visible = bool(geometry.project_hoops(calibration["homography"], court_standard, width, height))
        except Invalid:
            hoop_visible = False
    tracking_ok = bool(player_tracks) and ball_detected
    enabled = calibration is not None and not camera_moved and hoop_visible and tracking_ok
    return {
        "calibration": {
            "available": calibration is not None,
            "source": calibration.get("source") if calibration is not None else None,
            "quality": calibration.get("quality") if calibration is not None else None,
        },
        "camera_moved": bool(camera_moved),
        "hoop_visible": hoop_visible,
        "tracking": {
            "player_tracks": len(player_tracks),
            "ball_detected": ball_detected,
            "far_players_small": far_players_small,
            "fps": tracking_fps,
            "batch_size": tracking_batch_size,
            "device": tracking_device,
            "model": tracking_model,
            "imgsz": tracking_imgsz,
            "ball_conf": tracking_ball_conf,
        },
        "jersey_ocr": bool(jersey_ocr),
        "detectors": {"shot": enabled, "assist": enabled, "rebound": enabled},
        "manual_only": list(MANUAL_ONLY_EVENTS),
    }


def exclude_decided(conn, game_id: int, candidates: list[CandidateEvent]) -> list[CandidateEvent]:
    rows = conn.execute(
        "SELECT id, type, track_id, start_s FROM events "
        "WHERE game_id = ? AND source = 'auto' "
        "AND (status IN ('confirmed', 'rejected') OR (status = 'pending' AND reopened_at IS NOT NULL))",
        (game_id,),
    ).fetchall()
    decided = [(row["id"], row["type"], row["track_id"], row["start_s"]) for row in rows]
    by_bucket: dict[tuple[str, int | None], dict[float, int]] = {}
    for event_id, event_type, track_id, start_s in decided:
        if not math.isfinite(start_s):
            continue
        times = by_bucket.setdefault((event_type, track_id), {})
        previous = times.get(start_s)
        if previous is None or event_id < previous:
            times[start_s] = event_id
    indexed = {bucket: events._time_index(times) for bucket, times in by_bucket.items()}
    dropped: dict[int, int] = {}
    for i, candidate in enumerate(candidates):
        keys = (
            ((candidate.type, None),)
            if candidate.track_id is None
            else ((candidate.type, None), (candidate.type, candidate.track_id))
        )
        best: tuple[float, int] | None = None
        for key in keys:
            index = indexed.get(key)
            if index is None:
                continue
            match = events._nearest_time_match(index, candidate.start_s)
            if match is not None and (best is None or match < best):
                best = match
        if best is not None:
            dropped[i] = best[1]
    kept_indices = [i for i in range(len(candidates)) if i not in dropped]
    kept_remap = {old_index: new_index for new_index, old_index in enumerate(kept_indices)}
    kept: list[CandidateEvent] = []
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


def run_analysis(
    conn,
    settings: Settings,
    game_id: int,
    *,
    detector_factory=detect.default_detector_factory,
    jersey_reader_factory=identity.default_jersey_reader,
) -> None:
    state.mark_stage(conn, game_id, "probe", 0.05)
    game = games.get_game(conn, game_id)
    if game["video_path"] is None:
        raise Invalid("no video uploaded")
    path = settings.data_dir / game["video_path"]
    info = video.probe_video(path)
    games.set_video_meta(conn, game_id, duration_s=info.duration_s, fps=info.fps)

    state.mark_stage(conn, game_id, "calibrating", 0.15)
    calibration_time = info.duration_s / 2 if game["calibration"] is None else None
    times = list(dict.fromkeys((i + 0.5) * info.duration_s / 6 for i in range(6)))
    wanted = ([calibration_time] if calibration_time is not None else []) + times
    frames = video.extract_frames(path, wanted, info.width, info.height)
    if calibration_time is not None:
        detection = court.detect_court(frames[0], game["court_standard"])
        if detection is not None and detection.quality >= court.AUTO_CALIBRATION_MIN_QUALITY:
            calibration.store_auto_calibration(
                conn,
                game_id,
                detection.points,
                detection.homography,
                quality=detection.quality,
            )
        motion_frames = frames[1:]
    else:
        motion_frames = frames
    moved = court.detect_camera_motion(motion_frames)

    track_fps = game["tracking_fps"] if game["tracking_fps"] is not None else settings.track_fps
    batch_size = game["tracking_batch_size"] if game["tracking_batch_size"] is not None else settings.track_batch_size
    track_model = game["tracking_model"] if game["tracking_model"] is not None else settings.track_model
    track_imgsz = game["tracking_imgsz"] if game["tracking_imgsz"] is not None else settings.track_imgsz
    track_ball_conf = game["tracking_ball_conf"] if game["tracking_ball_conf"] is not None else settings.track_ball_conf
    state.mark_stage(conn, game_id, "tracking", 0.3)
    detector = _build_detector(
        detector_factory,
        game["tracking_device"],
        model_name=track_model,
        imgsz=track_imgsz,
        ball_conf=track_ball_conf,
        tensorrt=settings.track_tensorrt,
        engine_dir=settings.data_dir / "models",
    )
    if settings.motion_ball and isinstance(detector, detect.YoloDetector):
        detector = ball.MotionBallDetector(detector)
        logger.info("Motion-ball augmentation enabled for game %s", game_id)
    device = getattr(detector, "device", None) or "custom"
    logger.info(
        "Analysis game %s tracking: fps=%s batch_size=%s device=%s model=%s imgsz=%s ball_conf=%s",
        game_id,
        track_fps,
        batch_size,
        device,
        track_model,
        track_imgsz,
        track_ball_conf,
    )
    total_track_frames = max(1.0, info.duration_s * track_fps)
    last_progress = {"at": 0.0, "value": 0.3}
    track_start_done: int | None = None
    track_start_at = 0.0

    def on_track_progress(done: int) -> None:
        # Tracking covers 30%..75% of the overall job progress; write at most ~2x per second.
        nonlocal track_start_done, track_start_at
        now = time.monotonic()
        if track_start_done is None:
            track_start_done = done
            track_start_at = now
        frac = min(1.0, done / total_track_frames)
        value = 0.3 + 0.45 * frac
        if frac < 1.0 and (value <= last_progress["value"] + 0.002 or now - last_progress["at"] < 0.5):
            return
        last_progress["at"] = now
        last_progress["value"] = value
        processed = done - track_start_done
        elapsed = now - track_start_at
        remaining = max(0.0, total_track_frames - done)
        if frac >= 1.0:
            eta_s = 0.0
        elif processed > 0 and elapsed >= 1.0:
            eta_s = round(remaining / (processed / elapsed), 1)
        else:
            eta_s = None
        state.mark_stage(conn, game_id, "tracking", round(value, 4), eta_s=eta_s)

    result = tracking.track_video(
        lambda start_frame: video.iter_frames(
            path,
            track_fps,
            info.width,
            info.height,
            start_frame=start_frame,
            source_fps=info.fps,
            buffer_pool=batch_size * 2,
            prefetch=batch_size,
        ),
        detector,
        fps=track_fps,
        width=info.width,
        height=info.height,
        batch_size=batch_size,
        progress=on_track_progress,
        checkpoint_path=tracking.checkpoint_path(settings, game_id),
        checkpoint_signature=tracking.checkpoint_signature(
            path,
            fps=track_fps,
            width=info.width,
            height=info.height,
            model=track_model,
            imgsz=track_imgsz,
            ball_conf=track_ball_conf,
            ball_max_center_dist=settings.ball_max_center_dist,
            ball_max_misses=settings.ball_max_misses,
            motion_ball=settings.motion_ball,
            ball_motion_version=ball.MOTION_DETECTOR_VERSION if settings.motion_ball else None,
        ),
        checkpoint_interval_s=settings.track_checkpoint_interval_s,
        ball_max_center_dist=settings.ball_max_center_dist,
        ball_max_misses=settings.ball_max_misses,
    )
    if result.frames < total_track_frames:
        state.mark_stage(conn, game_id, "tracking", 0.75, eta_s=0.0)
    home_team_id, away_team_id = game["home_team_id"], game["away_team_id"]
    if game.get("swap_teams"):
        home_team_id, away_team_id = away_team_id, home_team_id
    tracking.classify_teams(result, home_team_id=home_team_id, away_team_id=away_team_id)
    tracking.store_tracks(conn, game_id, result)
    artifact = tracking.reconcile_artifact_teams(conn, game_id, tracking.artifact_from_result(result))

    reader = jersey_reader_factory()
    game = games.get_game(conn, game_id)
    state.mark_stage(conn, game_id, "identity", 0.8)
    identity_last = {"at": 0.0, "value": 0.8}

    def on_identity_progress(done: int, total: int) -> None:
        # Identity covers 80%..89% of the job; write at most ~2x per second.
        frac = done / total if total else 1.0
        value = 0.8 + 0.09 * frac
        now = time.monotonic()
        if frac < 1.0 and (value <= identity_last["value"] + 0.002 or now - identity_last["at"] < 0.5):
            return
        identity_last["at"] = now
        identity_last["value"] = value
        state.mark_stage(conn, game_id, "identity", round(value, 4))

    # OCR on-court players first so auto-assigned teams are available to detectors.
    on_court_ids: set[int] = set()
    has_views = False
    if isinstance(game["calibration"], dict):
        views = geometry.calibration_views(game["calibration"], game["court_standard"], artifact.width, artifact.height)
        if views:
            has_views = True
            ratios = geometry.on_court_ratios(artifact.tracks, views, game["court_standard"])
            on_court_ids = {track_id for track_id, ratio in ratios.items() if ratio >= tracks.ON_COURT_MIN_RATIO}
    if has_views:
        pre_ocr_ids = on_court_ids
    else:
        pre_ocr_ids = {
            track.db_track_id for track in result.tracks if track.kind == "player" and track.db_track_id is not None
        }
    identity.record_reads_from_tracks(
        conn, game_id, result, reader, progress=on_identity_progress, track_ids=pre_ocr_ids
    )
    identity.auto_assign_identities(conn, game_id)
    artifact = tracking.reconcile_artifact_teams(conn, game_id, artifact)

    caps = build_capabilities(
        calibration=game["calibration"],
        camera_moved=moved,
        width=artifact.width,
        height=artifact.height,
        court_standard=game["court_standard"],
        tracks=artifact.tracks,
        jersey_ocr=bool(getattr(reader, "available", False)),
        tracking_fps=track_fps,
        tracking_batch_size=batch_size,
        tracking_device=device,
        tracking_model=track_model,
        tracking_imgsz=track_imgsz,
        tracking_ball_conf=track_ball_conf,
    )
    ctx = DetectorContext(
        game_id=game_id,
        duration_s=game["duration_s"],
        court_standard=game["court_standard"],
        calibration=game["calibration"],
        width=artifact.width,
        height=artifact.height,
        tracks=artifact.tracks,
    )
    state.mark_stage(conn, game_id, "detecting", 0.9)
    candidates = detectors.run_all(ctx) if caps["detectors"]["shot"] else []
    candidates = exclude_decided(conn, game_id, candidates)

    # Off-court player tracks that produced calls still get OCR before artifact write.
    candidate_ids = {candidate.track_id for candidate in candidates if candidate.track_id is not None}
    remaining_ids = candidate_ids - pre_ocr_ids
    if remaining_ids:
        identity.record_reads_from_tracks(conn, game_id, result, reader, track_ids=remaining_ids)
        identity.auto_assign_identities(conn, game_id)
    artifact = tracking.write_result_artifact(conn, settings, game_id, result)
    events.replace_pending_auto_events(conn, game_id, candidates, settings.thresholds, confirm=False)
    games.set_capabilities(conn, game_id, caps)
    state.finish_job(conn, game_id)


def run_redetect(conn, settings: Settings, game_id: int) -> None:
    game = games.get_game(conn, game_id)
    artifact = tracking.load_artifact(settings, game_id)
    if artifact is None:
        raise Invalid("no tracking data; run analysis first")
    artifact = tracking.reconcile_artifact_teams(conn, game_id, artifact)
    old = game["capabilities"]
    old_tracking = old.get("tracking") if isinstance(old.get("tracking"), dict) else {}
    tracking_fps = old_tracking.get("fps")
    if tracking_fps is None:
        tracking_fps = artifact.fps
    tracking_batch_size = old_tracking.get("batch_size")
    tracking_device = old_tracking.get("device")
    tracking_model = old_tracking.get("model")
    tracking_imgsz = old_tracking.get("imgsz")
    tracking_ball_conf = old_tracking.get("ball_conf")
    logger.info(
        "Redetect game %s (previous tracking: fps=%s batch_size=%s device=%s model=%s imgsz=%s ball_conf=%s)",
        game_id,
        tracking_fps,
        tracking_batch_size,
        tracking_device,
        tracking_model,
        tracking_imgsz,
        tracking_ball_conf,
    )
    caps = build_capabilities(
        calibration=game["calibration"],
        camera_moved=bool(old.get("camera_moved", False)),
        width=artifact.width,
        height=artifact.height,
        court_standard=game["court_standard"],
        tracks=artifact.tracks,
        jersey_ocr=bool(old["jersey_ocr"]) if "jersey_ocr" in old else identity.default_jersey_reader().available,
        tracking_fps=tracking_fps,
        tracking_batch_size=tracking_batch_size,
        tracking_device=tracking_device,
        tracking_model=tracking_model,
        tracking_imgsz=tracking_imgsz,
        tracking_ball_conf=tracking_ball_conf,
    )
    ctx = DetectorContext(
        game_id=game_id,
        duration_s=game["duration_s"],
        court_standard=game["court_standard"],
        calibration=game["calibration"],
        width=artifact.width,
        height=artifact.height,
        tracks=artifact.tracks,
    )
    candidates = detectors.run_all(ctx) if caps["detectors"]["shot"] else []
    candidates = exclude_decided(conn, game_id, candidates)
    events.replace_pending_auto_events(conn, game_id, candidates, settings.thresholds, confirm=False)
    games.set_capabilities(conn, game_id, caps)
    state.finish_job(conn, game_id)
