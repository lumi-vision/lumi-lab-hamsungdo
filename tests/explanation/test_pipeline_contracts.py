import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from core.explanation.contracts import (
    HAZARD_TYPES, DetectedSegment, Detections, GateDecision, PipelineResult, SegmentEvidence, SegmentRecord,
    SkipSubtitle,
)
from core.explanation.hazard_subtitles.contracts import HAZARD_LABELS, DescribedHazard, Hazard, SubtitleResult, build_cues
from shared.schemas import MediaMetadata

MEDIA = "0123456789abcdef" * 4
PREFIX = MEDIA[:12]
CREATED = datetime(2026, 12, 3, 7, 0, tzinfo=timezone.utc)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_MD = PROJECT_ROOT / "docs" / "specifications" / "pipeline_schema.md"


def cnn_segment(**changes) -> dict:
    return {"segment_id": f"{PREFIX}-s001", "start_ms": 42000, "end_ms": 51300,
            "hazard_type": "정적 공간 패턴", "source": "cnn",
            "model": {"name": "resnet18_trunc6", "version": "bf807e4aca47"},
            "score": 0.92, "score_max": 0.98, "threshold": 0.5,
            "model_extra": {"class_id": 7, "frame_probs": {"fps": 5, "start_ms": 42000, "values": [0.41, 0.88]}},
            **changes}


def vendor_segment(**changes) -> dict:
    return {"segment_id": f"{PREFIX}-s002", "start_ms": 10000, "end_ms": 12000,
            "hazard_type": "휘도 플래시", "source": "vendor",
            "model": {"name": "lumi-lab-rockrovks/vdcorefs", "version": "8f70d413b7ce"},
            "model_extra": {"measurements": {"휘도 플래시": [{"channel": "lum", "relation": "overlap"}]}},
            **changes}


def evidence(**changes) -> dict:
    return {"keyframes_ms": [43100, 46700, 49200],
            "keyframe_quality": [{"ms": 43100, "luma_mean": 0.42, "saturated_ratio": 0.01, "sharpness": 812.5}],
            "measurement": {"area_pct": 41.3, "pairs": 12, "cpd": 3.2, "source": "vendor-vdcorefs"},
            "gradcam": [{"ms": 43100, "bbox": [0.10, 0.20, 0.55, 0.60], "concentration": 0.71}],
            "scene": {"text": "회전하는 원판", "backend": "gemini", "model": "gemini-3.5-flash-lite", "low_info": False},
            "adjacent": {"prev": ["대화하는 두 사람"], "next": []},
            "transcript": None, **changes}


def gate(uncertain=False, reasons=()) -> dict:
    return {"uncertain": uncertain, "reasons": list(reasons), "config_hash": "65e42e097069"}


def record(segment: dict, ev: dict | None = None, **changes) -> dict:
    return {"media_id": MEDIA, "segment": segment, "evidence": ev or {}, "gate": gate(),
            "subtitle": None, "pipeline_version": "gated-v1", "created_at": CREATED, **changes}


def warning(duration_ms=60000) -> SubtitleResult:
    events = [DescribedHazard(start_ms=42000, end_ms=51300, risk_types=["정적 공간 패턴"], event_id="event-1",
                              warning_start_ms=39000, representative_ms=46650, description="회전하는 원판")]
    return SubtitleResult(media_id=MEDIA, model="gemini-3.5-flash-lite", duration_ms=duration_ms,
                          metadata=MediaMetadata(duration_ms=duration_ms, width=640, height=360, fps=25),
                          events=events, subtitles=build_cues(events))


def full_result() -> PipelineResult:
    skip = {"scene_line": "직전 장면의 여자가 회전하는 원판을 바라봄",
            "reason_line": "화면 절반 가까이를 덮는 촘촘한 무늬가 있어 건너뛰었어요.",
            "warning_line": "회전하는 원판을 바라보는 여자", "source": "pipeline", "low_info": False}
    records = [
        SegmentRecord.model_validate(record(cnn_segment(), evidence(), subtitle=skip,
                                            gate=gate(True, ["SCORE_MARGIN"]))),
        SegmentRecord.model_validate(record(vendor_segment(), {"keyframes_ms": [10500]})),
    ]
    return PipelineResult.assemble(warning(), records)


