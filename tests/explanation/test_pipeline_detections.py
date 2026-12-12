"""V2.5 M2 탐지 결과 입력(detections) 테스트: 계약, vendor 어댑터, 측정 우선순위, 캐시 키, 엔진 버전 분리(V01).

완료 조건(docs/spec 07 §2 M2): 같은 입력으로 vendor 엔진이 다시 돌지 않음, V01.
실제 vendor 엔진·VLM 없이 돈다(합성 영상, 가짜 VLM, 실행되면 실패하는 탐지기·측정 워커).
"""

import asyncio
import copy

import pytest
from pydantic import ValidationError

from core.explanation.config import load_config
from core.explanation.contracts import (
    HAZARD_TYPES, Detections, PatternMeasurement, PipelineResult, SceneDescription, SegmentEvidence,
    engine_hazard_types,
)
from core.explanation.detectors.vendor_adapter import DetectionsInput, segments_from_detections
from core.explanation.gate import UncertaintyGate
from core.explanation.orchestrator import PipelineOrchestrator
from core.explanation.subtitles import REASON_TEMPLATES
from core.explanation.tools import EvidenceError, measure as measure_module
from core.explanation.tools.measure import engine_measurement, measure_pattern
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from core.explanation.hazard_subtitles.detector import REVISION
from shared import config as shared_config
from shared.config import PROJECT_ROOT, Settings

MEDIA = "0123456789abcdef" * 4
ENGINE_11 = {"model_id": "lumi-partial-1-1", "name": "lumi-1.1", "version": "d7b1e87",
             "hazard_types_supported": list(HAZARD_TYPES), "viewing": {"profile": "laptop", "l_max_cd_m2": 200.0}}
ENGINE_10 = {"model_id": "lumi-partial-b2", "name": "lumi-1.0", "version": "8f70d41",
             "hazard_types_supported": list(engine_hazard_types("lumi-1.0"))}
STATIC = {"start_ms": 500, "end_ms": 1500, "hazard_type": "정적 공간 패턴"}
FLASH = {"start_ms": 1700, "end_ms": 2600, "hazard_type": "휘도 플래시", "peak_risk": {"calibrated": 0.71}}


def measurements() -> dict:
    """0~2900ms를 100ms 간격으로. 정적 패턴 구간(500~1500) 안에서만 무늬가 잡힌다."""
    frame_ms = list(range(0, 3000, 100))
    inside = [500 <= ms < 1500 for ms in frame_ms]
    return {"frame_ms": frame_ms,
            "pattern_area": [(0.40 if ms % 200 else 0.50) if hit else 0.0 for ms, hit in zip(frame_ms, inside)],
            "pattern_pairs": [7 if hit else 0 for hit in inside],
            "pattern_cpd": [3.0 if hit else None for hit in inside]}


def detections(engine=None, **changes) -> dict:
    return {"engine": copy.deepcopy(engine or ENGINE_11), "hazard_types_checked": ["휘도 플래시", "정적 공간 패턴"],
            "segments": [dict(STATIC), copy.deepcopy(FLASH)], "measurements": measurements(),
            "criteria": {"pattern_area_min": 0.4, "pattern_min_pairs": 6}, **changes}


# --- 계약 ----------------------------------------------------------------------------------------------------

def test_detections_are_normalized_so_order_does_not_change_the_key():
    data = detections()
    shuffled = detections(hazard_types_checked=["정적 공간 패턴", "휘도 플래시"],
                          segments=[copy.deepcopy(FLASH), dict(STATIC)])
    shuffled["engine"]["hazard_types_supported"] = list(reversed(HAZARD_TYPES))
    first, second = Detections.model_validate(data), Detections.model_validate(shuffled)
    assert [s.hazard_type for s in first.segments] == ["정적 공간 패턴", "휘도 플래시"]
    assert first.hazard_types_checked == ["휘도 플래시", "정적 공간 패턴"]
    assert first == second and first.digest() == second.digest() and len(first.digest()) == 12


