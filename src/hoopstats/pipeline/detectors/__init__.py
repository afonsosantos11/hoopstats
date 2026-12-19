from hoopstats.events import CandidateEvent
from hoopstats.pipeline.detectors import assist, rebound, shot
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_REGISTRY = {"shot": shot, "assist": assist, "rebound": rebound}


def run_all(ctx: DetectorContext) -> list[CandidateEvent]:
    shots = shot.detect(ctx)
    assists = assist.detect(ctx, shots)
    rebounds = rebound.detect(ctx, shots)
    detected = [*shots, *assists, *rebounds]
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
            related_index=(
                next((i for i, candidate in enumerate(detected) if candidate is event.related), None)
                if event.related is not None
                else None
            ),
        )
        for event in detected
    ]


__all__ = ["DetectedEvent", "DetectorContext", "DETECTOR_REGISTRY", "run_all"]