# --- 라벨 -----------------------------------------------------------------------------------

def test_hazard_types_are_the_eight_lumi_labels():
    # V2.5 M1: 8종(루미 1.1의 동적 공간 패턴 추가). 기존 Hazard 계약·웹플레이어 계약과 이름·순서가 같다.
    assert len(HAZARD_TYPES) == 8 and HAZARD_TYPES == HAZARD_LABELS
    assert Hazard(start_ms=0, end_ms=1, risk_types=list(HAZARD_TYPES)).risk_types == sorted(HAZARD_TYPES)
    web = (PROJECT_ROOT / "apps/web_player/backend/contracts.py").read_text(encoding="utf-8")
    assert ", ".join(f'"{label}"' for label in HAZARD_TYPES[4:]) in web   # 웹 HazardType 후반 4종(동적 포함)
    segment = DetectedSegment.model_validate(vendor_segment(hazard_type="동적 공간 패턴"))
    assert segment.to_hazard().risk_types == ["동적 공간 패턴"]


@pytest.mark.parametrize("label", ["안전", "unknown", "정적공간패턴", "동적공간패턴", ""])
def test_rejects_labels_outside_lumi_eight(label):
    with pytest.raises(ValidationError):
        DetectedSegment.model_validate(cnn_segment(hazard_type=label))


# --- 왕복 -----------------------------------------------------------------------------------

def test_pipeline_result_round_trip_json_and_python():
    result = full_result()
    text = result.model_dump_json()
    assert PipelineResult.model_validate_json(text) == result
    assert PipelineResult.model_validate(result.model_dump()) == result
    payload = json.loads(text)
    segment = payload["segments"][1]["segment"]
    assert "model_extra" in segment and "extra" not in segment
    assert payload["segments"][1]["created_at"] == "2026-12-03T07:00:00Z"
    assert payload["uncertain_ratio"] == 0.5


def test_segments_sorted_and_ratio_computed():
    result = full_result()
    assert [r.segment.start_ms for r in result.segments] == [10000, 42000]
    assert result.uncertain_ratio == 0.5
    empty = PipelineResult.assemble(warning(), [])
    assert empty.uncertain_ratio == 0.0


def test_model_extra_accepts_alias_and_attribute_name():
    by_alias = DetectedSegment.model_validate(cnn_segment())
    by_name = DetectedSegment.model_validate({**{k: v for k, v in cnn_segment().items() if k != "model_extra"},
                                              "extra": {"class_id": 7}})
    assert by_alias.extra["class_id"] == 7 and by_name.extra == {"class_id": 7}
    assert "model_extra" in DetectedSegment.model_json_schema()["properties"]


def _schema_examples() -> dict[str, dict]:
    text = SCHEMA_MD.read_text(encoding="utf-8")
    blocks = {}
    for heading, body in re.findall(r"^## (\w+)[^\n]*\n.*?```json\n(.*?)```", text, flags=re.S | re.M):
        blocks[heading] = body
    return blocks


def test_schema_md_examples_validate():
    """docs/SCHEMA.md의 예시가 코드 계약과 어긋나면 실패한다 (자리표시자만 실제 값으로 바꾼다)."""
    blocks = _schema_examples()
    placeholders = {"<media_id 앞 12자>": PREFIX, "<가중치 sha256 앞 12자>": "bf807e4aca47",
                    "<pipeline.yaml sha256 앞 12자>": "65e42e097069"}

    def load(name):
        body = blocks[name]
        for old, new in placeholders.items():
            body = body.replace(old, new)
        return json.loads(body)

    DetectedSegment.model_validate(load("DetectedSegment"))
    Detections.model_validate(load("Detections"))
    SegmentEvidence.model_validate(load("SegmentEvidence"))
    GateDecision.model_validate(load("GateDecision"))
    SkipSubtitle.model_validate(load("SkipSubtitle"))


