from hoopstats.events import CandidateEvent
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import assist, rebound, shot
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_REGISTRY = {"shot": shot, "assist": assist, "rebound": rebound}


def run_all(ctx: DetectorContext) -> list[CandidateEvent]:
    ball_samples = geometry.ball_positions(ctx.tracks)
    players = geometry.player_timelines(ctx.tracks)
    shots = shot.detect(ctx, ball_samples=ball_samples, players=players)
    assists = assist.detect(ctx, shots, ball_samples=ball_samples, players=players)
    rebounds = rebound.detect(ctx, shots, ball_samples=ball_samples, players=players)
    detected = [*shots, *assists, *rebounds]
    index_by_id: dict[int, int] = {}
    for i, candidate in enumerate(detected):
        index_by_id.setdefault(id(candidate), i)
    return [
        CandidateEvent(
            type=event.type,
            start_s=event.start_s,
            confidence=event.confidence,
            detector=event.detector,
            detector_version=event.detector_version,
            payload=event.payload,
            end_s=event.end_s,
            track_id=event.track_id,
            team_id=event.team_id,
            related_index=(index_by_id.get(id(event.related)) if event.related is not None else None),
        )
        for event in detected
    ]


__all__ = ["DetectedEvent", "DetectorContext", "DETECTOR_REGISTRY", "run_all"]
