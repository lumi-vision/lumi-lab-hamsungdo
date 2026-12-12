"""Phase 4 불확실 게이트 테스트: 트리거별 경계값, 꺼진 트리거 미실행, 판정 불변."""

import math
import unicodedata

import pytest
import yaml

from cnn_profile import cnn_profile_data, load_cnn_config
from core.explanation import gate as gate_module
from core.explanation.config import PipelineConfig, load_config
from core.explanation.contracts import (
    REASON_CODES, DetectedSegment, GradcamRegion, KeyframeQuality, PatternMeasurement, SceneDescription,
    SegmentEvidence,
)
from core.explanation.detectors.cnn_adapter import FrameProbabilities, segments_from_probabilities
from core.explanation.gate import (
    GateError, UncertaintyGate, criteria_comparison, explanation_overlap, ood_score, threshold_crossings,
)
from core.explanation.hazard_subtitles.detector import REVISION

MEDIA = "0123456789abcdef" * 4
PREFIX = MEDIA[:12]
CNN_MODEL = {"name": "resnet18_trunc6", "version": "bf807e4aca47"}
ALL_TRIGGERS = list(REASON_CODES)
KEYFRAMES = [1100, 1500, 1900]


def gate_config(tmp_path, enabled=None, **overrides):
    """CNN 설정(기본 + pipeline.cnn.yaml)을 고쳐 임시 파일로 읽는다(설정 해시도 실제 파일 기준으로 계산된다).

    CNN 트리거 설정은 V2.5 기본 설정에 없고 CNN 확장 프로필에만 있으므로, 트리거 경계 검사는 그 설정을 바탕으로 한다.
    """
    data = cnn_profile_data()
    if enabled is not None:
        data["uncertainty_gate"]["enabled"] = list(enabled)
    for trigger, values in overrides.items():
        data["uncertainty_gate"][trigger].update(values)
    path = tmp_path / f"gate-{len(list(tmp_path.iterdir()))}.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return load_config(path)


def cnn(score=0.9, *, threshold=0.5, values=None, class_means=None):
    extra = {}
    if values is not None:
        extra["frame_probs"] = {"fps": 5.0, "start_ms": 1000, "values": values}
    if class_means is not None:
        extra["class_means"] = class_means
    return DetectedSegment(segment_id=f"{PREFIX}-s001", start_ms=1000, end_ms=2000, hazard_type="정적 공간 패턴",
                           source="cnn", model=CNN_MODEL, score=score, score_max=max(score, 0.95),
                           threshold=threshold, model_extra=extra)


def vendor(hazard="휘도 플래시"):
    return DetectedSegment(segment_id=f"{PREFIX}-s002", start_ms=1000, end_ms=2000, hazard_type=hazard,
                           source="vendor", model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION},
                           model_extra={"measurements": [{"channel": "lum", "transitions": 5}]})


def evidence(*, scene="무대 위에서 가수가 노래한다.", low_info=False, saturation=(0.0, 0.1, 0.05),
             measurement=None, boxes=None):
    keyframes = KEYFRAMES[:len(saturation)]
    return SegmentEvidence(
        keyframes_ms=keyframes,
        keyframe_quality=[KeyframeQuality(ms=ms, luma_mean=0.4, saturated_ratio=ratio, sharpness=80.0)
                          for ms, ratio in zip(keyframes, saturation)],
        measurement=measurement,
        gradcam=None if boxes is None else [GradcamRegion(ms=ms, bbox=box, concentration=0.5)
                                             for ms, box in zip(keyframes, boxes)],
        scene=None if scene is None else SceneDescription(text=scene, backend="fake", model="fake-vlm",
                                                          low_info=low_info),
    )


def pattern(area_pct=40.0, pairs=6):
    return PatternMeasurement(area_pct=area_pct, pairs=pairs, cpd=2.5, source=f"vendor-vdcorefs@{REVISION[:12]}")


ENGINE_11 = {"name": "lumi-1.1", "version": "d7b1e87"}
CRITERIA_11 = {"pattern_area_min": 0.40, "pattern_min_pairs": 6, "pattern_cpd_min": 1.0, "pattern_cpd_max": 10.0,
               "dynamic_pattern_area_min": 0.25}    # 02 §4 예 (1.1 PSEConfig)