# --- 잘못된 구간 ------------------------------------------------------------------------------

@pytest.mark.parametrize("start,end", [(-1, 10), (0, 0), (10, 10), (20, 10)])
def test_rejects_invalid_intervals(start, end):
    with pytest.raises(ValidationError):
        DetectedSegment.model_validate(cnn_segment(start_ms=start, end_ms=end))


def test_rejects_non_integer_milliseconds():
    with pytest.raises(ValidationError):
        DetectedSegment.model_validate(cnn_segment(start_ms=42000.0))
    with pytest.raises(ValidationError):
        SegmentEvidence.model_validate(evidence(keyframes_ms=[43100.5]))


@pytest.mark.parametrize("changes", [
    {"source": "gemini"},
    {"segment_id": "s001"},
    {"segment_id": f"{PREFIX}-001"},
    {"score": 1.2},
    {"score": 0.99, "score_max": 0.98},
    {"score": None},
    {"threshold": None},
    {"confidence": 0.9},  # SCHEMA에 없는 필드
])
def test_rejects_invalid_cnn_segments(changes):
    with pytest.raises(ValidationError):
        DetectedSegment.model_validate(cnn_segment(**changes))


@pytest.mark.parametrize("field", ["score", "score_max", "threshold"])
def test_vendor_segments_have_no_scores(field):
    assert DetectedSegment.model_validate(vendor_segment()).score is None
    with pytest.raises(ValidationError, match="vendor"):
        DetectedSegment.model_validate(vendor_segment(**{field: 0.5}))


def test_to_hazard_converts_to_existing_contract():
    hazard = DetectedSegment.model_validate(cnn_segment()).to_hazard()
    assert hazard == Hazard(start_ms=42000, end_ms=51300, risk_types=["정적 공간 패턴"])


# --- 근거 -----------------------------------------------------------------------------------

def test_evidence_defaults_to_null_and_sorts_keyframes():
    empty = SegmentEvidence()
    assert empty.model_dump() == dict.fromkeys(SegmentEvidence.model_fields)
    assert SegmentEvidence.model_validate(evidence(keyframes_ms=[49200, 43100, 46700])).keyframes_ms == [43100, 46700, 49200]


@pytest.mark.parametrize("changes", [
    {"transcript": ""},
    {"transcript": "   "},
    {"scene": {"text": "", "backend": "gemini", "model": "m", "low_info": True}},
    {"adjacent": {"prev": [""], "next": []}},
    {"keyframes_ms": []},
    {"keyframes_ms": [43100, 43100, 46700]},
    {"keyframe_quality": [{"ms": 1, "luma_mean": 0.4, "saturated_ratio": 0.0, "sharpness": 1.0}]},
    {"gradcam": [{"ms": 46700, "bbox": [0.6, 0.2, 0.5, 0.6], "concentration": 0.7}]},
    {"gradcam": [{"ms": 46700, "bbox": [0.1, 0.2, 0.0, 0.6], "concentration": 0.7}]},
    {"measurement": {"area_pct": 140, "pairs": 12, "cpd": 3.2, "source": "vendor-vdcorefs"}},
    {"scene": {"text": "장면", "backend": "claude", "model": "m", "low_info": False}},
])
def test_rejects_invalid_evidence(changes):
    with pytest.raises(ValidationError):
        SegmentEvidence.model_validate(evidence(**changes))


def test_keyframes_must_lie_inside_segment():
    SegmentRecord.model_validate(record(cnn_segment(), {"keyframes_ms": [42000, 51299]}))
    for outside in (41999, 51300):
        with pytest.raises(ValidationError, match="키프레임"):
            SegmentRecord.model_validate(record(cnn_segment(), {"keyframes_ms": [outside]}))


# --- 게이트·자막·캐시 행 -----------------------------------------------------------------------

