"""Phase 8 테스트: 불확실 구간 보강 에이전트, 보강용 프레임 도구, 파이프라인 구간 질의응답.

실제 모델·API 없이 돈다(가짜 탐지기·가짜 VLM·합성 영상). 정적 패턴 측정과 Grad-CAM은 검출 전용 Python이
필요하므로 오케스트레이터 모듈의 같은 이름 Tool 함수를 바꿔 끼운다(test_pipeline_orchestrator.py와 같은 방식).
밝기 보정·시간 중앙값 합성은 실제 ffmpeg·OpenCV로 확인한다.
"""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import yaml
from pydantic import ValidationError

from cnn_profile import cnn_profile_data, load_cnn_config
from core.explanation import orchestrator as orchestrator_module
from core.explanation.agent import AgentError, AgentState, SegmentAgent
from core.explanation.config import load_config
from core.explanation.contracts import (
    AdjacentScenes, AgentAction, AgentRun, CriteriaCheck, CriteriaComparison, DetectedSegment, GateDecision,
    GradcamRegion, PatternMeasurement, PipelineResult, SceneDescription, SegmentEvidence, SegmentRecord, SkipSubtitle,
)
from core.explanation.orchestrator import PipelineOrchestrator, PipelineToolbox
from core.explanation.qa import answer_pipeline_question, needed_steps, observation_lines
from core.explanation.subtitles import NO_SCENE_SUBTITLE, WARNING_TEMPLATES
from core.explanation.tools import EvidenceError
from core.explanation.tools.reinforce import (
    CORRECTED_NOTE, composite_times, correct_exposure, corrected_keyframes, read_composite,
)
from core.explanation.vlm.base import SceneOutput
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from core.explanation.hazard_subtitles.detector import REVISION
from shared.config import Settings

# Phase 8 흐름은 CNN 정적 패턴 구간(SCORE_MARGIN)까지 다루므로 CNN 설정을 쓴다(V2.5 기본값에서는 꺼져 있음).
CONFIG = load_cnn_config()
MEDIA = "ab" * 32
LOW_SCENE = SceneDescription(text="화면이 어두워 내용을 알 수 없음", backend="fake", model="fake-vlm", low_info=True)
GOOD_SCENE = SceneDescription(text="무대 위에서 가수가 노래한다.", backend="fake", model="fake-vlm", low_info=False)
SCENE_LINE = "무대에서 노래하는 가수"


def agent_config(tmp_path, **agent):
    data = cnn_profile_data()
    data["agent"].update(agent)
    path = tmp_path / "pipeline_agent.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return load_config(path)


# --- 에이전트 단위 테스트 (가짜 툴박스) -------------------------------------------------------------------------

def detected(hazard="정적 공간 패턴", source="cnn"):
    common = dict(segment_id=f"{MEDIA[:12]}-s001", start_ms=500, end_ms=1500, hazard_type=hazard)
    if source == "cnn":
        return DetectedSegment(**common, source="cnn", model={"name": "resnet18_trunc6", "version": "fake00000001"},
                               score=0.55, score_max=0.9, threshold=0.5)
    return DetectedSegment(**common, source="vendor", model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION})


PIPELINE_SUBTITLE = SkipSubtitle(scene_line="장면 내용을 확인하기 어려운 구간이에요.", reason_line="밝기가 빠르게 바뀌어 건너뛰었어요.",
                                 warning_line=WARNING_TEMPLATES["휘도 플래시"], source="pipeline",
                                 low_info=True)


def record(reasons, *, hazard="휘도 플래시", source="vendor", evidence=None, errors=None):
    return SegmentRecord(
        media_id=MEDIA, segment=detected(hazard, source),
        evidence=evidence or SegmentEvidence(keyframes_ms=[700, 1200], scene=LOW_SCENE),
        gate=GateDecision(uncertain=bool(reasons), reasons=reasons, config_hash=CONFIG.config_hash),
        subtitle=PIPELINE_SUBTITLE, errors=errors or {}, pipeline_version=CONFIG.pipeline_version,
        created_at=datetime.now(timezone.utc),
    )


def set_scene(scene):
    def apply(state):
        state.scene = scene
        return "장면 설명 " + ("정보 부족" if scene.low_info else "확보")
    return apply


class FakeToolbox:
    def __init__(self, skips=None, results=None):
        self.skips, self.results, self.runs = skips or {}, results or {}, []

    def check(self, tool, state):
        return self.skips.get(tool)

    async def run(self, tool, state):
        self.runs.append(tool)
        outcome = self.results.get(tool, "확인함")
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(state) if callable(outcome) else outcome


