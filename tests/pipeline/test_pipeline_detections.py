"""V2.5 M2 탐지 결과 입력(detections) 테스트: 계약, vendor 어댑터, 측정 우선순위, 캐시 키, 엔진 버전 분리(V01).

완료 조건(docs/spec 07 §2 M2): 같은 입력으로 vendor 엔진이 다시 돌지 않음, V01.
실제 vendor 엔진·VLM 없이 돈다(합성 영상, 가짜 VLM, 실행되면 실패하는 탐지기·측정 워커).
"""

import asyncio
import copy

import pytest
from pydantic import ValidationError

from lumi_pipeline.config import load_config
from lumi_pipeline.contracts import (
    ENGINE_HAZARD_TYPES, HAZARD_TYPES, Detections, PatternMeasurement, PipelineResult,
)
from lumi_pipeline.detectors.vendor_adapter import DetectionsInput, segments_from_detections
from lumi_pipeline.orchestrator import PipelineOrchestrator
from lumi_pipeline.tools import EvidenceError, measure as measure_module
from lumi_pipeline.tools.measure import engine_measurement, measure_pattern
from lumi_pipeline.vlm.fake_backend import FakeSceneDescriber
from server.hazard_subtitles.detector import REVISION
from shared import config as shared_config
from shared.config import PROJECT_ROOT, Settings

MEDIA = "0123456789abcdef" * 4
ENGINE_11 = {"model_id": "lumi-partial-1-1", "name": "lumi-1.1", "version": "d7b1e87",
             "hazard_types_supported": list(HAZARD_TYPES), "viewing": {"profile": "laptop", "l_max_cd_m2": 200.0}}
ENGINE_10 = {"model_id": "lumi-partial-b2", "name": "lumi-1.0", "version": "8f70d41",
             "hazard_types_supported": list(ENGINE_HAZARD_TYPES["lumi-1.0"])}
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
    data = detections(ENGINE_10)
    assert Detections.model_validate(data).engine.hazard_types_supported == list(ENGINE_HAZARD_TYPES["lumi-1.0"])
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
    assert calls == ["lumi_pipeline.tools.pattern_worker"]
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
                                   lines=("앞 장면의 가수가 무대에서 노래함", "노래하는 가수"))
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
        assert static.subtitle.reason_line == "화면 절반 가까이를 덮는 반복 무늬가 있어 건너뛰었어요."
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
    expected = (PROJECT_ROOT / "media", PROJECT_ROOT / "web_player" / "data" / "videos")
    assert Settings.from_env().allowed_dirs == tuple(path.resolve() for path in expected)
    assert Settings().allowed_dirs == expected
    # 웹플레이어 보정본 폴더는 허용하지 않는다(설명·측정 대상은 원본).
    assert PROJECT_ROOT / "web_player" / "data" / "results" not in Settings().allowed_dirs
