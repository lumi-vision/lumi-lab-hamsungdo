"""게이트형 파이프라인 데이터 계약 (docs/SCHEMA.md).

- 시간은 원본 영상 기준 정수 ms, 구간은 [start_ms, end_ms).
- 상위 계층(게이트·자막·에이전트)은 공통 필드만 읽고, 모델 전용 정보는 JSON의 ``model_extra``에 둔다.
  pydantic의 ``BaseModel.model_extra`` 속성과 이름이 겹치므로 파이썬 속성 이름은 ``extra``다.
- 수집하지 못한 근거는 null로 둔다. 빈 문자열·빈 목록으로 채우지 않는다.
- 기존 ``server.hazard_subtitles.contracts``는 포함(``SubtitleResult``)·변환(``Hazard``)만 한다.
  위험 유형 8종은 그쪽 ``HAZARD_LABELS``와 같아야 한다(V2.5 M1, 테스트로 확인).
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, ConfigDict, Field, field_validator, model_validator

from server.hazard_subtitles.contracts import Contract, Hazard, SubtitleResult

HazardType = Literal[
    "휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시",
    "휘도 연장", "적색 연장", "정적 공간 패턴", "동적 공간 패턴",
]
HAZARD_TYPES: tuple[str, ...] = get_args(HazardType)

DetectorSource = Literal["cnn", "vendor"]
ReasonCode = Literal["SCORE_MARGIN", "VLM_LOW_INFO", "TEMPORAL_FLIP", "EXPLANATION_MISMATCH", "OOD"]
REASON_CODES: tuple[str, ...] = get_args(ReasonCode)
VlmBackend = Literal["gemini", "qwen_llama", "fake"]
SubtitleSource = Literal["pipeline", "agent"]
# 실패 사유를 기록하는 단계 이름(SegmentRecord.errors 키).
EvidenceStep = Literal["keyframes", "measurement", "gradcam", "scene", "adjacent", "transcript", "subtitle"]
# Phase 8 에이전트가 쓸 수 있는 도구. 모두 근거 수집용이고, 위험 판정·게이트 사유를 바꾸는 도구는 없다.
AgentTool = Literal["corrected_frames", "median_composite", "adjacent_scenes", "transcript",
                    "measure_pattern", "get_gradcam"]
AGENT_TOOLS: tuple[str, ...] = get_args(AgentTool)
AgentStepStatus = Literal["ok", "failed", "skipped"]

MEDIA_ID_PATTERN = r"^[0-9a-f]{64}$"   # shared.media_identity: sha256 hex
HASH12_PATTERN = r"^[0-9a-f]{12}$"     # 가중치·설정 sha256 앞 12자
SEGMENT_ID_PATTERN = r"^[0-9a-f]{12}-s[0-9]{3,}$"


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("빈 문자열 대신 null을 사용하세요.")
    return value


Text = Annotated[str, AfterValidator(_not_blank)]
Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Millis = Annotated[int, Field(ge=0, strict=True)]


class ModelInfo(Contract):
    name: Text
    version: Text


class DetectedSegment(Contract):
    """탐지기 공통 출력. 같은 시간대의 여러 유형은 유형별로 따로 만든다."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True, serialize_by_alias=True)

    segment_id: str = Field(pattern=SEGMENT_ID_PATTERN)
    start_ms: Millis
    end_ms: int = Field(gt=0, strict=True)
    hazard_type: HazardType
    source: DetectorSource
    model: ModelInfo
    score: Probability | None = None
    score_max: Probability | None = None
    threshold: Probability | None = None
    extra: dict[str, Any] = Field(default_factory=dict, alias="model_extra")

    @model_validator(mode="after")
    def validate_segment(self) -> DetectedSegment:
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be greater than start_ms")
        scores = (self.score, self.score_max, self.threshold)
        if self.source == "vendor" and any(value is not None for value in scores):
            raise ValueError("vendor 구간은 점수가 없습니다. score·score_max·threshold는 null이어야 합니다.")
        if self.source == "cnn":
            if any(value is None for value in scores):
                raise ValueError("cnn 구간에는 score·score_max·threshold가 모두 필요합니다.")
            if self.score > self.score_max:
                raise ValueError("score는 score_max보다 클 수 없습니다.")
        return self

    def to_hazard(self) -> Hazard:
        """기존 경고 자막 계약으로 변환한다. 여러 유형 묶음은 탐지 결과 병합 단계에서 만든다."""
        return Hazard(start_ms=self.start_ms, end_ms=self.end_ms, risk_types=[self.hazard_type])


