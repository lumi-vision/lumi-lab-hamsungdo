"""analyze_scene: 키프레임 여러 장과 측정 요약을 VLM에 보내 위험 구간의 장면 내용을 설명한다.

프롬프트(vlm/base.py)는 "섬광·패턴이 장면 속 사건일 수 있음"과 "판정하지 말 것"을 포함하고,
맥락에는 위험 유형·키프레임 밝기 품질·측정 요약을 넣는다. VLM 실패는 실패로 올린다(대체 문구 없음).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, Sequence

from ..config import VlmConfig
from ..contracts import DetectedSegment, KeyframeQuality, PatternMeasurement, SceneDescription
from ..vlm.base import SCENE_PROMPT_VERSION, SceneDescriber, VlmError
from . import DescriberError, EvidenceError
from .frames import keyframe_jpeg

SCENE_NOTES = [
    "섬광이나 반복 무늬는 장면 속 사건일 수 있습니다.",
    "측정값은 참고용이며 위험 판정에 쓰지 않습니다.",
]


class KeyframeSource(Protocol):
    """KeyframeSelection(방금 고른 키프레임) 또는 캐시된 SegmentEvidence."""

    keyframes_ms: list[int] | None
    keyframe_quality: list[KeyframeQuality] | None


def pick_evenly(values: Sequence[int], count: int) -> list[int]:
    if len(values) <= count:
        return list(values)
    if count == 1:
        return [values[len(values) // 2]]
    return [values[round(i * (len(values) - 1) / (count - 1))] for i in range(count)]


def scene_context(segment: DetectedSegment, selection: KeyframeSource, used_ms: Sequence[int],
                  measurement: PatternMeasurement | None) -> dict[str, Any]:
    quality = {q.ms: q for q in selection.keyframe_quality}
    context: dict[str, Any] = {
        "prompt_version": SCENE_PROMPT_VERSION,
        "hazard_type": segment.hazard_type,
        "segment_duration_ms": segment.end_ms - segment.start_ms,
        "frames": [{"offset_ms": ms - segment.start_ms, "luma_mean": quality[ms].luma_mean,
                    "saturated_ratio": quality[ms].saturated_ratio} for ms in used_ms],
        "measurement": (None if measurement is None else
                        {"area_pct": measurement.area_pct, "pairs": measurement.pairs, "cpd": measurement.cpd}),
        "notes": SCENE_NOTES,
    }
    if segment.source == "vendor" and segment.extra.get("measurements"):
        context["detector_measurements"] = segment.extra["measurements"]
    return context


async def analyze_scene(video_path: Path, segment: DetectedSegment, selection: KeyframeSource,
                        describer: SceneDescriber, config: VlmConfig, *,
                        measurement: PatternMeasurement | None = None,
                        ffmpeg_path: str | None = None) -> SceneDescription:
    if not selection.keyframes_ms or not selection.keyframe_quality:
        raise EvidenceError("장면 설명에 쓸 키프레임이 없습니다.")
    used = pick_evenly(selection.keyframes_ms, config.max_keyframes)
    images = [await keyframe_jpeg(Path(video_path), ms, config.image_max_side, ffmpeg_path) for ms in used]
    try:
        output = await describer.describe_scene(images, scene_context(segment, selection, used, measurement))
    except VlmError as exc:
        raise DescriberError(str(exc)) from exc
    return SceneDescription(text=output.text, backend=describer.backend, model=describer.model,
                            low_info=output.low_info)
