"""Phase 6 오케스트레이터·구간 캐시 테스트 (가짜 탐지기·가짜 VLM, 합성 영상).

정적 패턴 측정과 Grad-CAM은 검출 전용 Python이 필요하므로 여기서는 같은 이름의 Tool 함수를 바꿔 끼워
호출 순서와 실패 기록만 확인한다. 실제 워커 경로는 test_pipeline_tools.py와 MCP 통합 테스트가 확인한다.
"""

import asyncio
import os

import pytest

from cnn_profile import load_cnn_config
from core.explanation import orchestrator as orchestrator_module
from core.explanation.config import load_config
from core.explanation.contracts import (
    DetectedSegment, GradcamRegion, PatternMeasurement, PipelineResult, SegmentRecord,
)
from core.explanation.orchestrator import SOURCE_MISSING, PipelineOrchestrator, gemini_configuration
from core.explanation.store import PipelineStore, cache_key
from core.explanation.subtitles import NO_SCENE_SUBTITLE, REASON_TEMPLATES, WARNING_TEMPLATES
from core.explanation.tools import EvidenceError
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from core.explanation.hazard_subtitles.contracts import build_cues
from core.explanation.hazard_subtitles.detector import REVISION, DetectorError
from core.explanation.hazard_subtitles.openai_client import KEY_MISSING
from shared.config import Settings

# 이 파일의 흐름 테스트는 CNN 정적 패턴 구간(점수·Grad-CAM)까지 다루므로 CNN 확장 프로필을 덮어쓴 설정을 쓴다.
# V2.5 기본 설정(CNN 설정 없음)은 test_default_config_never_runs_cnn에서 따로 확인한다.
CONFIG = load_cnn_config()


class FakeDetector:
    def __init__(self, source, segments=(), *, version="fake00000001", error=None, block=False):
        self.source, self.version, self.segments, self.error, self.block = source, version, list(segments), error, block
        self.calls, self.cancelled = [], False

    async def detect(self, video_path, media_id):
        self.calls.append((video_path, media_id))
        if self.block:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        if self.error:
            raise self.error
        return [segment(media_id, **spec) for spec in self.segments]


def segment(media_id, *, hazard, start, end, index=1, source=None):
    common = dict(segment_id=f"{media_id[:12]}-s{index:03d}", start_ms=start, end_ms=end, hazard_type=hazard)
    if (source or ("cnn" if hazard == "정적 공간 패턴" else "vendor")) == "cnn":
        return DetectedSegment(**common, source="cnn", model={"name": "resnet18_trunc6", "version": "fake00000001"},
                               score=0.55, score_max=0.9, threshold=0.5,
                               model_extra={"frame_probs": {"fps": 5.0, "start_ms": start, "values": [0.6, 0.9]}})
    return DetectedSegment(**common, source="vendor", model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION},
                           model_extra={"measurements": [{"channel": "lum", "transitions": 7}]})


STATIC = {"hazard": "정적 공간 패턴", "start": 500, "end": 1500}
FLASH = {"hazard": "휘도 플래시", "start": 1700, "end": 2600}


@pytest.fixture(scope="session")
def pipeline_video(make_video):
    return make_video("파이프라인.mp4", "testsrc2=s=320x180:r=30:d=3")


@pytest.fixture
def calls(monkeypatch):
    """측정·Grad-CAM Tool을 가짜로 바꾸고 호출 기록을 남긴다."""
    log = []

    async def fake_measure(video, seg, config):
        log.append(("measure_pattern", seg.hazard_type))
        return PatternMeasurement(area_pct=45.0, pairs=6, cpd=2.5, source=f"vendor-vdcorefs@{REVISION[:12]}")

    async def fake_gradcam(video, seg, keyframes, config, *, detector=None):
        log.append(("get_gradcam", seg.hazard_type, list(keyframes)))
        return [GradcamRegion(ms=ms, bbox=(0.1, 0.1, 0.6, 0.6), concentration=0.5) for ms in keyframes]

    monkeypatch.setattr(orchestrator_module, "measure_pattern", fake_measure)
    monkeypatch.setattr(orchestrator_module, "get_gradcam", fake_gradcam)
    return log


