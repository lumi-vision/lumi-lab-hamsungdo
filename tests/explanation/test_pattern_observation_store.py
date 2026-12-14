"""P2.1. The service and SQLite are real, with synthetic media and explicit model substitutes."""

import builtins
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.mcp_server import main as mcp_main
from core.explanation import orchestrator as pipeline_module
from core.explanation import qa
from core.explanation.config import load_config
from core.explanation.contracts import DetectedSegment, KeyframeQuality, PatternMeasurement, SegmentRecord
from core.explanation.orchestrator import PipelineOrchestrator
from core.explanation.qa import answer_pipeline_question
from core.explanation.store import cache_key
from core.explanation.tools import scene
from core.explanation.tools.scene import restore_pattern_observation
from core.explanation.vlm.base import PatternSceneOutput
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from knowledge.graph import graph
from knowledge.graph.features import STATIC_PATTERN
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import MediaMetadata


class StaticDetector:
    source = "vendor"
    version = "test"

    async def detect(self, video, media_id):
        return [DetectedSegment(
            segment_id=f"{media_id[:12]}-s001", source=self.source, model={"name": "lumi-1.1", "version": self.version},
            hazard_type=STATIC_PATTERN, start_ms=200, end_ms=900,
        )]


class Observer(FakeSceneDescriber):
    def __init__(self, ids, *, fail=False):
        super().__init__(fail=fail)
        self.ids = ids

    async def observe_pattern(self, images, context):
        assert not self.fail, "a stored observation must not call the VLM again"
        self.calls.append(("observe_pattern", (images, context)))
        fields = {} if self.ids == "missing" else {"confirmed_feature_ids": self.ids}
        return PatternSceneOutput(text="밝은 벽에 여러 무늬가 보입니다.", low_info=False, **fields)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    # Distinct frames and frame times let the test check the subset sent to the VLM.
    async def frames(*_):
        times = [250, 350, 450, 550, 650]
        return SimpleNamespace(keyframes_ms=times, keyframe_quality=[
            KeyframeQuality(ms=ms, sharpness=1, luma_mean=0.5, saturated_ratio=0) for ms in times
        ])

    async def jpeg(path, ms, *_):
        return str(ms).encode()

    async def measure(*_):
        return PatternMeasurement(area_pct=0.0, pairs=0, cpd=0.0, source="fixture")

    monkeypatch.setattr(pipeline_module, "select_keyframes", frames)
    monkeypatch.setattr(pipeline_module, "measure_pattern", measure)
    monkeypatch.setattr(scene, "keyframe_jpeg", jpeg)
    return Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,))


def make_service(settings, observer):
    config = load_config()
    config = config.model_copy(update={"evidence": config.evidence.model_copy(update={"adjacent_scenes": 0})})
    return PipelineOrchestrator(settings, config, detectors={"vendor": StaticDetector()}, describer=observer)


async def complete(service, video):
    identity = identify_media(video)
    version = service.model_version()
    config_hash = service.config.config_hash
    job_id = cache_key(identity.media_id, version, config_hash)
    service.store.create(job_id, identity.media_id, str(video), version, config_hash)
    result = await service.run(video, identity.media_id,
                               MediaMetadata(duration_ms=1000, width=160, height=90, fps=25))
    service.store.complete(job_id, result)
    return job_id, result.segments[0]


def raw_record(service, job_id):
    return json.loads(service.store.db.execute("SELECT record FROM segments WHERE job_id=?", (job_id,)).fetchone()[0])


def verify_private_fields_absent(response):
    payload = json.dumps(response)
    for key in ('"pattern_observation"', '"confirmed_feature_ids"', '"scene_key"'):
        assert key not in payload


