"""measure_pattern: 위험 구간의 정적 패턴 수치(면적 비율·줄무늬 쌍 수·cpd)를 vendor 엔진으로 잰다.

설명 근거로만 쓰고 판정에 쓰지 않는다. 요약 방식:
- area_pct: 샘플 프레임 전체의 pattern_area 중앙값(%) — 구간에서 보통 화면의 얼마나 덮였는지
- pairs: 샘플 프레임 전체의 pattern_pairs 중앙값
- cpd: 무늬가 잡힌 프레임(pairs > 0)의 pattern_cpd 중앙값, 없으면 0
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from statistics import median
from typing import Sequence

from server.hazard_subtitles.detector import REVISION

from ..config import MeasurementConfig
from ..contracts import DetectedSegment, PatternMeasurement
from ..detectors.base import DetectorError, run_detector_worker
from . import EvidenceError

PATTERN_WORKER = "lumi_pipeline.tools.pattern_worker"
WORKER_TIMEOUT_S = 600


def summarize_pattern(frames: Sequence[dict], revision: str) -> PatternMeasurement:
    if not frames:
        raise EvidenceError("정적 패턴을 잴 프레임이 없습니다.")
    cpds = [float(f["cpd"]) for f in frames if int(f["pairs"]) > 0]
    return PatternMeasurement(
        area_pct=round(100 * median(float(f["area"]) for f in frames), 2),
        pairs=int(round(median(int(f["pairs"]) for f in frames))),
        cpd=round(median(cpds), 3) if cpds else 0.0,
        source=f"vendor-vdcorefs@{revision[:12]}",
    )


async def measure_pattern(video_path: Path, segment: DetectedSegment, config: MeasurementConfig) -> PatternMeasurement:
    try:
        stdout = await run_detector_worker(PATTERN_WORKER, [
            "--video", str(video_path), "--start-ms", str(segment.start_ms), "--end-ms", str(segment.end_ms),
            "--sample-fps", repr(config.sample_fps), "--device", os.getenv("LUMI_DETECTOR_DEVICE", "cpu"),
        ], timeout_s=WORKER_TIMEOUT_S, name="정적 패턴 측정")
        payload = json.loads(stdout)
        if payload["revision"] != REVISION:
            raise EvidenceError("정적 패턴 측정 엔진 버전이 탐지 엔진과 다릅니다.")
        return summarize_pattern(payload["frames"], payload["revision"])
    except DetectorError as exc:
        raise EvidenceError(str(exc)) from exc
    except (ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, EvidenceError):
            raise
        raise EvidenceError("정적 패턴 측정 결과 형식이 올바르지 않습니다.") from exc