def make(tmp_path, video, *, cnn=(STATIC,), vendor=(FLASH,), describer=None, detectors=None, config=None):
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(video.parent,))
    detectors = detectors or {"cnn": FakeDetector("cnn", cnn), "vendor": FakeDetector("vendor", vendor)}
    describer = describer or FakeSceneDescriber("무대 위에서 가수가 노래한다.", captions=["앞 장면", "뒤 장면"] * 4,
                                                scene_line="앞 장면의 가수가 무대에서 노래함")
    return PipelineOrchestrator(settings, config or CONFIG, detectors=detectors, describer=describer)


async def finish(pipeline, job_id):
    async with asyncio.timeout(120):
        await pipeline.tasks[job_id]
    return pipeline.status(job_id)


# --- V2.5 기본 설정: 규칙 엔진만 판정 ----------------------------------------------------------------------------

class ForbiddenCnn:
    """기본 설정에서 CNN 워커가 실행되면 바로 실패한다."""

    source = "cnn"

    async def detect(self, video_path, media_id):
        raise AssertionError("V2.5 기본 설정에서 CNN 탐지기가 실행되었습니다.")

    async def gradcam(self, video_path, keyframes_ms):
        raise AssertionError("V2.5 기본 설정에서 Grad-CAM이 실행되었습니다.")

    def model_info(self):
        raise AssertionError("V2.5 기본 설정에서 CNN 가중치를 읽었습니다.")


async def test_default_config_never_runs_cnn(tmp_path, pipeline_video, calls):
    # V2.5: 정적 공간 패턴도 규칙 엔진(vendor) 구간이고, 동적 공간 패턴도 계약에 들어간다.
    vendor = FakeDetector("vendor", [{**STATIC, "source": "vendor"}, {**FLASH, "index": 2},
                                     {"hazard": "동적 공간 패턴", "start": 2600, "end": 2900, "index": 3}])
    pipeline = make(tmp_path, pipeline_video, config=load_config(),
                    detectors={"cnn": ForbiddenCnn(), "vendor": vendor})
    try:
        assert "cnn=" not in pipeline.model_version()
        assert pipeline.capabilities()["detector_sources"] == {name: "vendor" for name in CONFIG.detector_sources}
        assert pipeline.capabilities()["gate_triggers"] == ["VLM_LOW_INFO", "NEAR_CRITERIA"]
        started = await pipeline.start(str(pipeline_video))
        status = await finish(pipeline, started["job_id"])
        assert status["status"] == "completed", status
        result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
        assert [(r.segment.hazard_type, r.segment.source) for r in result.segments] == [
            ("정적 공간 패턴", "vendor"), ("휘도 플래시", "vendor"), ("동적 공간 패턴", "vendor")]
        # Grad-CAM은 CNN 구간에만 하므로 한 번도 부르지 않는다. 측정은 정적 공간 패턴에만 한다.
        assert [call[0] for call in calls] == ["measure_pattern"]
        assert all(r.evidence.gradcam is None and r.gate.reasons == [] for r in result.segments)
        # detections 없이 돈 규칙 엔진 구간에는 같은 버전 기준값이 없어 NEAR_CRITERIA를 판정하지 않는다.
        assert [r.gate.criteria.status for r in result.segments if r.gate.criteria] != []
        assert all(r.gate.criteria.status != "compared" for r in result.segments if r.gate.criteria)
        dynamic = result.segments[2]
        assert dynamic.subtitle.reason_line == REASON_TEMPLATES["동적 공간 패턴"]
        assert ["동적 공간 패턴"] in [event.risk_types for event in result.warning.events]
    finally:
        await pipeline.close()


async def test_default_detectors_follow_the_config(tmp_path):
    # 탐지기를 넘기지 않으면 기본 설정에서는 규칙 엔진만 만든다. CNN 탐지기는 CNN 확장 프로필에서만 생긴다.
    for config, expected in ((load_config(), {"vendor"}), (load_cnn_config(), {"vendor", "cnn"})):
        settings = Settings(data_dir=tmp_path / f"data-{len(expected)}")
        pipeline = PipelineOrchestrator(settings, config, describer=FakeSceneDescriber())
        try:
            assert set(pipeline.detectors) == expected
        finally:
            await pipeline.close()