@pytest.mark.parametrize("change", [
    lambda d: d.update(engine=ENGINE_11 | {"version": "other"}),
    lambda d: d.update(hazard_types_checked=["휘도 플래시", "정적 공간 패턴", "교집합"]),
    lambda d: d["segments"][1].update(end_ms=2700),
    lambda d: d["measurements"]["pattern_area"].__setitem__(6, 0.9),
    lambda d: d["criteria"].update(pattern_area_min=0.41),
    lambda d: d["engine"]["viewing"].update(l_max_cd_m2=250.0),
])
def test_digest_tracks_every_input(change):
    changed = detections()
    change(changed)
    assert Detections.model_validate(changed).digest() != Detections.model_validate(detections()).digest()


@pytest.mark.parametrize("engine,message", [
    (ENGINE_11 | {"model_id": "lumi-spectral-roi-1-2"}, "model_id"),         # 실험 모델은 판정 권한이 없다
    (ENGINE_11 | {"model_id": "lumi-partial-b2"}, "lumi-1.0"),               # model_id와 이름이 어긋남
    (ENGINE_10 | {"hazard_types_supported": list(HAZARD_TYPES)}, "7종"),      # 1.0은 동적 공간 패턴을 검사하지 않는다
    (ENGINE_11 | {"hazard_types_supported": list(HAZARD_TYPES)[:-1]}, "8종"),
    (ENGINE_11 | {"version": " "}, "version"),
    (ENGINE_11 | {"viewing": {"Profile": "laptop"}}, "viewing"),
])
def test_only_authoritative_engines_with_their_own_types(engine, message):
    with pytest.raises(ValidationError, match=message):
        Detections.model_validate(detections(engine))


def test_lumi10_detections_accept_seven_types():
    # 엔진별 유형 목록은 지식그래프에서 읽는다(K-4): 1.0은 동적 공간 패턴이 없는 7종, 1.1은 8종
    assert engine_hazard_types("lumi-1.0") == tuple(name for name in HAZARD_TYPES if name != "동적 공간 패턴")
    assert engine_hazard_types("lumi-1.1") == HAZARD_TYPES
    data = detections(ENGINE_10)
    assert Detections.model_validate(data).engine.hazard_types_supported == list(engine_hazard_types("lumi-1.0"))
    with pytest.raises(ValidationError, match="검사하지 않는 유형"):
        Detections.model_validate(detections(ENGINE_10, hazard_types_checked=["동적 공간 패턴"], segments=[]))


@pytest.mark.parametrize("changes,message", [
    ({"hazard_types_checked": []}, "hazard_types_checked"),
    ({"hazard_types_checked": ["휘도 플래시", "휘도 플래시"]}, "중복"),
    ({"hazard_types_checked": ["휘도 플래시"]}, "검사하지 않은 유형"),           # 고르지 않은 유형의 구간
    ({"segments": [dict(STATIC), dict(STATIC)]}, "중복"),
    ({"segments": [STATIC | {"end_ms": 500}]}, "end_ms"),
    ({"segments": [STATIC | {"start_ms": 500.0}]}, "start_ms"),                 # 정수 ms만
    ({"segments": [STATIC | {"peak_risk": {"calibrated": float("nan")}}]}, "peak_risk"),
    ({"criteria": {"pattern_area_min": float("inf")}}, "criteria"),
])
def test_invalid_detections_are_rejected(changes, message):
    with pytest.raises(ValidationError, match=message):
        Detections.model_validate(detections(**changes))


@pytest.mark.parametrize("change,message", [
    (lambda m: m.update(frame_ms=list(reversed(m["frame_ms"]))), "오름차순"),
    (lambda m: m["pattern_pairs"].pop(), "길이"),
    (lambda m: m["pattern_area"].__setitem__(0, 1.2), "pattern_area"),        # 면적은 0~1 비율
    (lambda m: m.pop("pattern_cpd"), "pattern_cpd"),
    (lambda m: m.update(dynamic_area=["x"] * len(m["frame_ms"])), "dynamic_area"),
    (lambda m: m.update(DynamicArea=[0.1] * len(m["frame_ms"])), "DynamicArea"),
    (lambda m: m.update(frame_ms=[]), "frame_ms"),
])
def test_invalid_frame_measurements_are_rejected(change, message):
    data = detections()
    change(data["measurements"])
    with pytest.raises(ValidationError, match=message):
        Detections.model_validate(data)


