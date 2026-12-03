"""기존 vendor LUMI 엔진 검출(server.hazard_subtitles.detector.detect_hazards)을 DetectedSegment로 바꾼다.

규칙 엔진에는 점수가 없으므로 score·score_max·threshold는 null이고,
detector_worker가 만든 구간별 측정값을 유형별로 model_extra.measurements에 그대로 보관한다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Awaitable, Callable

from server.hazard_subtitles.contracts import Hazard
from server.hazard_subtitles.detector import REVISION, detect_hazards

from ..contracts import DetectedSegment, ModelInfo
from .base import segment_id

VENDOR_ENGINE = "lumi-lab-rockrovks/vdcorefs"

DetectFn = Callable[[Path], Awaitable[tuple[list[Hazard], dict]]]


def segments_from_vendor(media_id: str, hazards: list[Hazard], info: dict) -> list[DetectedSegment]:
    model = ModelInfo(name=info.get("engine", VENDOR_ENGINE), version=info.get("revision", REVISION))
    measurements = info.get("measurements", {})
    segments: list[DetectedSegment] = []
    for hazard in sorted(hazards, key=lambda h: (h.start_ms, h.end_ms, h.risk_types)):
        per_interval = measurements.get(f"{hazard.start_ms}-{hazard.end_ms}", {})
        for hazard_type in hazard.risk_types:
            segments.append(DetectedSegment(
                segment_id=segment_id(media_id, len(segments) + 1),
                start_ms=hazard.start_ms, end_ms=hazard.end_ms, hazard_type=hazard_type,
                source="vendor", model=model,
                extra={"measurements": per_interval.get(hazard_type, [])},
            ))
    return segments


class VendorDetector:
    source = "vendor"

    def __init__(self, detect: DetectFn = detect_hazards) -> None:
        self._detect = detect

    async def detect(self, video_path: Path, media_id: str) -> list[DetectedSegment]:
        hazards, info = await self._detect(Path(video_path))
        return segments_from_vendor(media_id, hazards, info)