# --- 고정 순서 실행 ------------------------------------------------------------------------------------------

async def test_full_run_in_fixed_order(tmp_path, pipeline_video, calls):
    pipeline = make(tmp_path, pipeline_video)
    try:
        started = await pipeline.start(str(pipeline_video))
        status = await finish(pipeline, started["job_id"])
        assert status["status"] == "completed" and status["progress"] == 100, status
        result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
        static, flash = result.segments
        # 탐지 → 근거 → 게이트 → 자막. 측정은 정적 패턴에만, Grad-CAM은 CNN 구간에만 한다.
        assert [call[0] for call in calls] == ["measure_pattern", "get_gradcam"]
        assert calls[1][2] == static.evidence.keyframes_ms
        assert static.evidence.measurement.area_pct == 45.0 and static.evidence.gradcam
        assert flash.evidence.measurement is None and flash.evidence.gradcam is None
        for record in (static, flash):
            assert record.evidence.keyframes_ms and record.evidence.scene.text == "무대 위에서 가수가 노래한다."
            assert record.evidence.adjacent is not None and record.evidence.transcript is None
            assert record.errors == {} and record.subtitle.source == "pipeline"
            assert record.subtitle.scene_line == "앞 장면의 가수가 무대에서 노래함"
        # score 0.55는 threshold 0.5에서 margin 0.1 이내 → SCORE_MARGIN. vendor 구간은 점수가 없어 대상이 아니다.
        assert static.gate.reasons == ["SCORE_MARGIN"] and flash.gate.uncertain is False
        assert static.gate.config_hash == CONFIG.config_hash and result.uncertain_ratio == 0.5
        # Unverified provenance must not turn an independent measurement into the detection reason.
        assert static.subtitle.reason_line == "정적 공간 패턴 유형이 검출되어 건너뛰었어요."
        assert flash.subtitle.reason_line == REASON_TEMPLATES["휘도 플래시"]
        names = [name for name, _ in pipeline.describer.calls]
        assert names == ["describe_scene", "caption", "caption", "write_lines"] * 2   # 구간마다 같은 순서
        # 경고(위험 3초 전)는 유형 템플릿뿐이다. VLM·LLM의 장면 문장("가수", "무대")은 들어가지 않는다.
        assert [event.description for event in result.warning.events] == [WARNING_TEMPLATES["정적 공간 패턴"],
                                                                          WARNING_TEMPLATES["휘도 플래시"]]
        assert [r.subtitle.warning_line for r in (static, flash)] == [e.description for e in result.warning.events]
        assert result.warning.subtitles == build_cues(result.warning.events)
        assert not any(word in cue.text for cue in result.warning.subtitles for word in ("가수", "무대", "장면"))
    finally:
        await pipeline.close()


async def test_cached_job_and_result_formats(tmp_path, pipeline_video, calls):
    pipeline = make(tmp_path, pipeline_video)
    try:
        started = await pipeline.start(str(pipeline_video))
        await finish(pipeline, started["job_id"])
        again = await pipeline.start(str(pipeline_video))
        assert again == {**started, "status": "completed", "cached": True}
        assert len(pipeline.detectors["cnn"].calls) == 1            # 캐시가 있으면 다시 탐지하지 않는다
        exported = pipeline.result(started["job_id"], "danger_segments")["danger_segments"]
        assert exported == [
            {"start": 0.5, "end": 1.5, "risk": "정적 공간 패턴", "scene": "앞 장면의 가수가 무대에서 노래함"},
            {"start": 1.7, "end": 2.6, "risk": "휘도 플래시", "scene": "앞 장면의 가수가 무대에서 노래함"},
        ]
        srt = pipeline.result(started["job_id"], "srt")["text"]
        assert f"[정적 공간 패턴 · 현재] {WARNING_TEMPLATES['정적 공간 패턴']}" in srt and "가수" not in srt
        with pytest.raises(ValueError, match="format"):
            pipeline.result(started["job_id"], "xml")
    finally:
        await pipeline.close()