def steps(run):
    return [(action.tool, action.status) for action in run.actions]


async def test_agent_follows_priorities_and_stops_at_budget(tmp_path):
    config = agent_config(tmp_path, max_tool_calls=2)
    original = record(["SCORE_MARGIN", "VLM_LOW_INFO"], hazard="정적 공간 패턴", source="cnn",
                      evidence=SegmentEvidence(keyframes_ms=[700, 1200], scene=LOW_SCENE,
                                               measurement=PatternMeasurement(area_pct=45, pairs=6, cpd=2.5,
                                                                              source="vendor")))
    toolbox = FakeToolbox(skips={"measure_pattern": "정적 패턴 측정이 이미 있음"},
                          results={"corrected_frames": set_scene(LOW_SCENE), "median_composite": set_scene(GOOD_SCENE)})
    writer = FakeSceneDescriber(scene_line=SCENE_LINE)
    updated = await SegmentAgent(config, toolbox, writer).reinforce(original)
    run = updated.agent
    # 사유 순서(SCORE_MARGIN → VLM_LOW_INFO)대로, 건너뛴 도구는 예산을 쓰지 않는다. 세 번째 시도 전에 예산 2회 소진.
    assert steps(run) == [("measure_pattern", "skipped"), ("get_gradcam", "ok"), ("corrected_frames", "ok")]
    assert toolbox.runs == ["get_gradcam", "corrected_frames"]
    assert run.tool_calls == 2 and run.budget == 2 and run.exhausted is True and run.resolved == []
    # 정보 부족이 풀리지 않았으니 정보 부족 자막으로 마무리(LLM 호출 없음). 판정·게이트·파이프라인 근거는 그대로.
    assert updated.subtitle.low_info is True and updated.subtitle.source == "agent"
    assert updated.subtitle.warning_line == WARNING_TEMPLATES["정적 공간 패턴"] and writer.calls == []
    assert run.pipeline_subtitle == PIPELINE_SUBTITLE and run.scene == LOW_SCENE
    assert updated.segment == original.segment and updated.gate == original.gate
    assert updated.evidence == original.evidence


async def test_agent_stops_when_low_info_is_resolved():
    toolbox = FakeToolbox(results={"corrected_frames": set_scene(LOW_SCENE), "median_composite": set_scene(GOOD_SCENE)})
    writer = FakeSceneDescriber(scene_line=SCENE_LINE)
    updated = await SegmentAgent(CONFIG, toolbox, writer).reinforce(record(["VLM_LOW_INFO"]))
    run = updated.agent
    assert toolbox.runs == ["corrected_frames", "median_composite"]       # 앞뒤 장면·대사는 시도하지 않음
    assert run.resolved == ["VLM_LOW_INFO"] and run.exhausted is False and run.tool_calls == 2
    assert updated.subtitle.source == "agent" and updated.subtitle.low_info is False
    assert updated.subtitle.scene_line == SCENE_LINE
    assert updated.subtitle.warning_line == WARNING_TEMPLATES["휘도 플래시"]   # 보강해도 경고 문구는 유형 템플릿
    (name, context), = writer.calls
    assert name == "write_lines" and context["scene"] == GOOD_SCENE.text   # 보강으로 얻은 설명으로 자막을 쓴다
    assert updated.evidence.scene == LOW_SCENE                             # 파이프라인 근거는 덮어쓰지 않는다
    assert updated.gate.reasons == ["VLM_LOW_INFO"]                        # 게이트 사유는 비교 실험용으로 그대로


async def test_failed_tools_use_budget_and_keep_pipeline_subtitle_without_new_evidence():
    toolbox = FakeToolbox(skips={"adjacent_scenes": "장면 경계 없음", "transcript": "대사 수집 꺼짐"},
                          results={"corrected_frames": EvidenceError("보정 실패"),
                                   "median_composite": EvidenceError("합성 실패")})
    writer = FakeSceneDescriber(scene_line=SCENE_LINE)
    updated = await SegmentAgent(CONFIG, toolbox, writer).reinforce(record(["VLM_LOW_INFO"]))
    run = updated.agent
    assert steps(run) == [("corrected_frames", "failed"), ("median_composite", "failed"),
                          ("adjacent_scenes", "skipped"), ("transcript", "skipped")]
    assert [action.detail for action in run.actions[:2]] == ["보정 실패", "합성 실패"]
    assert run.tool_calls == 2 and run.exhausted is False and run.error is None
    # 새로 얻은 근거가 없으면 자막을 다시 쓰지 않는다(source는 pipeline 그대로).
    assert updated.subtitle == PIPELINE_SUBTITLE and writer.calls == []