def test_extra_measurement_columns_are_kept():
    data = detections()
    data["measurements"]["dynamic_area"] = [None] * 29 + [0.3]
    parsed = Detections.model_validate(data)
    assert parsed.measurements.columns()["dynamic_area"][-1] == 0.3
    assert "dynamic_area" in parsed.model_dump(mode="json")["measurements"]


# --- vendor 어댑터 ------------------------------------------------------------------------------------------

def test_detections_become_vendor_segments_without_running_the_engine():
    parsed = Detections.model_validate(detections())
    static, flash = segments_from_detections(MEDIA, parsed)
    assert [(s.segment_id, s.hazard_type, s.start_ms, s.end_ms) for s in (static, flash)] == [
        (f"{MEDIA[:12]}-s001", "정적 공간 패턴", 500, 1500), (f"{MEDIA[:12]}-s002", "휘도 플래시", 1700, 2600)]
    for segment in (static, flash):
        assert segment.source == "vendor" and segment.score is None and segment.threshold is None
        assert (segment.model.name, segment.model.version) == ("lumi-1.1", "d7b1e87")
        assert segment.extra["criteria"] == {"pattern_area_min": 0.4, "pattern_min_pairs": 6}
        assert segment.extra["viewing"] == {"profile": "laptop", "l_max_cd_m2": 200.0}
    # 구간 [start_ms, end_ms) 안의 프레임만 담는다.
    assert static.extra["frame_measurements"]["frame_ms"] == list(range(500, 1500, 100))
    assert flash.extra["frame_measurements"]["frame_ms"] == list(range(1700, 2600, 100))
    assert flash.extra["peak_risk"] == {"calibrated": 0.71} and "peak_risk" not in static.extra
    bare = Detections.model_validate(detections(measurements=None, criteria=None))
    assert set(segments_from_detections(MEDIA, bare)[0].extra) == {"viewing"}
    detector = DetectionsInput(parsed)
    assert detector.source == "vendor" and detector.version == f"lumi-1.1@d7b1e87;detections={parsed.digest()}"


# --- 측정 우선순위 -------------------------------------------------------------------------------------------

@pytest.fixture
def no_a1_worker(monkeypatch):
    async def forbidden(module, args, *, timeout_s, name):
        raise AssertionError("판정 엔진의 측정이 있는데 A1 측정 워커가 실행되었습니다.")

    monkeypatch.setattr(measure_module, "run_detector_worker", forbidden)


def static_segment(frames: dict | None):
    data = detections(measurements=frames) if frames is not None else detections(measurements=None)
    return segments_from_detections(MEDIA, Detections.model_validate(data))[0]


async def test_engine_measurement_comes_first(no_a1_worker):
    frames = {"frame_ms": [500, 600, 700, 800], "pattern_area": [0.4, 0.5, None, 0.6],
              "pattern_pairs": [0, 6, 6, 8], "pattern_cpd": [None, 2.0, 9.9, 3.0]}
    segment = static_segment(frames)
    expected = PatternMeasurement(area_pct=50.0, pairs=6, cpd=2.5, source="lumi-1.1@d7b1e87")
    assert engine_measurement(segment) == expected
    assert await measure_pattern("v.mp4", segment, load_config().evidence.measurement) == expected


async def test_engine_measurement_gap_is_not_filled_by_another_engine(no_a1_worker):
    frames = {"frame_ms": [0, 100], "pattern_area": [0.4, 0.5], "pattern_pairs": [6, 6], "pattern_cpd": [3.0, 3.0]}
    segment = static_segment(frames)            # 500~1500 안에 프레임이 없다
    assert segment.extra["frame_measurements"]["frame_ms"] == []
    with pytest.raises(EvidenceError, match="이 구간"):
        await measure_pattern("v.mp4", segment, load_config().evidence.measurement)