async def test_evidence_failures_are_recorded_not_replaced(tmp_path, pipeline_video, calls, monkeypatch):
    async def broken_measure(video, seg, config):
        raise EvidenceError("정적 패턴 측정 실패: 워커 오류")

    monkeypatch.setattr(orchestrator_module, "measure_pattern", broken_measure)
    pipeline = make(tmp_path, pipeline_video, vendor=(), describer=FakeSceneDescriber(fail=True))
    try:
        started = await pipeline.start(str(pipeline_video))
        assert (await finish(pipeline, started["job_id"]))["status"] == "completed"
        (record,) = PipelineResult.model_validate(pipeline.result(started["job_id"])).segments
        assert record.evidence.measurement is None and record.evidence.scene is None and record.evidence.adjacent is None
        assert record.errors["measurement"] == "정적 패턴 측정 실패: 워커 오류"
        assert record.errors["scene"] == "가짜 VLM 실패" and record.errors["adjacent"] == "가짜 VLM 실패"
        # 장면 설명 모델 호출이 실패하면 정보 부족 자막으로 덮지 않고 건너뛰기 자막을 만들지 않는다(M7: 위험 유형만).
        # 게이트는 장면 설명이 없으므로 VLM_LOW_INFO를 붙이고, 경고는 유형 템플릿 그대로 나간다.
        assert record.subtitle is None and record.errors["subtitle"] == NO_SCENE_SUBTITLE
        assert "VLM_LOW_INFO" in record.gate.reasons
        (event,) = PipelineResult.model_validate(pipeline.result(started["job_id"])).warning.events
        assert event.description == WARNING_TEMPLATES["정적 공간 패턴"]
    finally:
        await pipeline.close()


async def test_subtitle_failure_keeps_warning(tmp_path, pipeline_video, calls):
    describer = FakeSceneDescriber("무대 위 가수", scene_line="이제 볼 수 있어요")
    pipeline = make(tmp_path, pipeline_video, cnn=(), describer=describer)
    try:
        started = await pipeline.start(str(pipeline_video))
        await finish(pipeline, started["job_id"])
        result = PipelineResult.model_validate(pipeline.result(started["job_id"]))
        (record,) = result.segments
        assert record.subtitle is None and "금지 표현" in record.errors["subtitle"]
        (event,) = result.warning.events
        # 건너뛰기 자막이 실패해도 경고는 유형 템플릿으로 그대로 나간다(실패는 errors에 남음).
        assert event.description == WARNING_TEMPLATES["휘도 플래시"] and event.risk_types == ["휘도 플래시"]
    finally:
        await pipeline.close()


async def test_detection_failure_fails_job(tmp_path, pipeline_video):
    detectors = {"cnn": FakeDetector("cnn", error=DetectorError("CNN 가중치 경로를 환경변수 LUMI_CNN_WEIGHTS에 설정하세요.")),
                 "vendor": FakeDetector("vendor")}
    pipeline = make(tmp_path, pipeline_video, detectors=detectors)
    try:
        started = await pipeline.start(str(pipeline_video))
        status = await finish(pipeline, started["job_id"])
        assert status["status"] == "failed" and "LUMI_CNN_WEIGHTS" in status["error_message"]
        with pytest.raises(ValueError, match="완료된"):
            pipeline.result(started["job_id"])
        retried = await pipeline.start(str(pipeline_video), retry_failed=True)
        assert retried["status"] == "queued" and retried["job_id"] == started["job_id"]
        await finish(pipeline, started["job_id"])
    finally:
        await pipeline.close()


async def test_unconfigured_vlm_fails_only_when_segments_exist(tmp_path, pipeline_video):
    # 기본 백엔드는 openai(M7). 테스트 환경에는 OPENAI_API_KEY가 없다(tests/conftest.py).
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(pipeline_video.parent,))
    empty = PipelineOrchestrator(settings, CONFIG, detectors={"cnn": FakeDetector("cnn"), "vendor": FakeDetector("vendor")})
    try:
        assert empty.describer is None and empty.configuration_message == KEY_MISSING
        assert empty.capabilities()["ready"] is False
        started = await empty.start(str(pipeline_video))
        assert (await finish(empty, started["job_id"]))["status"] == "completed"   # 구간이 없으면 VLM이 필요 없다
        assert PipelineResult.model_validate(empty.result(started["job_id"])).segments == []
    finally:
        await empty.close()
    busy = PipelineOrchestrator(Settings(data_dir=tmp_path / "data2", allowed_dirs=(pipeline_video.parent,)), CONFIG,
                                detectors={"cnn": FakeDetector("cnn", [STATIC]), "vendor": FakeDetector("vendor")})
    try:
        started = await busy.start(str(pipeline_video))
        status = await finish(busy, started["job_id"])
        assert status["status"] == "failed" and status["error_message"] == KEY_MISSING
    finally:
        await busy.close()