async def test_subtitle_failure_keeps_pipeline_subtitle():
    toolbox = FakeToolbox(results={"corrected_frames": set_scene(GOOD_SCENE)})
    updated = await SegmentAgent(CONFIG, toolbox, FakeSceneDescriber(fail=True)).reinforce(record(["VLM_LOW_INFO"]))
    assert updated.agent.resolved == ["VLM_LOW_INFO"] and updated.agent.error == "가짜 VLM 실패"
    assert updated.subtitle == PIPELINE_SUBTITLE            # 실패를 대체 문구로 덮지 않는다


async def test_agent_fills_missing_measurement_and_clears_its_error():
    measured = PatternMeasurement(area_pct=45, pairs=6, cpd=2.5, source="vendor")

    def measure(state):
        state.evidence = state.evidence.model_copy(update={"measurement": measured})
        return "측정함"

    original = record(["SCORE_MARGIN"], hazard="정적 공간 패턴", source="cnn",
                      evidence=SegmentEvidence(keyframes_ms=[700, 1200], scene=GOOD_SCENE,
                                               gradcam=[GradcamRegion(ms=700, bbox=(0.1, 0.1, 0.6, 0.6),
                                                                      concentration=0.5)]),
                      errors={"measurement": "워커 오류"})
    toolbox = FakeToolbox(skips={"get_gradcam": "Grad-CAM이 이미 있음"}, results={"measure_pattern": measure})
    updated = await SegmentAgent(CONFIG, toolbox, FakeSceneDescriber(scene_line=SCENE_LINE)).reinforce(original)
    assert updated.evidence.measurement == measured and "measurement" not in updated.errors
    assert updated.subtitle.source == "agent" and "반복 무늬" in updated.subtitle.reason_line


async def test_agent_refuses_certain_segments_and_validates_runs(tmp_path):
    with pytest.raises(AgentError, match="불확실"):
        await SegmentAgent(CONFIG, FakeToolbox(), None).reinforce(record([]))
    with pytest.raises(ValidationError):
        AgentRun(actions=[AgentAction(reason="OOD", tool="median_composite", status="ok", detail="합성")],
                 tool_calls=0, budget=1, exhausted=False)
    with pytest.raises(ValueError, match="중복"):
        agent_config(tmp_path, priorities={"OOD": ["median_composite", "median_composite"]})


def test_agent_settings_live_in_config():
    agent = CONFIG.agent
    assert agent.enabled is False and agent.max_tool_calls >= 1
    assert agent.priorities["VLM_LOW_INFO"] == ["corrected_frames", "median_composite", "adjacent_scenes", "transcript"]


# --- 보강용 프레임 도구 (실제 ffmpeg·OpenCV) -----------------------------------------------------------------

def test_correct_exposure_raises_contrast_of_dark_frame():
    gray = np.tile(np.linspace(10, 50, 160).astype(np.uint8), (90, 1))
    ok, encoded = cv2.imencode(".jpg", cv2.merge([gray, gray, gray]))
    assert ok
    corrected = cv2.imdecode(np.frombuffer(correct_exposure(encoded.tobytes(), 2.0, 8), np.uint8),
                             cv2.IMREAD_GRAYSCALE)
    assert corrected.shape == gray.shape and corrected.std() > gray.std()
    with pytest.raises(EvidenceError):
        correct_exposure(b"not a jpeg", 2.0, 8)


def test_composite_times_stay_inside_interval():
    assert composite_times(0, 1000, 4) == [125, 375, 625, 875]
    assert all(500 <= ms < 1500 for ms in composite_times(500, 1500, 15))


@pytest.fixture(scope="session")
def short_flash_video(make_video):
    # 검은 화면에서 10프레임 중 2프레임만 흰색으로 반전 → 시간 중앙값에서는 섬광이 지워져야 한다.
    return make_video("짧은 섬광.mp4", "color=c=black:s=160x90:r=30:d=2", "negate=enable='lt(mod(n,10),2)'")


def test_median_composite_removes_short_flashes(short_flash_video):
    composite = cv2.imdecode(np.frombuffer(read_composite(short_flash_video, 0, 2000, 15, 640), np.uint8),
                             cv2.IMREAD_GRAYSCALE)
    assert composite.shape == (90, 160) and composite.mean() < 40
    small = cv2.imdecode(np.frombuffer(read_composite(short_flash_video, 0, 2000, 5, 80), np.uint8),
                         cv2.IMREAD_GRAYSCALE)
    assert small.shape == (45, 80)
    with pytest.raises(EvidenceError, match="두 장"):
        read_composite(short_flash_video, 5000, 6000, 5, 640)