async def test_without_input_measurements_the_a1_engine_measures(monkeypatch):
    calls = []

    async def fake_worker(module, args, *, timeout_s, name):
        calls.append(module)
        return ('{"revision": "%s", "frames": [{"area": 0.3, "pairs": 2, "cpd": 1.5}]}' % REVISION).encode()

    monkeypatch.setattr(measure_module, "run_detector_worker", fake_worker)
    measurement = await measure_pattern("v.mp4", static_segment(None), load_config().evidence.measurement)
    assert calls == ["core.explanation.tools.pattern_worker"]
    assert measurement.source == f"vendor-vdcorefs@{REVISION[:12]}"    # 측정 엔진을 남긴다


# --- 오케스트레이터: 엔진을 다시 돌리지 않음, 캐시 키, 버전 분리(V01) ------------------------------------------------

class CountingVendor:
    """detections 없이 부른 경우에만 실행되어야 하는 내장 vendor 엔진 대역."""

    source = "vendor"
    version = "fake00000001"

    def __init__(self):
        self.calls = []

    async def detect(self, video_path, media_id):
        self.calls.append(media_id)
        return []


@pytest.fixture(scope="module")
def video(make_video):
    return make_video("탐지 입력.mp4", "testsrc2=s=320x180:r=30:d=3")


def orchestrator(tmp_path, video, vendor):
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(video.parent,))
    describer = FakeSceneDescriber("무대 위에서 가수가 노래한다.", captions=["앞 장면", "뒤 장면"] * 4,
                                   scene_line="앞 장면의 가수가 무대에서 노래함")
    return PipelineOrchestrator(settings, load_config(), detectors={"vendor": vendor}, describer=describer)


async def run_job(pipeline, video, data=None):
    started = await pipeline.start(str(video), detections=data)
    if not started["cached"]:
        async with asyncio.timeout(120):
            await pipeline.tasks[started["job_id"]]
    return started, pipeline.status(started["job_id"])


async def test_detections_never_rerun_the_vendor_engine(tmp_path, video, no_a1_worker):
    vendor = CountingVendor()
    pipeline = orchestrator(tmp_path, video, vendor)
    try:
        assert pipeline.capabilities()["detections_engines"] == {"lumi-partial-b2": "lumi-1.0",
                                                                 "lumi-partial-1-1": "lumi-1.1"}
        started, status = await run_job(pipeline, video, detections())
        assert status["status"] == "completed", status
        assert vendor.calls == []                                   # 엔진(내장 vendor 탐지)을 실행하지 않았다
        result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
        static, flash = result.segments
        assert {(r.segment.model.name, r.segment.model.version) for r in result.segments} == {("lumi-1.1", "d7b1e87")}
        # 정적 패턴 측정은 판정 엔진의 프레임 측정에서 왔고, 자막도 그 값을 쓴다.
        assert static.evidence.measurement == PatternMeasurement(area_pct=45.0, pairs=7, cpd=3.0,
                                                                 source="lumi-1.1@d7b1e87")
        # 같은 버전 기준값과 비교: 면적 중앙값 45%는 기준 40%의 ±10% 밖, 명암 7쌍은 기준 6쌍 근처(6~7) → NEAR_CRITERIA.
        assert static.gate.reasons == ["NEAR_CRITERIA"] and static.gate.criteria.status == "compared"
        assert [(c.measure, c.near) for c in static.gate.criteria.checks] == [("pattern_area", False),
                                                                             ("pattern_pairs", True)]
        assert static.subtitle.reason_line == "명암 7쌍으로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."
        assert flash.gate.criteria is None and flash.gate.reasons == []      # 플래시 유형은 아직 대상이 아니다
        assert flash.evidence.measurement is None and static.errors == {} and flash.errors == {}
        # 근거 조회형 도구도 같은 값을 캐시에서 돌려준다.
        cached = await pipeline.evidence(started["job_id"], static.segment.segment_id, "measurement")
        assert cached["cached"] is True and cached["measurement"]["source"] == "lumi-1.1@d7b1e87"

        # 같은 입력(순서만 다름)이면 같은 작업을 캐시로 돌려주고, 아무것도 다시 실행하지 않는다.
        again = await pipeline.start(str(video), detections=detections(segments=[copy.deepcopy(FLASH), dict(STATIC)]))
        assert again == {**started, "status": "completed", "cached": True} and vendor.calls == []
        model_version = pipeline.store.job(started["job_id"])["model_version"]
        assert f"vendor=lumi-1.1@d7b1e87;detections={Detections.model_validate(detections()).digest()}" in model_version
    finally:
        await pipeline.close()