def engine_segment(hazard="정적 공간 패턴", *, area=(0.6,) * 5, pairs=None, criteria=CRITERIA_11, frames=True):
    """detections로 받은 루미 1.1 구간: 구간 프레임 측정(model_extra.frame_measurements)과 같은 버전 기준값."""
    count = len(area)
    extra = {}
    if frames:
        extra["frame_measurements"] = {"frame_ms": [1000 + 100 * i for i in range(count)], "pattern_area": list(area),
                                       "pattern_pairs": list(pairs if pairs is not None else [12] * count),
                                       "pattern_cpd": [3.0] * count}
    if criteria is not None:
        extra["criteria"] = dict(criteria)
    return DetectedSegment(segment_id=f"{PREFIX}-s003", start_ms=1000, end_ms=2000, hazard_type=hazard,
                           source="vendor", model=ENGINE_11, model_extra=extra)


GOOD = evidence()


def reasons(gate, segment, ev=GOOD):
    return gate.evaluate(segment, ev).reasons


# --- 기본 설정 -------------------------------------------------------------------------------------------

def test_default_gate_enables_vlm_low_info_and_near_criteria_only():
    # V2.5(docs/spec 08 §1): CNN 트리거는 꺼 둔다. 점수 경계에 걸린 CNN 구간이 들어와도 SCORE_MARGIN을 붙이지 않는다.
    config = load_config()
    assert config.uncertainty_gate.enabled == ["VLM_LOW_INFO", "NEAR_CRITERIA"]
    gate = UncertaintyGate(config)
    assert gate.enabled == ("VLM_LOW_INFO", "NEAR_CRITERIA") and math.isnan(gate.ood_cutoff)
    decision = gate.evaluate(cnn(0.55), GOOD)
    assert decision.uncertain is False and decision.reasons == [] and decision.config_hash == config.config_hash
    assert decision.criteria is None              # CNN 구간은 NEAR_CRITERIA 대상이 아니다(규칙 엔진 판정만)
    assert UncertaintyGate(load_cnn_config()).evaluate(cnn(0.55), GOOD).reasons == ["SCORE_MARGIN"]


def test_trigger_registry_covers_every_reason_code():
    assert tuple(gate_module.TRIGGERS) == REASON_CODES


# --- SCORE_MARGIN ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("score, threshold, expected", [
    (0.6, 0.5, True),      # |0.6 - 0.5| = margin (경계 포함)
    (0.4, 0.5, True),
    (0.8, 0.7, True),      # 부동소수로 0.10000000000000009가 되어도 경계로 본다
    (0.5, 0.5, True),
    (0.6001, 0.5, False),
    (0.3999, 0.5, False),
    (0.95, 0.5, False),
])
def test_score_margin_boundary(score, threshold, expected):
    gate = UncertaintyGate(load_cnn_config())
    assert (reasons(gate, cnn(score, threshold=threshold)) == ["SCORE_MARGIN"]) is expected


def test_score_margin_follows_config(tmp_path):
    gate = UncertaintyGate(gate_config(tmp_path, SCORE_MARGIN={"margin": 0.3}))
    assert reasons(gate, cnn(0.8)) == ["SCORE_MARGIN"] and reasons(gate, cnn(0.81)) == []


def test_vendor_segments_are_not_score_margin_targets():
    gate = UncertaintyGate(load_cnn_config())
    for hazard in ("휘도 플래시", "정적 공간 패턴"):
        assert reasons(gate, vendor(hazard)) == []


# --- VLM_LOW_INFO ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("ev, expected", [
    (evidence(scene=None), True),                                         # 장면 설명 실패·미수집
    (evidence(low_info=True), True),
    (evidence(scene="화면이 하얗게 날아가 내용을 확인하기 어려움"), True),
    (evidence(scene="Scene is UNCLEAR due to glare"), True),              # 영어 키워드는 대소문자 무시
    (evidence(scene=unicodedata.normalize("NFD", "불분명한 실내 장면")), True),  # 한글 정규화 차이 무시
    (evidence(saturation=(0.85, 0.95)), True),                            # 평균 0.9 = 경계(포함)
    (evidence(saturation=(1.0,)), True),
    (evidence(saturation=(0.88, 0.9)), False),                            # 평균 0.89
    (evidence(saturation=(0.0,), scene="분명하게 보이는 거리 풍경"), False),  # "불분명"이 아님
    (SegmentEvidence(scene=SceneDescription(text="거리 풍경", backend="fake", model="fake-vlm", low_info=False)),
     False),                                                              # 품질 기록이 없으면 포화 조건은 건너뜀
])
def test_vlm_low_info_boundary(ev, expected):
    gate = UncertaintyGate(load_config())
    assert (reasons(gate, cnn(0.9), ev) == ["VLM_LOW_INFO"]) is expected