async def test_corrected_keyframes_read_selected_frames(short_flash_video):
    images = await corrected_keyframes(short_flash_video, [100, 900], CONFIG.vlm, CONFIG.agent)
    assert len(images) == 2 and all(image.startswith(b"\xff\xd8") for image in images)
    with pytest.raises(EvidenceError):
        await corrected_keyframes(short_flash_video, [], CONFIG.vlm, CONFIG.agent)


# --- 오케스트레이터 연결 (자동 실행·요청 시 보강) ----------------------------------------------------------------

class FakeDetector:
    def __init__(self, source, segments=()):
        self.source, self.version, self.segments = source, "fake00000001", list(segments)

    async def detect(self, video_path, media_id):
        return [pipeline_segment(media_id, **spec) for spec in self.segments]


def pipeline_segment(media_id, *, hazard, start, end, index=1):
    common = dict(segment_id=f"{media_id[:12]}-s{index:03d}", start_ms=start, end_ms=end, hazard_type=hazard)
    if hazard == "정적 공간 패턴":
        return DetectedSegment(**common, source="cnn", model={"name": "resnet18_trunc6", "version": "fake00000001"},
                               score=0.55, score_max=0.9, threshold=0.5,
                               model_extra={"frame_probs": {"fps": 5.0, "start_ms": start, "values": [0.6, 0.9]}})
    return DetectedSegment(**common, source="vendor", model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION})


STATIC = {"hazard": "정적 공간 패턴", "start": 500, "end": 1500}
FLASH = {"hazard": "휘도 플래시", "start": 1700, "end": 2600, "index": 2}
WARNINGS = [WARNING_TEMPLATES["정적 공간 패턴"], WARNING_TEMPLATES["휘도 플래시"]]   # 경고는 유형 템플릿뿐


class LowThenClearDescriber(FakeSceneDescriber):
    """파이프라인 키프레임으로는 정보 부족, 밝기 보정 프레임으로는 충분한 설명을 돌려주는 가짜 VLM."""

    async def describe_scene(self, images, context):
        self.calls.append(("describe_scene", {"images": list(images), "context": context}))
        if context.get("image_source") == CORRECTED_NOTE:
            return SceneOutput(text=GOOD_SCENE.text, low_info=False)
        return SceneOutput(text=LOW_SCENE.text, low_info=True)


@pytest.fixture(scope="session")
def pipeline_video(make_video):
    return make_video("에이전트.mp4", "testsrc2=s=320x180:r=30:d=3")


@pytest.fixture
def calls(monkeypatch):
    log = []

    async def fake_measure(video, seg, config):
        log.append("measure_pattern")
        return PatternMeasurement(area_pct=45.0, pairs=6, cpd=2.5, source=f"vendor-vdcorefs@{REVISION[:12]}")

    async def fake_gradcam(video, seg, keyframes, config, *, detector=None):
        log.append("get_gradcam")
        return [GradcamRegion(ms=ms, bbox=(0.1, 0.1, 0.6, 0.6), concentration=0.5) for ms in keyframes]

    monkeypatch.setattr(orchestrator_module, "measure_pattern", fake_measure)
    monkeypatch.setattr(orchestrator_module, "get_gradcam", fake_gradcam)
    return log


def make(tmp_path, video, *, describer=None, config=None, cnn=(STATIC,), vendor=(FLASH,)):
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(video.parent,))
    detectors = {"cnn": FakeDetector("cnn", cnn), "vendor": FakeDetector("vendor", vendor)}
    describer = describer or FakeSceneDescriber(GOOD_SCENE.text, captions=["앞 장면", "뒤 장면"] * 8, scene_line=SCENE_LINE)
    return PipelineOrchestrator(settings, config or CONFIG, detectors=detectors, describer=describer)


async def run_job(pipeline, video):
    started = await pipeline.start(str(video))
    async with asyncio.timeout(120):
        await pipeline.tasks[started["job_id"]]
    status = pipeline.status(started["job_id"])
    assert status["status"] == "completed", status
    return started["job_id"], PipelineResult.model_validate(pipeline.result(started["job_id"]))