async def test_restart_and_public_question_use_the_original_observation(tmp_path, settings, monkeypatch):
    video = tmp_path / "original.mp4"
    video.write_bytes(b"synthetic original content")
    provider = Observer(["repetition", "luminance_contrast", "bad"])
    service = make_service(settings, provider)
    job, record = await complete(service, video)
    sid = record.segment.segment_id
    payload = raw_record(service, job)["evidence"]
    assert [name for name, _ in provider.calls].count("observe_pattern") == 1
    assert "describe_scene" not in [name for name, _ in provider.calls]
    assert payload["pattern_observation"]["frames_ms"] == [250, 450, 650]
    assert payload["pattern_observation"]["confirmed_feature_ids"] == ["repetition", "luminance_contrast"]
    assert set(payload["pattern_observation"]) == {"frames_ms", "confirmed_feature_ids", "prompt_version", "scene_key"}
    await service.close()

    restarted = make_service(settings, Observer([], fail=True))
    memory = graph.load_knowledge_graph()
    monkeypatch.setattr(graph, "_load", lambda: memory)
    blocked = {"hazard_knowledge.json", "hazard_research.json", "kg_snapshot.json", "kg_mapping.yaml",
               "pdf_evidence.json"}

    def guard(opener):
        def read(path, *args, **kwargs):
            if not isinstance(path, int) and Path(path).name in blocked:
                pytest.fail(f"runtime knowledge file read: {Path(path).name}")
            return opener(path, *args, **kwargs)
        return read

    monkeypatch.setattr(builtins, "open", guard(builtins.open))
    monkeypatch.setattr(io, "open", guard(io.open))
    restored = restarted.internal_segment_record(job, sid)
    observation = restore_pattern_observation(restored)
    assert observation.scene.media_id == identify_media(video).media_id
    assert observation.frames_ms == (250, 450, 650)
    assert observation.model == provider.model
    assert restarted.segment_record(job, sid) == restored.model_dump(mode="json", by_alias=True)
    monkeypatch.setattr(mcp_main, "PipelineOrchestrator", lambda *_a, **_kw: restarted)
    monkeypatch.setattr(qa, "chat_backend", lambda *_: SimpleNamespace(rag=SimpleNamespace(generator=None)))
    private, public = mcp_main.create_servers(settings)
    arguments = {"job_id": job, "segment_id": sid}
    question = {"question": "이 장면에서 보이는 무늬와 관련한 연구는?", "pipeline_job_id": job, "segment_id": sid}
    try:
        tools = {tool.name: tool.input_schema for tool in await public.list_tools()}
        assert set(tools["get_segment_evidence"]["properties"]) == {"job_id", "segment_id"}
        assert set(tools["ask_hazard_question"]["properties"]) == {
            "question", "previous_topic", "pipeline_job_id", "segment_id", "hazard_types",
        }
        for server in (private, public):
            for tool, args in [("get_pipeline_result", {"job_id": job}), ("get_segment_evidence", arguments)]:
                result = (await server.call_tool(tool, args)).structured_content
                verify_private_fields_absent(result)
        answer = (await public.call_tool("ask_hazard_question", question)).structured_content
        verify_private_fields_absent(answer)
        assert {"text", "sources", "mode", "evidence_paths", "unavailable"} <= answer.keys()
        assert all(set(link) == {"title", "url"} for link in answer["sources"])
        assert any(link["title"].startswith("W79-9") for link in answer["sources"])
        assert any(link["title"].startswith("W79-10") for link in answer["sources"])
        assert restarted.describer.calls == []

        class Generator:
            async def generate_chat(self, context):
                card = context["sources"]["W79-9"]
                assert card["limit"] and card["condition"]
                assert card["장면에서 확보한 특징 관련 연구"][0]["역할"] == "근거"
                return "명암 대비와 반복 무늬에 관한 연구를 참고할 수 있어요.", ["W79-9"]

        monkeypatch.setattr(qa, "chat_backend", lambda *_: SimpleNamespace(
            rag=SimpleNamespace(generator=Generator()), _consume_request=lambda: None,
        ))
        generated = (await public.call_tool("ask_hazard_question", question)).structured_content
        assert generated["mode"] == "generated" and restarted.describer.calls == []
        assert any(link["title"].startswith("W79-9") for link in generated["sources"])
        # Existing cached evidence update path must keep the private data out of the response and on disk.
        original = restarted.store.record(job, sid)
        restarted.store.save_record(job, original)
        assert raw_record(restarted, job)["evidence"]["pattern_observation"] == payload["pattern_observation"]
    finally:
        await restarted.close()