def test_vlm_low_info_applies_to_vendor_segments_and_follows_config(tmp_path):
    assert reasons(UncertaintyGate(load_config()), vendor(), evidence(low_info=True)) == ["VLM_LOW_INFO"]
    gate = UncertaintyGate(gate_config(tmp_path, VLM_LOW_INFO={"luma_saturated_ratio": 0.5,
                                                               "keywords": ["흐릿"]}))
    assert reasons(gate, cnn(0.9), evidence(saturation=(0.5,))) == ["VLM_LOW_INFO"]
    assert reasons(gate, cnn(0.9), evidence(scene="흐릿한 실내")) == ["VLM_LOW_INFO"]
    assert reasons(gate, cnn(0.9), evidence(scene="불분명한 실내")) == []  # 키워드 목록을 바꾸면 기본 키워드는 빠진다


# --- TEMPORAL_FLIP ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("values, crossings", [
    ([0.6, 0.4, 0.6], 2),
    ([0.6, 0.4, 0.4], 1),
    ([0.5, 0.49, 0.5], 2),     # 값 >= threshold를 "넘음"으로 본다(구간 집계와 같음)
    ([0.5, 0.5, 0.5], 0),
    ([0.9], 0),
    ([0.9, 0.1, 0.9, 0.1], 3),
])
def test_threshold_crossings(values, crossings):
    assert threshold_crossings(cnn(0.9, values=values)) == crossings


def test_temporal_flip_boundary(tmp_path):
    gate = UncertaintyGate(gate_config(tmp_path, ["TEMPORAL_FLIP"]))
    assert reasons(gate, cnn(0.9, values=[0.6, 0.4, 0.6])) == ["TEMPORAL_FLIP"]   # 2회 = min_crossings
    assert reasons(gate, cnn(0.9, values=[0.6, 0.4, 0.4])) == []
    assert reasons(gate, cnn(0.9)) == [] and reasons(gate, vendor()) == []        # 시계열이 없으면 대상 아님
    stricter = UncertaintyGate(gate_config(tmp_path, ["TEMPORAL_FLIP"], TEMPORAL_FLIP={"min_crossings": 3}))
    assert reasons(stricter, cnn(0.9, values=[0.6, 0.4, 0.6])) == []
    assert reasons(stricter, cnn(0.9, values=[0.9, 0.1, 0.9, 0.1])) == ["TEMPORAL_FLIP"]


@pytest.mark.parametrize("frame_probs", [{"fps": 5}, {"values": "0.5"}, {"values": [0.5, "x"]},
                                         {"values": [0.5, float("nan")]}, [0.5, 0.6]])
def test_malformed_frame_probs_stop_instead_of_guessing(frame_probs):
    segment = cnn(0.9).model_copy(update={"extra": {"frame_probs": frame_probs}})
    with pytest.raises(GateError):
        threshold_crossings(segment)


def test_temporal_flip_reads_cnn_adapter_output(tmp_path):
    # 5fps에서 0.6s 안 구간이 병합 간격(300ms) 이하로 끊겼다가 이어지는 확률 시계열
    config = gate_config(tmp_path, ["TEMPORAL_FLIP"])
    classes = config.cnn.class_names
    static = [0.1, 0.9, 0.9, 0.2, 0.9, 0.9, 0.1]
    rows = [[round(1 - p, 6)] + [0.0] * 6 + [p] for p in static]
    payload = {"model": CNN_MODEL, "class_names": list(classes), "sample_fps": config.cnn.sample_fps,
               "duration_ms": 1400, "device": "cpu", "times_ms": [i * 200 for i in range(len(static))], "probs": rows}
    frames = FrameProbabilities.from_worker(payload, tuple(classes))
    (segment,) = segments_from_probabilities(MEDIA, frames, config)
    assert threshold_crossings(segment) == 2
    assert reasons(UncertaintyGate(config), segment) == ["TEMPORAL_FLIP"]