async def test_agent_runs_inside_job_when_enabled(tmp_path, pipeline_video, calls):
    describer = LowThenClearDescriber(captions=["앞 장면", "뒤 장면"] * 8, scene_line=SCENE_LINE)
    pipeline = make(tmp_path, pipeline_video, describer=describer, config=agent_config(tmp_path, enabled=True))
    try:
        _, result = await run_job(pipeline, pipeline_video)
        static, flash = result.segments
        assert steps(static.agent) == [("measure_pattern", "skipped"), ("get_gradcam", "skipped"),
                                       ("corrected_frames", "ok")]
        assert steps(flash.agent) == [("corrected_frames", "ok")]
        for item in (static, flash):
            assert "VLM_LOW_INFO" in item.gate.reasons                 # 보강 후에도 게이트 사유는 그대로
            assert item.agent.resolved == ["VLM_LOW_INFO"] and item.agent.tool_calls == 1
            assert item.agent.scene.text == GOOD_SCENE.text and item.evidence.scene.low_info is True
            assert item.subtitle.source == "agent" and item.subtitle.scene_line == SCENE_LINE
            assert item.agent.pipeline_subtitle.source == "pipeline" and item.agent.pipeline_subtitle.low_info is True
        corrected = [call for name, call in describer.calls
                     if name == "describe_scene" and call["context"].get("image_source") == CORRECTED_NOTE]
        assert len(corrected) == 2
        assert all(image.startswith(b"\xff\xd8") for call in corrected for image in call["images"])
        assert [event.description for event in result.warning.events] == WARNINGS
        assert pipeline.capabilities()["agent_auto"] is True
    finally:
        await pipeline.close()


async def test_reinforce_on_demand_is_cached_and_updates_warning(tmp_path, pipeline_video, calls):
    describer = LowThenClearDescriber(captions=["앞 장면", "뒤 장면"] * 8, scene_line=SCENE_LINE)
    pipeline = make(tmp_path, pipeline_video, describer=describer)      # agent.enabled: false (기본값)
    try:
        job_id, before = await run_job(pipeline, pipeline_video)
        static, flash = before.segments
        assert static.agent is None and flash.agent is None
        assert [event.description for event in before.warning.events] == WARNINGS
        reply = await pipeline.reinforce(job_id, flash.segment.segment_id)
        assert reply["cached"] is False and reply["agent"]["resolved"] == ["VLM_LOW_INFO"]
        assert reply["subtitle"]["source"] == "agent" and reply["gate"] == flash.gate.model_dump(mode="json")
        count = len(describer.calls)
        again = await pipeline.reinforce(job_id, flash.segment.segment_id)
        assert again["cached"] is True and again["agent"] == reply["agent"] and len(describer.calls) == count
        after = PipelineResult.model_validate(pipeline.result(job_id))
        assert after.segments[0] == static                                 # 다른 구간은 그대로
        assert [event.description for event in after.warning.events] == WARNINGS    # 보강 전후 같은 경고

        # 보강 결과는 질의응답 관찰 문장에도 들어간다.
        answer = await answer_pipeline_question(pipeline, fake_service(), "", job_id, flash.segment.segment_id)
        text = answer["text"]
        assert "보강 에이전트의 장면 설명 · " + GOOD_SCENE.text in text
        assert "보강 에이전트 · 도구 1회 사용(예산 6회): 밝기 보정 프레임 성공. 화면 정보 부족은 보강으로 해소됨." in text
        assert "건너뛰기 자막(보강 에이전트) · " + SCENE_LINE in text and answer["pipeline"]["reinforced"] is True
        untouched = await answer_pipeline_question(pipeline, fake_service(), "", job_id, static.segment.segment_id)
        assert "보강 에이전트 · 아직 실행하지 않음" in untouched["text"]
    finally:
        await pipeline.close()


async def test_toolbox_skips_tools_that_do_not_apply(tmp_path, pipeline_video):
    flash = record(["VLM_LOW_INFO"], evidence=SegmentEvidence(scene=LOW_SCENE, adjacent=AdjacentScenes(prev=[], next=[])))
    default = make(tmp_path / "a", pipeline_video)
    narrow = make(tmp_path / "b", pipeline_video, config=agent_config(tmp_path, adjacent_scenes=1))
    unconfigured = make(tmp_path / "c", pipeline_video)
    unconfigured.describer, unconfigured.configuration_message = None, "Gemini API 키를 설정하세요."

    def check(pipeline, tool):
        return PipelineToolbox(pipeline, pipeline_video).check(tool, AgentState(record=flash, evidence=flash.evidence))

    try:
        assert check(default, "corrected_frames").startswith("키프레임이 없어")
        assert check(default, "measure_pattern") == "정적 공간 패턴 구간에만 해당"
        assert check(default, "get_gradcam") == "CNN이 판정한 구간에만 해당"
        assert check(default, "transcript").startswith("설정에서 대사 수집이 꺼져 있음")
        assert check(default, "adjacent_scenes") is None          # 에이전트는 파이프라인(1)보다 넓게(2) 본다
        assert check(default, "median_composite") is None
        assert check(narrow, "adjacent_scenes").startswith("파이프라인이 같은 범위")
        assert check(unconfigured, "median_composite") == "Gemini API 키를 설정하세요."
        assert check(unconfigured, "transcript").startswith("설정에서")   # 장면 설명이 필요 없는 도구는 그대로 판단
    finally:
        for pipeline in (default, narrow, unconfigured):
            await pipeline.close()