class KeyframeQuality(Contract):
    ms: Millis
    luma_mean: Probability
    saturated_ratio: Probability
    sharpness: float = Field(ge=0, allow_inf_nan=False)


class PatternMeasurement(Contract):
    """정적 패턴 측정 요약. 설명 근거로만 쓰고 판정에 쓰지 않는다."""

    area_pct: float = Field(ge=0, le=100, allow_inf_nan=False)
    pairs: int = Field(ge=0)
    cpd: float = Field(ge=0, allow_inf_nan=False)
    source: Text


class GradcamRegion(Contract):
    ms: Millis
    bbox: tuple[Probability, Probability, Probability, Probability]  # 원본 프레임 대비 [x, y, width, height]
    concentration: Probability

    @field_validator("bbox")
    @classmethod
    def validate_bbox(cls, bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x, y, width, height = bbox
        if width <= 0 or height <= 0:
            raise ValueError("bbox의 width·height는 0보다 커야 합니다.")
        if x + width > 1 + 1e-6 or y + height > 1 + 1e-6:
            raise ValueError("bbox가 프레임 밖으로 나갑니다.")
        return bbox


class SceneDescription(Contract):
    text: Text
    backend: VlmBackend
    model: Text
    low_info: bool


class AdjacentScenes(Contract):
    prev: list[Text]   # 빈 목록 = 앞(뒤)에 장면이 없음. 수집 실패는 AdjacentScenes 자체를 null로 둔다.
    next: list[Text]


class SegmentEvidence(Contract):
    keyframes_ms: list[Millis] | None = Field(default=None, min_length=1)
    keyframe_quality: list[KeyframeQuality] | None = Field(default=None, min_length=1)
    measurement: PatternMeasurement | None = None
    gradcam: list[GradcamRegion] | None = Field(default=None, min_length=1)
    scene: SceneDescription | None = None
    adjacent: AdjacentScenes | None = None
    transcript: Text | None = None

    @model_validator(mode="after")
    def validate_keyframes(self) -> SegmentEvidence:
        keyframes = self.keyframes_ms or []
        if len(set(keyframes)) != len(keyframes):
            raise ValueError("keyframes_ms에 중복된 시각이 있습니다.")
        if self.keyframes_ms is not None:
            self.keyframes_ms = sorted(self.keyframes_ms)
        chosen = set(keyframes)
        for name in ("keyframe_quality", "gradcam"):
            items = getattr(self, name) or []
            if any(item.ms not in chosen for item in items):
                raise ValueError(f"{name}의 ms는 keyframes_ms에 있는 키프레임이어야 합니다.")
        return self


class GateDecision(Contract):
    uncertain: bool
    reasons: list[ReasonCode] = Field(default_factory=list)
    config_hash: str = Field(pattern=HASH12_PATTERN)

    @model_validator(mode="after")
    def validate_reasons(self) -> GateDecision:
        self.reasons = [code for code in REASON_CODES if code in set(self.reasons)]
        if self.uncertain != bool(self.reasons):
            raise ValueError("uncertain은 사유 코드가 있을 때만 true입니다.")
        return self


class SkipSubtitle(Contract):
    """구간 자막 한 벌. 길이 제한·금지 표현은 pipeline.yaml의 subtitles 설정으로 자막 생성 단계에서 검사한다.

    scene_line·reason_line은 건너뛰기 자막, warning_line은 기존 경고 자막(위험 3초 전 예고)의 장면 설명이다.
    """

    scene_line: Text
    reason_line: Text
    warning_line: Text
    source: SubtitleSource
    low_info: bool


class AgentAction(Contract):
    """에이전트가 사유 코드 하나를 위해 도구 하나를 시도한 기록. skipped는 예산을 쓰지 않는다."""

    reason: ReasonCode
    tool: AgentTool
    status: AgentStepStatus
    detail: Text


class AgentRun(Contract):
    """불확실 구간 보강 결과(Phase 8). 판정·게이트 사유는 바꾸지 않고, 보강한 근거와 자막만 남긴다.

    - scene·adjacent·transcript: 에이전트가 새로 모은 근거. 파이프라인 근거(evidence)는 덮어쓰지 않는다.
      (비어 있던 measurement·gradcam은 근거 조회형 도구와 같은 규칙으로 evidence에 채운다.)
    - pipeline_subtitle: 비교 실험용으로 남긴 보강 전 파이프라인 자막. 보강 후 자막은 SegmentRecord.subtitle(source=agent).
    - error: 보강 후 자막을 만들지 못한 사유. 이때 SegmentRecord.subtitle은 파이프라인 자막을 그대로 둔다.
    """

    actions: list[AgentAction] = Field(default_factory=list)
    tool_calls: int = Field(ge=0)
    budget: int = Field(ge=1)
    exhausted: bool                       # 예산을 다 써서 멈췄다
    resolved: list[ReasonCode] = Field(default_factory=list)   # 보강으로 정보가 충분해진 사유 (VLM_LOW_INFO)
    scene: SceneDescription | None = None
    adjacent: AdjacentScenes | None = None
    transcript: Text | None = None
    pipeline_subtitle: SkipSubtitle | None = None
    error: Text | None = None

    @model_validator(mode="after")
    def validate_run(self) -> AgentRun:
        used = sum(action.status != "skipped" for action in self.actions)
        if used != self.tool_calls or self.tool_calls > self.budget:
            raise ValueError("tool_calls는 건너뛰지 않은 시도 수와 같고 예산을 넘을 수 없습니다.")
        return self


class SegmentRecord(Contract):
    """구간 캐시 1행. subtitle이 null이면 아직 생성하지 않았거나 생성에 실패한 구간이다."""

    media_id: str = Field(pattern=MEDIA_ID_PATTERN)
    segment: DetectedSegment
    evidence: SegmentEvidence = Field(default_factory=SegmentEvidence)
    gate: GateDecision
    subtitle: SkipSubtitle | None = None
    errors: dict[EvidenceStep, Text] = Field(default_factory=dict)  # 수집·생성에 실패한 단계와 사유
    agent: AgentRun | None = None   # 불확실 구간을 에이전트가 보강했을 때만 (Phase 8)
    pipeline_version: Text
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def validate_created_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("created_at에는 시간대(UTC)가 필요합니다.")
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def validate_record(self) -> SegmentRecord:
        if not self.segment.segment_id.startswith(f"{self.media_id[:12]}-"):
            raise ValueError("segment_id는 media_id 앞 12자로 시작해야 합니다.")
        start, end = self.segment.start_ms, self.segment.end_ms
        if any(not start <= ms < end for ms in self.evidence.keyframes_ms or []):
            raise ValueError("키프레임은 위험 구간 [start_ms, end_ms) 안에 있어야 합니다.")
        return self


def uncertain_ratio(records: list[SegmentRecord]) -> float:
    return sum(record.gate.uncertain for record in records) / len(records) if records else 0.0


class PipelineResult(Contract):
    media_id: str = Field(pattern=MEDIA_ID_PATTERN)
    warning: SubtitleResult
    segments: list[SegmentRecord]
    uncertain_ratio: Probability

    @classmethod
    def assemble(cls, warning: SubtitleResult, segments: list[SegmentRecord]) -> PipelineResult:
        return cls(media_id=warning.media_id, warning=warning, segments=segments,
                   uncertain_ratio=uncertain_ratio(segments))

    @model_validator(mode="after")
    def validate_result(self) -> PipelineResult:
        if self.warning.media_id != self.media_id or any(r.media_id != self.media_id for r in self.segments):
            raise ValueError("경고 자막과 모든 구간의 media_id가 같아야 합니다.")
        ids = [record.segment.segment_id for record in self.segments]
        if len(set(ids)) != len(ids):
            raise ValueError("segment_id가 중복되었습니다.")
        if any(record.segment.end_ms > self.warning.duration_ms for record in self.segments):
            raise ValueError("위험 구간이 원본 영상 길이를 넘습니다.")
        if len({record.pipeline_version for record in self.segments}) > 1:
            raise ValueError("한 결과 안의 구간은 같은 pipeline_version이어야 합니다.")
        if not math.isclose(self.uncertain_ratio, uncertain_ratio(self.segments), abs_tol=1e-6):
            raise ValueError("uncertain_ratio가 구간의 게이트 판정과 맞지 않습니다.")
        self.segments = sorted(self.segments, key=lambda r: (r.segment.start_ms, r.segment.end_ms,
                                                            r.segment.hazard_type, r.segment.segment_id))
        return self