# --- EXPLANATION_MISMATCH --------------------------------------------------------------------------------

@pytest.mark.parametrize("measurement, boxes, overlap", [
    (pattern(40.0), [(0.0, 0.0, 0.2, 0.2)], 0.1),            # 0.04 / 0.40
    (pattern(4.0), [(0.0, 0.0, 1.0, 0.5)], 0.08),            # 0.04 / 0.50 (CAM 영역이 더 넓은 경우)
    (pattern(40.0, pairs=0), [(0.0, 0.0, 0.8, 0.5)], 0.0),   # 측정이 무늬를 찾지 못함
    (pattern(0.0, pairs=3), [(0.0, 0.0, 0.8, 0.5)], 0.0),
    (pattern(50.0), [(0, 0, 0.1, 0.1), (0, 0, 0.5, 1.0), (0, 0, 0.6, 1.0)], 0.5 / 0.6),  # [0.02, 1.0, 0.833]의 중앙값
])
def test_explanation_overlap(measurement, boxes, overlap):
    assert explanation_overlap(evidence(measurement=measurement, boxes=boxes)) == pytest.approx(overlap)


def test_explanation_mismatch_boundary(tmp_path):
    gate = UncertaintyGate(gate_config(tmp_path, ["EXPLANATION_MISMATCH"]))

    def check(measurement, boxes):
        return reasons(gate, cnn(0.9), evidence(measurement=measurement, boxes=boxes)) == ["EXPLANATION_MISMATCH"]

    assert check(pattern(40.0), [(0.0, 0.0, 0.2, 0.2)]) is False          # 0.1 = min_bbox_overlap (통과)
    assert check(pattern(40.0), [(0.0, 0.0, 0.2, 0.19)]) is True          # 0.095
    assert check(pattern(4.0), [(0.0, 0.0, 1.0, 0.5)]) is True            # 0.08
    assert check(pattern(40.0, pairs=0), [(0.0, 0.0, 0.8, 0.5)]) is True  # CNN은 패턴, 측정은 무늬 없음
    assert check(pattern(40.0), [(0, 0, 0.1, 0.1), (0, 0, 0.1, 0.1), (0, 0, 0.8, 0.5)]) is True    # 중앙값 0.025
    assert check(pattern(40.0), [(0, 0, 0.1, 0.1), (0, 0, 0.8, 0.5), (0, 0, 0.8, 0.5)]) is False   # 중앙값 0.8
    # Grad-CAM이나 측정이 없으면 비교할 수 없으므로 대상이 아니다.
    assert check(None, [(0.0, 0.0, 0.1, 0.1)]) is False and check(pattern(40.0, pairs=0), None) is False
    looser = UncertaintyGate(gate_config(tmp_path, ["EXPLANATION_MISMATCH"],
                                         EXPLANATION_MISMATCH={"min_bbox_overlap": 0.05}))
    assert reasons(looser, cnn(0.9), evidence(measurement=pattern(40.0), boxes=[(0, 0, 0.2, 0.19)])) == []


# --- OOD -------------------------------------------------------------------------------------------------

UNIFORM = {name: 0.125 for name in load_cnn_config().cnn.class_names}
CONFIDENT = {name: (0.93 if name == "정적 공간 패턴" else 0.01) for name in load_cnn_config().cnn.class_names}


def test_ood_score_is_normalized_entropy():
    assert ood_score(cnn(0.9, class_means=UNIFORM)) == pytest.approx(1.0)
    assert 0 < ood_score(cnn(0.9, class_means=CONFIDENT)) < 0.3
    assert ood_score(cnn(0.9, class_means={"안전": 0.0, "정적 공간 패턴": 1.0})) == 0.0
    assert ood_score(cnn(0.9)) is None and ood_score(vendor()) is None
    for bad in ({"안전": 1.0}, {"안전": -0.1, "정적 공간 패턴": 1.1}, {"안전": "x", "정적 공간 패턴": 1.0}, [0.5, 0.5]):
        with pytest.raises(GateError):
            ood_score(cnn(0.9).model_copy(update={"extra": {"class_means": bad}}))