async def test_reinforce_refuses_certain_segments_and_keeps_subtitle_without_new_evidence(
        tmp_path, pipeline_video, calls):
    pipeline = make(tmp_path, pipeline_video)       # 장면 설명 충분 → 정적 패턴 구간만 SCORE_MARGIN
    try:
        job_id, result = await run_job(pipeline, pipeline_video)
        static, flash = result.segments
        assert static.gate.reasons == ["SCORE_MARGIN"] and flash.gate.uncertain is False
        with pytest.raises(ValueError, match="불확실"):
            await pipeline.reinforce(job_id, flash.segment.segment_id)
        reply = await pipeline.reinforce(job_id, static.segment.segment_id)
        # 측정·Grad-CAM이 이미 있어 모두 건너뜀 → 예산 0회, 자막은 파이프라인 자막 그대로.
        assert reply["agent"]["tool_calls"] == 0
        assert [action["status"] for action in reply["agent"]["actions"]] == ["skipped", "skipped"]
        assert reply["subtitle"] == static.subtitle.model_dump(mode="json")
        with pytest.raises(ValueError, match="구간"):
            await pipeline.reinforce(job_id, f"{static.segment.segment_id[:12]}-s999")
    finally:
        await pipeline.close()


# --- 파이프라인 구간 질의응답 ------------------------------------------------------------------------------------

def fake_service(generator=None, consumed=None):
    """기존 LocalSubtitleService 대신 쓰는 가짜(지식그래프·근거 카드는 실제 저장소 파일, PDF 색인 없음)."""
    return SimpleNamespace(rag=SimpleNamespace(generator=generator or SimpleNamespace()), configuration_message=None,
                           data_dir=None, _consume_request=lambda: (consumed if consumed is not None else []).append(1))


def test_needed_steps_follow_segment_and_question():
    static = record(["SCORE_MARGIN"], hazard="정적 공간 패턴", source="cnn")
    assert needed_steps(static, "왜 검출됐나요?", True) == ["scene", "measurement", "gradcam"]
    assert needed_steps(static, "앞 장면은 뭐였나요?", True) == ["scene", "measurement", "gradcam", "adjacent"]
    assert needed_steps(static, "앞 장면은 뭐였나요?", False) == ["scene", "measurement", "gradcam"]
    assert needed_steps(record(["VLM_LOW_INFO"]), "왜?", True) == ["scene"]


async def test_near_criteria_is_never_resolved_and_the_rewrite_keeps_closeness():
    """05 §2.1: NEAR_CRITERIA는 측정이 비어 있을 때만 measure_pattern. 해결 개념이 없고 자막은 기준 근처를 밝힌다."""
    config = load_config()
    engine = DetectedSegment(segment_id=f"{MEDIA[:12]}-s001", start_ms=500, end_ms=1500, hazard_type="정적 공간 패턴",
                             source="vendor", model={"name": "lumi-1.1", "version": "d7b1e87"})
    check = CriteriaCheck(measure="pattern_area", criterion="pattern_area_min", value=0.41, threshold=0.4, near=True)
    gate = GateDecision(uncertain=True, reasons=["NEAR_CRITERIA"], config_hash=config.config_hash,
                        criteria=CriteriaComparison(status="compared", checks=[check]))
    original = record(["NEAR_CRITERIA"]).model_copy(update={
        "segment": engine, "gate": gate, "evidence": SegmentEvidence(keyframes_ms=[700], scene=GOOD_SCENE),
        "errors": {"measurement": "판정 엔진의 프레임 측정에 이 구간의 정적 패턴 값이 없습니다."}})
    measured = PatternMeasurement(area_pct=41.0, pairs=12, cpd=3.0, source="lumi-1.1@d7b1e87")

    def fill(state):
        state.evidence = state.evidence.model_copy(update={"measurement": measured})
        return "면적 41%"

    toolbox = FakeToolbox(results={"measure_pattern": fill})
    updated = await SegmentAgent(config, toolbox, FakeSceneDescriber(scene_line=SCENE_LINE)).reinforce(original)
    assert toolbox.runs == ["measure_pattern"] and updated.agent.resolved == []
    assert updated.gate == gate and updated.segment == engine                     # 판정·게이트는 그대로
    assert updated.evidence.measurement == measured and "measurement" not in updated.errors
    assert updated.subtitle.source == "agent"
    assert updated.subtitle.reason_line == "화면의 약 41%로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."
    # 측정이 이미 있으면 예산을 쓰지 않고 건너뛰고, 새 근거가 없으니 자막도 다시 쓰지 않는다.
    skipped = await SegmentAgent(config, FakeToolbox(skips={"measure_pattern": "정적 패턴 측정이 이미 있음"}),
                                 FakeSceneDescriber(scene_line=SCENE_LINE)).reinforce(original)
    assert steps(skipped.agent) == [("measure_pattern", "skipped")] and skipped.agent.tool_calls == 0
    assert skipped.subtitle == original.subtitle