async def test_model_id_builds_detections_from_lumi_engine(tmp_path, video, no_a1_worker):
    """명세 12 P3: detections 없이 model_id만 주면 작업 안에서 lumi_engine 결과로 detections를 만든다(A1 엔진 안 씀)."""
    vendor = CountingVendor()
    pipeline = orchestrator(tmp_path, video, vendor)
    calls = []

    async def engine_detections(path, model_id, progress):
        calls.append((path.name, model_id))
        return detections()

    try:
        with pytest.raises(ValueError, match="lumi_engine"):
            await pipeline.start(str(video), model_id="lumi-partial-1-1")    # 서버가 연결하지 않으면 거절
        pipeline.engine_detections = engine_detections
        started = await pipeline.start(str(video), model_id="lumi-partial-1-1")
        async with asyncio.timeout(120):
            await pipeline.tasks[started["job_id"]]
        assert pipeline.status(started["job_id"])["status"] == "completed"
        assert vendor.calls == [] and calls == [(video.name, "lumi-partial-1-1")]
        result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
        assert {(r.segment.model.name, r.segment.model.version) for r in result.segments} == {("lumi-1.1", "d7b1e87")}
        # 기록에는 실제로 판정한 엔진 버전이 남는다(작업 ID는 요청 기준).
        assert "vendor=lumi-1.1@d7b1e87;detections=" in pipeline.store.job(started["job_id"])["model_version"]
        assert pipeline.judgment_source(started["job_id"]) == {"decision_authority": "lumi-1.1",
                                                               "engine_version": "lumi-1.1@d7b1e87"}
        again = await pipeline.start(str(video), model_id="lumi-partial-1-1")
        assert again["job_id"] == started["job_id"] and again["cached"] is True and len(calls) == 1
        with pytest.raises(ValueError, match="lumi-partial"):
            await pipeline.start(str(video), model_id="lumi-grid-1-2")      # 실험 모델은 설명 파이프라인에 없다
        with pytest.raises(ValueError, match="model_id"):
            await pipeline.start(str(video), detections=detections(), model_id="lumi-partial-b2")
    finally:
        await pipeline.close()