@pytest.mark.parametrize("ids,status", [
    ([], "unconfirmed"), (None, "unavailable"), ("missing", "missing"), (["unregistered"], "unavailable"),
])
async def test_storage_retains_feature_result_states(tmp_path, settings, ids, status):
    video = tmp_path / "original.mp4"
    video.write_bytes(b"fixture")
    service = make_service(settings, Observer(ids))
    job, record = await complete(service, video)
    try:
        stored = service.store.record(job, record.segment.segment_id).evidence.pattern_observation
        assert stored.status == status
        payload = raw_record(service, job)["evidence"]["pattern_observation"]
        if ids == "missing":
            assert "confirmed_feature_ids" not in payload
        else:
            assert payload["confirmed_feature_ids"] == ([] if ids == [] else None)
    finally:
        await service.close()


@pytest.mark.pdf
async def test_restored_scene_can_cite_rebuilt_pdf(tmp_path, settings, monkeypatch):
    folder = os.getenv("LUMI_TEST_P21_PDF_DIR")
    if not folder:
        pytest.skip("Requires separately rebuilt approved PDF index (LUMI_TEST_P21_PDF_DIR).")
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", folder)
    video = tmp_path / "original.mp4"
    video.write_bytes(b"fixture")
    provider = Observer(["repetition"])
    original = make_service(settings, provider)
    job, record = await complete(original, video)
    await original.close()
    restarted = make_service(settings, Observer([], fail=True))
    service = SimpleNamespace(data_dir=tmp_path, rag=SimpleNamespace(generator=None))
    try:
        answer = await answer_pipeline_question(restarted, service, "Study 9 preliminary results and pattern size",
                                                job, record.segment.segment_id)
        path = next(p for p in answer["evidence_paths"] if p["passage_id"] == "PDF-W79-14-1")
        assert path["page"] == 21 and path["rule_ids"] == [] and path["card_id"] == "W79-10"
        assert any("Study 9 · Discussion (예비 결과)" in s["title"] for s in answer["sources"])
        assert restarted.describer.calls == []
    finally:
        await restarted.close()


async def test_legacy_record_fallback_and_scope_binding(tmp_path, settings, monkeypatch):
    video = tmp_path / "original.mp4"
    video.write_bytes(b"first")
    service = make_service(settings, Observer(["repetition", "luminance_contrast"]))
    job, record = await complete(service, video)
    try:
        old = SegmentRecord.model_validate(record.model_dump(by_alias=True))
        assert old.evidence.pattern_observation is None
        for media_id, sid, first in [
            ("f" * 64, "f" * 12 + "-s001", 200),
            (record.media_id, record.media_id[:12] + "-s002", 200),
            (record.media_id, record.segment.segment_id, 201),
        ]:
            mismatched = record.model_copy(update={"media_id": media_id, "segment": record.segment.model_copy(
                update={"segment_id": sid, "start_ms": first})})
            assert restore_pattern_observation(mismatched) is None

        original = service.model_version()
        with monkeypatch.context() as patch:
            patch.setattr(scene, "OBSERVATION_PROMPT_VERSION", "future")
            patch.setattr(pipeline_module, "OBSERVATION_PROMPT_VERSION", "future")
            assert original != service.model_version()
            assert job != cache_key(record.media_id, service.model_version(), service.config.config_hash)
            assert restore_pattern_observation(record) is None

        # Scene text alone never restores IDs. A legacy positive measurement can supply research keys.
        old.evidence.measurement = PatternMeasurement(area_pct=45.0, pairs=6, cpd=0, source="fixture")
        service.store.save_record(job, old)
        answer = await answer_pipeline_question(service, SimpleNamespace(rag=SimpleNamespace(generator=None)),
                                                "이 무늬의 근거가 뭐예요?", job, old.segment.segment_id)
        assert any(link["title"].startswith("W79-10") for link in answer["sources"])
        assert all(not link["title"].startswith(("W79-9", "W79-4")) for link in answer["sources"])
        assert [name for name, _ in service.describer.calls].count("observe_pattern") == 1
    finally:
        await service.close()