def test_observations_state_criteria_closeness_and_not_comparable():
    """답변 근거 문장(08 §1.1, G05): 기준에 가깝다는 사실과 비교하지 않은 이유를 밝히고, 판정은 그대로라고 적는다."""
    engine = DetectedSegment(segment_id=f"{MEDIA[:12]}-s001", start_ms=500, end_ms=1500, hazard_type="정적 공간 패턴",
                             source="vendor", model={"name": "lumi-1.1", "version": "d7b1e87"})
    checks = [CriteriaCheck(measure="pattern_area", criterion="pattern_area_min", value=0.41, threshold=0.4, near=True),
              CriteriaCheck(measure="pattern_pairs", criterion="pattern_min_pairs", value=12, threshold=6, near=False)]
    near = record(["NEAR_CRITERIA"]).model_copy(update={
        "segment": engine, "evidence": SegmentEvidence(scene=GOOD_SCENE, measurement=PatternMeasurement(
            area_pct=41.0, pairs=12, cpd=3.0, source="lumi-1.1@d7b1e87")),
        "gate": GateDecision(uncertain=True, reasons=["NEAR_CRITERIA"], config_hash=CONFIG.config_hash,
                             criteria=CriteriaComparison(status="compared", checks=checks))})
    lines = observation_lines(near, {})
    assert ("기준 비교 · lumi-1.1@d7b1e87의 같은 버전 측정과 기준값: 면적 중앙값 41.0%(기준값 40.0%, 기준에 가까움), "
            "명암 쌍 중앙값 12쌍(기준값 6쌍, 기준과 차이가 있음). 기준에 가까워도 판정은 바뀌지 않으며 경고를 유지합니다.") in lines
    assert any("측정값이 같은 엔진 버전의 판정 기준값에 가까움" in line for line in lines)
    assert "정적 패턴 측정 · 면적 41%, 명암 12쌍, 3 cpd (설명 근거이며 판정에 쓰지 않음)." in lines
    assert not any(word in line for line in lines for word in ("않을 수", "아닐 수", "위험하지"))

    other = near.model_copy(update={
        "evidence": SegmentEvidence(scene=GOOD_SCENE, measurement=PatternMeasurement(
            area_pct=41.0, pairs=6, cpd=3.0, source=f"vendor-vdcorefs@{REVISION[:12]}")),
        "gate": GateDecision(uncertain=False, reasons=[], config_hash=CONFIG.config_hash,
                             criteria=CriteriaComparison(status="not_comparable"))})
    lines = observation_lines(other, {})
    assert (f"정적 패턴 측정 · 면적 41%, 명암 6쌍, 3 cpd (측정 엔진 vendor-vdcorefs@{REVISION[:12]}가 판정 엔진과 달라 "
            "기준 비교에 쓰지 않음).") in lines
    assert "기준 비교 · 측정이 판정 엔진과 다른 엔진으로 잰 값이라 기준과 비교하지 않음(not_comparable)." in lines
    assert not any(line.startswith("기준 비교 · ") for line in observation_lines(record(["VLM_LOW_INFO"]), {}))