def test_ood_needs_calibration_reference_when_enabled(tmp_path):
    config = gate_config(tmp_path, ["OOD"])
    for reference in (None, []):
        with pytest.raises(GateError, match="기준 분포"):
            UncertaintyGate(config, ood_reference=reference)
    for reference in ([0.2, 1.5], [0.2, float("nan")]):
        with pytest.raises(GateError):
            UncertaintyGate(config, ood_reference=reference)
    UncertaintyGate(load_config(), ood_reference=None)   # 꺼져 있으면 기준 분포가 필요 없다


def test_ood_boundary(tmp_path):
    config = gate_config(tmp_path, ["OOD"])
    reference = [i / 100 for i in range(101)]
    gate = UncertaintyGate(config, ood_reference=reference)
    assert gate.ood_cutoff == pytest.approx(0.95)
    assert reasons(gate, cnn(0.9, class_means=UNIFORM)) == ["OOD"]
    assert reasons(gate, cnn(0.9, class_means=CONFIDENT)) == []
    assert reasons(gate, vendor()) == []
    score = ood_score(cnn(0.9, class_means=CONFIDENT))
    assert reasons(UncertaintyGate(config, ood_reference=[score]), cnn(0.9, class_means=CONFIDENT)) == ["OOD"]
    assert reasons(UncertaintyGate(config, ood_reference=[score + 0.001]), cnn(0.9, class_means=CONFIDENT)) == []
    lower = UncertaintyGate(gate_config(tmp_path, ["OOD"], OOD={"percentile": 50}), ood_reference=reference)
    assert lower.ood_cutoff == pytest.approx(0.5)


# --- NEAR_CRITERIA (08 §1.1, G05) ---------------------------------------------------------------------------

def near(segment, ev=GOOD, config=None):
    decision = UncertaintyGate(config or load_config()).evaluate(segment, ev)
    assert (decision.reasons == ["NEAR_CRITERIA"]) is bool(decision.criteria and decision.criteria.near_checks())
    return decision


@pytest.mark.parametrize("value, expected", [
    (0.44, True),      # 기준 40%의 +10% (경계 포함, 부동소수 오차 보정)
    (0.36, True),      # -10%: 중앙값이 기준보다 조금 낮아도 근처다(판정은 그대로)
    (0.40, True),
    (0.4401, False),
    (0.3599, False),
    (0.60, False),
])
def test_static_area_near_criteria_boundary(value, expected):
    decision = near(engine_segment(area=[value] * 5))
    area = decision.criteria.checks[0]
    assert (area.measure, area.criterion, area.threshold) == ("pattern_area", "pattern_area_min", 0.40)
    assert area.value == pytest.approx(value) and area.near is expected
    assert decision.criteria.status == "compared" and decision.criteria.checks[1].near is False   # 12쌍은 멀다


@pytest.mark.parametrize("pairs, representative, expected", [
    ([6, 6], 6, True), ([7, 7], 7, True), ([6, 7], 6.5, True),   # 정수 측정은 기준값 ~ 기준값 + 1 (명세 예 6 → 6~7)
    ([8, 8], 8, False), ([5, 5], 5, False), ([12, 12], 12, False),
])
def test_integer_pairs_near_criteria(pairs, representative, expected):
    decision = near(engine_segment(area=[0.6, 0.6], pairs=pairs))
    count = decision.criteria.checks[1]
    assert (count.measure, count.criterion, count.value) == ("pattern_pairs", "pattern_min_pairs", representative)
    assert count.near is expected and ("NEAR_CRITERIA" in decision.reasons) is expected


def test_representative_value_is_the_frame_median():
    # 중앙값 0.42(근처). 평균(0.444)이었다면 기준 밖이다. 값이 없는 프레임(null)은 빼고 센다.
    assert near(engine_segment(area=[0.0, 0.0, 0.42, 0.9, 0.9])).reasons == ["NEAR_CRITERIA"]
    decision = near(engine_segment(area=[None, 0.41, None], pairs=[None, 12, None]))
    assert decision.criteria.checks[0].value == pytest.approx(0.41) and decision.reasons == ["NEAR_CRITERIA"]


def test_dynamic_pattern_compares_area_with_its_own_criterion():
    decision = near(engine_segment("동적 공간 패턴", area=[0.26] * 3, pairs=[6] * 3))
    (area,) = decision.criteria.checks            # 동적 공간 패턴은 면적만 비교한다(명암 쌍 6은 보지 않음)
    assert (area.criterion, area.threshold, area.near) == ("dynamic_pattern_area_min", 0.25, True)
    # 같은 41%라도 정적 기준(40%)이 아니라 동적 기준(25%)과 비교한다.
    assert near(engine_segment("동적 공간 패턴", area=[0.41] * 3)).reasons == []