async def test_engine_versions_make_separate_jobs(tmp_path, video, no_a1_worker):
    """V01: 같은 영상을 1.0과 1.1로 분석하면 작업·캐시 키·구간 기록이 분리되고 model.name이 각각 남는다."""
    vendor = CountingVendor()
    pipeline = orchestrator(tmp_path, video, vendor)
    try:
        v11, status11 = await run_job(pipeline, video, detections())
        v10, status10 = await run_job(pipeline, video, detections(ENGINE_10))
        assert status11["status"] == status10["status"] == "completed"
        assert v11["media_id"] == v10["media_id"] and v11["job_id"] != v10["job_id"]
        names = {}
        for started in (v11, v10):
            result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
            names[started["job_id"]] = {record.segment.model.name for record in result.segments}
            record = pipeline.store.record(started["job_id"], result.segments[0].segment.segment_id)
            assert record.segment.model.name in names[started["job_id"]]
        assert names == {v11["job_id"]: {"lumi-1.1"}, v10["job_id"]: {"lumi-1.0"}}
        static10 = PipelineResult.model_validate(pipeline.result(v10["job_id"])).segments[0]
        assert static10.evidence.measurement.source == "lumi-1.0@8f70d41"     # 측정도 그 버전의 것
        # 검사 유형이 다르면 다른 작업이다(W07의 캐시 키 조건).
        narrow, _ = await run_job(pipeline, video, detections(hazard_types_checked=["정적 공간 패턴"],
                                                              segments=[dict(STATIC)]))
        assert narrow["job_id"] not in (v11["job_id"], v10["job_id"])
        # detections 없이 부르면 기존처럼 내장 vendor 엔진을 실행하는 별도 작업이다(PySide6 호환).
        plain, plain_status = await run_job(pipeline, video)
        assert plain_status["status"] == "completed" and len(vendor.calls) == 1
        assert plain["job_id"] not in (v11["job_id"], v10["job_id"], narrow["job_id"])
        assert pipeline.store.job_count() == 4
    finally:
        await pipeline.close()


WEAKENING = ("않을 수", "아닐 수", "안전", "괜찮", "볼 수 있", "위험하지")


async def test_measurement_near_the_same_version_criterion_is_stated_without_weakening(tmp_path, video, no_a1_worker):
    """G05: 같은 버전 측정이 기준 근처면 NEAR_CRITERIA. 판정은 그대로, 자막은 기준에 가깝다고만 밝힌다."""
    frames = measurements()
    frames["pattern_area"] = [0.41 if 500 <= ms < 1500 else 0.0 for ms in frames["frame_ms"]]
    frames["pattern_pairs"] = [12 if 500 <= ms < 1500 else 0 for ms in frames["frame_ms"]]
    data = detections(measurements=frames)
    pipeline = orchestrator(tmp_path, video, CountingVendor())
    try:
        started, status = await run_job(pipeline, video, data)
        assert status["status"] == "completed", status
        result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
        static, flash = result.segments
        # 판정(구간·유형·엔진)은 입력 그대로다.
        assert [(r.segment.start_ms, r.segment.end_ms, r.segment.hazard_type) for r in result.segments] == [
            (item["start_ms"], item["end_ms"], item["hazard_type"]) for item in (STATIC, FLASH)]
        assert static.gate.reasons == ["NEAR_CRITERIA"] and static.gate.uncertain is True
        area, pairs = static.gate.criteria.checks
        assert (area.value, area.threshold, area.near) == (pytest.approx(0.41), 0.4, True) and pairs.near is False
        line = static.subtitle.reason_line
        assert line == "화면의 약 41%로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."
        assert line.endswith("건너뛰었어요.") and not any(word in line for word in WEAKENING)
        assert static.subtitle.warning_line == "규칙적인 반복 무늬가 나와요"      # 경고 문구는 유형 템플릿 그대로
        assert result.uncertain_ratio == 0.5 and [e.risk_types for e in result.warning.events] == [
            ["정적 공간 패턴"], ["휘도 플래시"]]                                  # 경고도 그대로 나간다
    finally:
        await pipeline.close()


async def test_measurement_of_another_engine_is_not_comparable(tmp_path, video, monkeypatch):
    """V04·G05: 1.1이 판정했는데 프레임 측정이 없어 A1으로 잰 값은 기준 비교·자막에 쓰지 않는다."""
    async def a1_worker(module, args, *, timeout_s, name):   # A1 측정: 41%·6쌍(1.1 기준이었다면 근처)
        return ('{"revision": "%s", "frames": [{"area": 0.41, "pairs": 6, "cpd": 3.0}]}' % REVISION).encode()

    monkeypatch.setattr(measure_module, "run_detector_worker", a1_worker)
    pipeline = orchestrator(tmp_path, video, CountingVendor())
    try:
        started, status = await run_job(pipeline, video, detections(measurements=None))
        assert status["status"] == "completed", status
        static = PipelineResult.model_validate(pipeline.result(started["job_id"])).segments[0]
        assert static.evidence.measurement.source == f"vendor-vdcorefs@{REVISION[:12]}"   # 측정 엔진을 남긴다
        assert static.gate.criteria.status == "not_comparable" and static.gate.criteria.checks == []
        assert static.gate.reasons == []                                     # 기준 비교에 쓰지 않는다
        # 자막에도 쓰지 않는다: 면적 표현 없이 유형 템플릿.
        assert static.subtitle.reason_line == REASON_TEMPLATES["정적 공간 패턴"]
        assert static.segment.hazard_type == "정적 공간 패턴" and static.segment.model.name == "lumi-1.1"
    finally:
        await pipeline.close()