def test_gemini_configuration_follows_existing_service_rules(monkeypatch):
    settings = Settings(gemini_api_key="")
    monkeypatch.delenv("LUMI_GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("LUMI_GEMINI_FREE_PROJECT_CONFIRMED", "false")
    assert "무료 프로젝트" in gemini_configuration(settings)[1]
    monkeypatch.setenv("LUMI_GEMINI_FREE_PROJECT_CONFIRMED", "true")
    assert "API 키" in gemini_configuration(settings)[1]
    monkeypatch.setenv("LUMI_GEMINI_API_KEY", "not-a-real-key")
    assert gemini_configuration(settings) == ("not-a-real-key", None)


async def test_cancel_stops_running_detection(tmp_path, pipeline_video):
    blocking = FakeDetector("cnn", block=True)
    pipeline = make(tmp_path, pipeline_video, detectors={"cnn": blocking, "vendor": FakeDetector("vendor")})
    try:
        started = await pipeline.start(str(pipeline_video))
        async with asyncio.timeout(30):
            while pipeline.status(started["job_id"])["stage"] != "detecting":
                await asyncio.sleep(0.02)
        cancelled = await pipeline.cancel(started["job_id"])
        assert cancelled["cancelled"] is True and cancelled["status"] == "cancelled" and blocking.cancelled
    finally:
        await pipeline.close()


async def test_paths_outside_allowed_dirs_and_bad_job_ids(tmp_path, pipeline_video):
    pipeline = make(tmp_path, pipeline_video)
    try:
        with pytest.raises(ValueError, match="허용 폴더"):
            await pipeline.start(__file__)
        with pytest.raises(ValueError, match="작업 ID"):
            pipeline.status("missing-job")
        with pytest.raises(ValueError, match="찾을 수 없습니다"):
            pipeline.status("0" * 64)
    finally:
        await pipeline.close()


async def test_changed_video_is_not_served_from_cache(tmp_path, make_video, calls):
    video = make_video("바뀌는 영상.mp4", "testsrc2=s=160x90:r=30:d=3")
    pipeline = make(tmp_path, video, cnn=(), vendor=())
    try:
        started = await pipeline.start(str(video))
        await finish(pipeline, started["job_id"])
        # media_id is the content's sha256 (backlog 15): touching the file keeps the result, new content does not.
        os.utime(video, ns=(video.stat().st_atime_ns, video.stat().st_mtime_ns + 10_000_000))
        assert pipeline.result(started["job_id"])["media_id"]
        video.write_bytes(video.read_bytes() + b"changed")
        with pytest.raises(ValueError, match="바뀌었거나"):
            pipeline.result(started["job_id"])
    finally:
        await pipeline.close()


async def test_moved_or_deleted_video_is_reported_as_missing(tmp_path, make_video, calls):
    """분석한 뒤 원본 영상이 원래 위치에서 사라지면(지운 작업 폴더 등) "영상 없음, 다시 분석 필요"로 알린다."""
    video = make_video("옮겨지는 영상.mp4", "testsrc2=s=160x90:r=30:d=3")
    pipeline = make(tmp_path, video, cnn=(), vendor=())
    try:
        started = await pipeline.start(str(video))
        await finish(pipeline, started["job_id"])
        moved = video.with_name("옮긴 영상.mp4")
        video.rename(moved)
        try:
            with pytest.raises(ValueError) as caught:
                pipeline.result(started["job_id"])
            assert str(caught.value) == SOURCE_MISSING and str(caught.value).startswith("영상 없음, 다시 분석 필요")
        finally:
            moved.rename(video)
    finally:
        await pipeline.close()


# --- 캐시 키·저장소 ---------------------------------------------------------------------------------------------

def test_cache_key_tracks_media_model_and_config():
    base = cache_key("a" * 64, "cnn=x;vendor=y", "65e42e097069")
    assert len(base) == 64 and base == cache_key("a" * 64, "cnn=x;vendor=y", "65e42e097069")
    assert len({base, cache_key("b" * 64, "cnn=x;vendor=y", "65e42e097069"),
                cache_key("a" * 64, "cnn=z;vendor=y", "65e42e097069"),
                cache_key("a" * 64, "cnn=x;vendor=y", "f26af96071f3")}) == 4


async def test_model_version_names_every_judging_source_and_vlm(tmp_path, pipeline_video):
    pipeline = make(tmp_path, pipeline_video)
    try:
        version = pipeline.model_version()
        assert version.startswith("cnn=fake00000001;vendor=fake00000001;vlm=fake:fake-vlm+")
        assert "gated-scene-ko-v2" in version and "gated-subtitle-ko-v2" in version
    finally:
        await pipeline.close()


def test_store_marks_interrupted_jobs_on_restart(tmp_path):
    store = PipelineStore(tmp_path)
    store.create("1" * 64, "a" * 64, "video.mp4", "v", "h")
    store.update("1" * 64, status="running", stage="evidence", progress=50)
    store.close()
    restarted = PipelineStore(tmp_path)
    row = restarted.job("1" * 64)
    assert row["status"] == "failed" and row["stage"] == "interrupted" and "재시작" in row["error"]
    with pytest.raises(ValueError, match="필드"):
        restarted.update("1" * 64, warning="x")
    restarted.close()


# --- 근거 조회형 도구 (캐시 먼저) -----------------------------------------------------------------------------------

async def test_evidence_tools_read_cache_first_then_compute(tmp_path, pipeline_video, calls, monkeypatch):
    async def broken_measure(video, seg, config):
        raise EvidenceError("측정 워커 오류")

    monkeypatch.setattr(orchestrator_module, "measure_pattern", broken_measure)
    pipeline = make(tmp_path, pipeline_video)
    try:
        started = await pipeline.start(str(pipeline_video))
        job_id = started["job_id"]
        await finish(pipeline, job_id)
        result = PipelineResult.model_validate(pipeline.result(job_id))
        static_id, flash_id = (record.segment.segment_id for record in result.segments)
        record = SegmentRecord.model_validate(pipeline.segment_record(job_id, static_id))
        assert record.errors == {"measurement": "측정 워커 오류"}

        async def must_not_run(*args, **kwargs):
            raise AssertionError("캐시가 있으면 다시 계산하지 않아야 합니다.")

        monkeypatch.setattr(orchestrator_module, "select_keyframes", must_not_run)
        cached = await pipeline.evidence(job_id, static_id, "keyframes")
        assert cached["cached"] is True and cached["keyframes_ms"] == record.evidence.keyframes_ms
        assert (await pipeline.evidence(job_id, static_id, "gradcam"))["cached"] is True

        async def fixed_measure(video, seg, config):
            return PatternMeasurement(area_pct=72.0, pairs=8, cpd=3.0, source=f"vendor-vdcorefs@{REVISION[:12]}")

        monkeypatch.setattr(orchestrator_module, "measure_pattern", fixed_measure)
        computed = await pipeline.evidence(job_id, static_id, "measurement")
        assert computed["cached"] is False and computed["measurement"]["area_pct"] == 72.0
        saved = SegmentRecord.model_validate(pipeline.segment_record(job_id, static_id))
        assert saved.evidence.measurement.area_pct == 72.0 and saved.errors == {}
        assert saved.gate == record.gate and saved.subtitle == record.subtitle   # 판정·자막은 바꾸지 않는다
        assert (await pipeline.evidence(job_id, static_id, "measurement"))["cached"] is True
        with pytest.raises(ValueError, match="CNN"):
            await pipeline.evidence(job_id, flash_id, "gradcam")
        with pytest.raises(ValueError, match="정적 공간 패턴"):
            await pipeline.evidence(job_id, flash_id, "measurement")
        with pytest.raises(ValueError, match="찾을 수 없습니다"):
            await pipeline.evidence(job_id, f"{job_id[:12]}-s999", "scene")
        with pytest.raises(ValueError, match="근거 항목"):
            await pipeline.evidence(job_id, static_id, "transcript")
    finally:
        await pipeline.close()