@pytest.mark.parametrize("segment, ev, status", [
    (engine_segment(frames=False), GOOD, "no_measurement"),
    (engine_segment(frames=False, criteria=None), GOOD, "no_criteria"),
    (engine_segment(area=[None] * 3, pairs=[None] * 3), GOOD, "no_measurement"),
    (engine_segment(criteria={"pattern_cpd_min": 1.0}), GOOD, "no_criteria"),
    # V04·G05: 1.1이 판정했는데 같은 버전 측정이 없어 A1으로 잰 값(41%, 기준 근처)뿐 → 비교하지 않는다.
    (engine_segment(frames=False), evidence(measurement=pattern(41.0, pairs=6)), "not_comparable"),
    # 내장 A1 엔진이 판정한 구간(PySide6 경로)의 A1 측정은 같은 엔진이지만 같은 버전 기준값이 없다.
    (vendor("정적 공간 패턴"), evidence(measurement=pattern(41.0, pairs=6)), "no_criteria"),
])
def test_without_same_version_measurement_or_criteria_the_trigger_is_not_judged(segment, ev, status):
    decision = near(segment, ev)
    assert decision.criteria.status == status and decision.criteria.checks == []
    assert decision.reasons == [] and decision.uncertain is False     # 판단하지 않음(미확보로 기록)


def test_near_criteria_targets_only_rule_engine_pattern_types(tmp_path):
    gate = UncertaintyGate(load_config())
    assert gate.evaluate(vendor("휘도 플래시"), GOOD).criteria is None           # 플래시·연장은 아직 대상 아님(R3)
    assert gate.evaluate(cnn(0.9), evidence(measurement=pattern(41.0))).criteria is None   # CNN 판정은 대상 아님
    static_only = UncertaintyGate(gate_config(tmp_path, ["NEAR_CRITERIA"],
                                              NEAR_CRITERIA={"types": ["정적 공간 패턴"]}))
    assert static_only.evaluate(engine_segment("동적 공간 패턴", area=[0.26] * 3), GOOD).criteria is None
    assert UncertaintyGate(gate_config(tmp_path, ["VLM_LOW_INFO"])).evaluate(
        engine_segment(area=[0.41] * 3), GOOD).criteria is None                   # 꺼져 있으면 기록도 없다


def test_near_criteria_margin_follows_config(tmp_path):
    wider = gate_config(tmp_path, ["NEAR_CRITERIA"], NEAR_CRITERIA={"relative_margin": 0.2})
    assert near(engine_segment(area=[0.47] * 3), config=wider).reasons == ["NEAR_CRITERIA"]   # 40% ± 8%
    assert near(engine_segment(area=[0.47] * 3)).reasons == []


@pytest.mark.parametrize("extra", [
    {"frame_measurements": "x", "criteria": CRITERIA_11},
    {"frame_measurements": {"pattern_area": [0.4, "x"]}, "criteria": CRITERIA_11},
    {"frame_measurements": {"pattern_area": [0.4]}, "criteria": {"pattern_area_min": "0.4"}},
    {"frame_measurements": {"pattern_area": [0.4]}, "criteria": [0.4]},
])
def test_malformed_engine_values_stop_instead_of_guessing(extra):
    segment = engine_segment().model_copy(update={"extra": extra})
    with pytest.raises(GateError):
        criteria_comparison(segment, GOOD, load_config().uncertainty_gate.NEAR_CRITERIA)


# --- 꺼진 트리거는 실행하지 않는다 -----------------------------------------------------------------------------

def worst_case():
    """모든 트리거가 켜질 만한 구간과 근거."""
    segment = cnn(0.55, values=[0.6, 0.4, 0.6], class_means=UNIFORM)
    ev = evidence(low_info=True, saturation=(1.0,), measurement=pattern(40.0, pairs=0), boxes=[(0, 0, 0.5, 0.5)])
    return segment, ev