def test_each_version_is_compared_with_its_own_criteria():
    """V03: 기준값은 그 구간을 판정한 버전의 PSEConfig다. 같은 측정이라도 버전 기준이 다르면 결과가 다르다."""
    gate = UncertaintyGate(load_config())
    frames = measurements()
    frames["pattern_pairs"] = [12 if 500 <= ms < 1500 else 0 for ms in frames["frame_ms"]]
    frames["pattern_area"] = [0.46 if 500 <= ms < 1500 else 0.0 for ms in frames["frame_ms"]]
    described = SegmentEvidence(scene=SceneDescription(text="무대 위의 가수", backend="fake", model="fake", low_info=False))
    verdicts = {}
    for engine, area_min in ((ENGINE_11, 0.40), (ENGINE_10, 0.50)):
        data = detections(engine, measurements=frames, criteria={"pattern_area_min": area_min, "pattern_min_pairs": 6})
        static = segments_from_detections(MEDIA, Detections.model_validate(data))[0]
        decision = gate.evaluate(static, described)
        verdicts[engine["name"]] = (decision.criteria.checks[0].threshold, decision.reasons)
    assert verdicts == {"lumi-1.1": (0.40, []), "lumi-1.0": (0.50, ["NEAR_CRITERIA"])}   # 46%: 40±4 밖, 50±5 안


async def test_invalid_detections_are_refused_before_a_job_starts(tmp_path, video):
    pipeline = orchestrator(tmp_path, video, CountingVendor())
    try:
        for bad in (detections(ENGINE_11 | {"model_id": "lumi-spectral-roi-1-2"}),
                    detections(hazard_types_checked=["휘도 플래시"])):
            with pytest.raises(ValueError, match="detections 형식이 올바르지 않습니다"):
                await pipeline.start(str(video), detections=bad)
        assert pipeline.store.job_count() == 0
    finally:
        await pipeline.close()


async def test_input_segment_beyond_the_video_fails_the_job(tmp_path, video):
    pipeline = orchestrator(tmp_path, video, CountingVendor())
    try:
        _, status = await run_job(pipeline, video, detections(segments=[FLASH | {"end_ms": 3500}]))
        assert status["status"] == "failed" and "길이" in status["error_message"]
    finally:
        await pipeline.close()


# --- 허용 폴더 -------------------------------------------------------------------------------------------------

def test_web_upload_folder_is_allowed_by_default(monkeypatch):
    monkeypatch.setattr(shared_config, "load_dotenv", lambda *args, **kwargs: None)   # 로컬 .env는 읽지 않는다
    monkeypatch.delenv("LUMI_ALLOWED_DIRS", raising=False)
    expected = (PROJECT_ROOT / "media", PROJECT_ROOT / "data" / "web_player" / "videos",
                PROJECT_ROOT / "data" / "lumi-corrected")      # MCP 검출 보정본 전용 폴더(P3)
    assert Settings.from_env().allowed_dirs == tuple(path.resolve() for path in expected)
    assert Settings().allowed_dirs == expected
    # 웹플레이어 보정본 폴더는 허용하지 않는다(설명·측정 대상은 원본).
    assert PROJECT_ROOT / "data" / "web_player" / "results" not in Settings().allowed_dirs