def test_gate_reasons_are_canonical_and_match_uncertain():
    decision = GateDecision.model_validate(gate(True, ["VLM_LOW_INFO", "SCORE_MARGIN", "VLM_LOW_INFO"]))
    assert decision.reasons == ["SCORE_MARGIN", "VLM_LOW_INFO"]
    for bad in (gate(True, []), gate(False, ["OOD"]), gate(True, ["MAYBE"]),
                {**gate(), "config_hash": "65E42E097069"}, {**gate(), "config_hash": "abc"}):
        with pytest.raises(ValidationError):
            GateDecision.model_validate(bad)


def test_gate_criteria_record():
    """NEAR_CRITERIA 기준 비교 기록(V2.5 M5). M5 이전에 저장한 기록(criteria 없음)도 그대로 읽힌다."""
    assert GateDecision.model_validate(gate()).criteria is None
    check = {"measure": "pattern_area", "criterion": "pattern_area_min", "value": 0.41, "threshold": 0.4, "near": True}
    decision = GateDecision.model_validate({**gate(True, ["NEAR_CRITERIA"]),
                                            "criteria": {"status": "compared", "checks": [check]}})
    assert decision.criteria.near_checks()[0].value == 0.41 and decision.reasons == ["NEAR_CRITERIA"]
    for status in ("no_measurement", "no_criteria", "not_comparable"):
        assert GateDecision.model_validate({**gate(), "criteria": {"status": status}}).criteria.checks == []
    for bad in ({"status": "compared"}, {"status": "not_comparable", "checks": [check]}, {"status": "close"},
                {"status": "compared", "checks": [{**check, "value": float("nan")}]},
                {"status": "compared", "checks": [{**check, "measure": "Pattern Area"}]}):
        with pytest.raises(ValidationError):
            GateDecision.model_validate({**gate(), "criteria": bad})


def test_skip_subtitle_rejects_unknown_source_and_blank_lines():
    base = {"scene_line": "장면", "reason_line": "이유", "warning_line": "경고", "source": "agent", "low_info": True}
    SkipSubtitle.model_validate(base)
    missing_warning = {key: value for key, value in base.items() if key != "warning_line"}
    for bad in ({**base, "source": "llm"}, {**base, "scene_line": " "}, {**base, "reason_line": ""},
                {**base, "warning_line": "\t "}, missing_warning):
        with pytest.raises(ValidationError):
            SkipSubtitle.model_validate(bad)


def test_record_rejects_foreign_segment_and_naive_time():
    with pytest.raises(ValidationError, match="segment_id"):
        SegmentRecord.model_validate(record(cnn_segment(segment_id="ffffffffffff-s001")))
    with pytest.raises(ValidationError, match="UTC"):
        SegmentRecord.model_validate(record(cnn_segment(), created_at=datetime(2026, 12, 3, 7, 0)))
    with pytest.raises(ValidationError):
        SegmentRecord.model_validate({**record(cnn_segment()), "media_id": "a"})
    kst = SegmentRecord.model_validate(record(cnn_segment(),
                                              created_at=CREATED.astimezone(timezone(timedelta(hours=9)))))
    assert kst.created_at == CREATED and kst.created_at.tzinfo == timezone.utc


def test_pipeline_result_rejects_inconsistent_payloads():
    good = full_result().model_dump()
    first = good["segments"][0]
    cases = [
        {**good, "uncertain_ratio": 0.0},
        {**good, "media_id": "f" * 64},
        {**good, "segments": [first, first]},
        {**good, "segments": [{**first, "pipeline_version": "gated-v2"}, good["segments"][1]]},
    ]
    for case in cases:
        with pytest.raises(ValidationError):
            PipelineResult.model_validate(case)
    with pytest.raises(ValidationError, match="길이"):
        PipelineResult.assemble(warning(duration_ms=52000),
                                [SegmentRecord.model_validate(record(cnn_segment(start_ms=50000, end_ms=53000)))])
