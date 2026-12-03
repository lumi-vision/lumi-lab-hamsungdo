"""get_transcript: 위험 구간의 대사 (선택 기능, 기본 꺼짐 — evidence.transcript: false).

faster-whisper 기반 구현(참고: lumi-lab-kim-gwanuk 웹플레이어/subtitle_mcp/lecture_stt.py)은 아직 붙이지 않았다.
꺼져 있으면 null(수집하지 않음), 켜져 있으면 지어내지 않고 실패로 알린다.
"""

from __future__ import annotations

from pathlib import Path

from ..contracts import DetectedSegment
from . import EvidenceError


async def get_transcript(video_path: Path, segment: DetectedSegment, enabled: bool) -> str | None:
    if not enabled:
        return None
    raise EvidenceError("대사 추출(faster-whisper)은 아직 구현하지 않았습니다. evidence.transcript를 false로 두세요.")