async def test_question_reads_cache_and_computes_only_missing_evidence(tmp_path, pipeline_video, calls):
    pipeline = make(tmp_path, pipeline_video, vendor=(), describer=FakeSceneDescriber(fail=True))
    try:
        job_id, result = await run_job(pipeline, pipeline_video)
        (item,) = result.segments
        assert item.evidence.scene is None and item.errors["scene"] == "가짜 VLM 실패"
        pipeline.describer = FakeSceneDescriber(GOOD_SCENE.text)        # 이제 VLM이 응답한다
        answer = await answer_pipeline_question(pipeline, fake_service(), "이 구간은 왜 검출됐나요?",
                                                job_id, item.segment.segment_id)
        # 비어 있던 장면 설명만 새로 계산. 측정·Grad-CAM은 캐시, 묻지 않은 앞뒤 장면은 계산하지 않는다.
        assert answer["agent_steps"] == [{"action": "pipeline_evidence", "step": "scene", "status": "ok"}]
        assert calls == ["measure_pattern", "get_gradcam"]
        text = answer["text"]
        assert text.startswith("0.5–1.5초 · 정적 공간 패턴") and "이 장면의 검출 기록" in text
        assert "판정 · 8클래스 CNN이 정적 공간 패턴으로 판정 (구간 점수 0.55, 판정 기준 0.50)" in text
        assert "정적 패턴 측정 · 면적 45%, 명암 6쌍, 2.5 cpd" in text and "Grad-CAM · 키프레임" in text
        assert "장면 설명 · " + GOOD_SCENE.text in text and "점수가 판정 기준에 가까움" in text
        assert "확인하기 어려운 항목 · 앞뒤 장면: 가짜 VLM 실패" in text
        # 장면 설명 모델이 실패했던 구간이라 건너뛰기 자막은 만들지 않았다(M7: 위험 유형만). 그 사유도 그대로 남는다.
        assert answer["pipeline"]["missing"] == {"adjacent": "가짜 VLM 실패", "subtitle": NO_SCENE_SUBTITLE}
        assert answer["pipeline"]["uncertain"] is True
        assert answer["mode"] == "retrieved" and answer["sources"]           # 지식그래프·근거 카드 출처
        again = await answer_pipeline_question(pipeline, fake_service(), "이 구간은 왜 검출됐나요?",
                                               job_id, item.segment.segment_id)
        assert again["agent_steps"] == []                                    # 다음 질문은 저장된 근거를 쓴다
        with pytest.raises(ValueError, match="600"):
            await answer_pipeline_question(pipeline, fake_service(), "가" * 601, job_id, item.segment.segment_id)
        with pytest.raises(ValueError, match="구간"):
            await answer_pipeline_question(pipeline, fake_service(), "왜?", job_id,
                                           f"{item.segment.segment_id[:12]}-s999")
    finally:
        await pipeline.close()


async def test_question_does_not_invent_failed_evidence(tmp_path, pipeline_video, calls):
    pipeline = make(tmp_path, pipeline_video, vendor=(), describer=FakeSceneDescriber(fail=True))
    try:
        job_id, result = await run_job(pipeline, pipeline_video)
        (item,) = result.segments
        answer = await answer_pipeline_question(pipeline, fake_service(), "앞뒤 장면은 어땠나요?",
                                                job_id, item.segment.segment_id)
        assert [(step["step"], step["status"]) for step in answer["agent_steps"]] == [
            ("scene", "failed"), ("adjacent", "failed")]
        text = answer["text"]
        assert "장면 설명 · " not in text and "앞 장면 · " not in text
        assert "확인하기 어려운 항목 · " in text and "장면 설명: 가짜 VLM 실패" in text
        assert "앞뒤 장면: 가짜 VLM 실패" in text
    finally:
        await pipeline.close()


async def test_question_passes_observations_to_answer_generator(tmp_path, pipeline_video, calls):
    class FakeGenerator:
        def __init__(self):
            self.contexts = []

        async def generate_chat(self, context):
            self.contexts.append(context)
            return "반복 무늬가 화면을 넓게 덮어 건너뛰었어요.", []

    generator, consumed = FakeGenerator(), []
    pipeline = make(tmp_path, pipeline_video, vendor=())
    try:
        job_id, result = await run_job(pipeline, pipeline_video)
        (item,) = result.segments
        answer = await answer_pipeline_question(pipeline, fake_service(generator, consumed), "왜 건너뛰었나요?",
                                                job_id, item.segment.segment_id)
        (context,) = generator.contexts
        assert context["selected_event"] is True and context["detected_types"] == ["정적 공간 패턴"]
        assert context["event_observations"][0].startswith("판정 · 8클래스 CNN")
        assert any(line.startswith("불확실 게이트 · ") for line in context["event_observations"])
        assert answer["mode"] == "generated" and consumed == [1]
        assert "반복 무늬가 화면을 넓게 덮어 건너뛰었어요." in answer["text"] and "이 장면의 검출 기록" in answer["text"]
    finally:
        await pipeline.close()