def test_disabled_triggers_are_never_called(monkeypatch, tmp_path):
    called = []
    for code in REASON_CODES:
        def recorder(gate, segment, ev, code=code):
            called.append(code)
            return True
        monkeypatch.setitem(gate_module.TRIGGERS, code, recorder)
    segment, ev = worst_case()
    # V2.5 기본 설정: 모든 트리거가 걸릴 만한 구간이어도 CNN 트리거는 호출조차 하지 않는다.
    assert UncertaintyGate(load_config()).evaluate(segment, ev).reasons == ["VLM_LOW_INFO", "NEAR_CRITERIA"]
    assert called == ["VLM_LOW_INFO", "NEAR_CRITERIA"]
    called.clear()
    assert UncertaintyGate(load_cnn_config()).evaluate(segment, ev).reasons == ["SCORE_MARGIN", "VLM_LOW_INFO",
                                                                               "NEAR_CRITERIA"]
    assert called == ["SCORE_MARGIN", "VLM_LOW_INFO", "NEAR_CRITERIA"]
    called.clear()
    assert UncertaintyGate(gate_config(tmp_path, [])).evaluate(segment, ev).uncertain is False
    assert called == []
    called.clear()
    gate = UncertaintyGate(gate_config(tmp_path, ["OOD", "TEMPORAL_FLIP"]), ood_reference=[0.5])
    assert gate.evaluate(segment, ev).reasons == ["TEMPORAL_FLIP", "OOD"]
    assert called == ["TEMPORAL_FLIP", "OOD"]


def test_disabled_trigger_errors_cannot_surface(monkeypatch):
    def broken(gate, segment, ev):
        raise AssertionError("꺼진 트리거가 실행되었습니다.")

    for code in ("SCORE_MARGIN", "TEMPORAL_FLIP", "EXPLANATION_MISMATCH", "OOD"):
        monkeypatch.setitem(gate_module.TRIGGERS, code, broken)
    segment, ev = worst_case()
    assert UncertaintyGate(load_config()).evaluate(segment, ev).reasons == ["VLM_LOW_INFO"]


def test_all_triggers_on_worst_case(tmp_path):
    segment, ev = worst_case()
    config = gate_config(tmp_path, list(reversed(ALL_TRIGGERS)))      # 설정 순서와 무관하게 사유 순서는 고정
    gate = UncertaintyGate(config, ood_reference=[0.5])
    decision = gate.evaluate(segment, ev)
    # CNN 구간은 NEAR_CRITERIA 대상이 아니다. 나머지 사유는 모두 붙는다.
    assert decision.uncertain is True and decision.reasons == [code for code in ALL_TRIGGERS if code != "NEAR_CRITERIA"]
    assert decision.config_hash == config.config_hash != load_config().config_hash
    # 규칙 엔진 구간은 VLM_LOW_INFO와 NEAR_CRITERIA가 함께 붙을 수 있다(사유는 독립).
    near = gate.evaluate(engine_segment(area=[0.41] * 5), evidence(low_info=True))
    assert near.reasons == ["VLM_LOW_INFO", "NEAR_CRITERIA"]


# --- 판정 불변·설정 ---------------------------------------------------------------------------------------

def test_gate_never_changes_detection(tmp_path):
    segment, ev = worst_case()
    before_segment, before_evidence = segment.model_dump(by_alias=True), ev.model_dump()
    decision = UncertaintyGate(gate_config(tmp_path, ALL_TRIGGERS), ood_reference=[0.5]).evaluate(segment, ev)
    assert decision.uncertain is True
    assert segment.model_dump(by_alias=True) == before_segment and ev.model_dump() == before_evidence
    # 판정 필드(구간·유형·점수)를 돌려주지 않는다. criteria는 기준 비교 기록일 뿐이다.
    assert set(decision.model_dump()) == {"uncertain", "reasons", "config_hash", "criteria"}
    near = engine_segment(area=[0.41] * 5)
    before = near.model_dump(by_alias=True)
    assert UncertaintyGate(load_config()).evaluate(near, GOOD).reasons == ["NEAR_CRITERIA"]
    assert near.model_dump(by_alias=True) == before                   # NEAR_CRITERIA도 판정을 바꾸지 않는다


def test_gate_requires_hashed_config():
    unhashed = PipelineConfig.model_validate(load_config().model_dump(by_alias=True))
    assert unhashed.config_hash == ""
    with pytest.raises(GateError, match="설정 해시"):
        UncertaintyGate(unhashed)
