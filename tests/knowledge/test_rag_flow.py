"""Graph retrieval, grounded generation, durable cache and transparent failures."""

import asyncio
import copy
import json

import pytest

from knowledge.graph.hazard_knowledge import KnowledgeGraph
from shared.config import PROJECT_ROOT
from core.explanation.hazard_subtitles.rag import HazardRag

MODEL = "gemini-3.5-flash-lite"
RED = "적색 플래시"


@pytest.fixture
def graph(tmp_path):
    path = tmp_path / "knowledge.json"
    path.write_bytes((PROJECT_ROOT / "knowledge/sources/hazard_knowledge.json").read_bytes())
    return path


class FakeGenerator:
    def __init__(self):
        self.contexts = []
        self.invalid = False
        self.fail = False
        self.block = None
        self.entered = asyncio.Event()
        self._api_key = "do-not-record-this-key"

    async def generate(self, context):
        self.contexts.append(copy.deepcopy(context))
        self.entered.set()
        if self.block is not None:
            await self.block.wait()
        await asyncio.sleep(0)
        if self.fail:
            raise ValueError("do-not-record-this-key raw provider details private-video.mp4")
        return {
            "risk_type": context["risk_type"],
            "explanation": "강한 붉은색 계열의 변화가 빠르게 반복되는 유형입니다.",
            "source_ids": ["invented-source"] if self.invalid else [context["sources"][0]["id"]],
        }


def create_rag(tmp_path, graph, generator=None, usage=None, **kwargs):
    def consume():
        if usage is not None:
            usage.append("request")
    return HazardRag(tmp_path / "rag", MODEL, consume, generator=generator,
                     graph_loader=lambda: KnowledgeGraph.model_validate_json(graph.read_bytes()), **kwargs)


@pytest.mark.asyncio
async def test_actual_retrieval_enters_generation_and_trace_with_real_citations(tmp_path, graph):
    generator, usage = FakeGenerator(), []
    rag = create_rag(tmp_path, graph, generator, usage)
    try:
        result = await rag.generate([RED])
        entry = result["explanations"][0]
        context = generator.contexts[0]
        assert context["scope"] == "type_meaning" and context["risk_type"] == RED
        assert context["type_id"] == "hazard:red_flash"
        assert context["definition_id"] == "definition:red_flash"
        assert context["definition_text"] == "강한 적색 계열의 변화가 빠르게 반복되는 유형입니다."
        assert context["sources"] and all(source["revision"] in source["url"] for source in context["sources"])
        assert entry["generation_status"] == "generated"
        assert entry["cache_hit"] is False
        assert entry["description"] == "강한 붉은색 계열의 변화가 빠르게 반복되는 유형입니다."
        assert len(entry["sources"]) == 1 and entry["sources"][0]["id"] == context["sources"][0]["id"]
        trace = rag.trace(entry["trace_id"])
        assert trace["status"] == "generated" and trace["scope"] == "type_meaning"
        assert trace["retrieval"] == context
        prompt_context = json.loads(trace["request"]["contents"][0]["parts"][0]["text"])["retrieved_context"]
        assert prompt_context == context
        assert trace["output"]["source_ids"] == [context["sources"][0]["id"]]
        assert trace["validation"] == "schema_type_and_citations_checked"
        serialized = json.dumps(trace)
        assert "do-not-record-this-key" not in serialized and "private-video.mp4" not in serialized
        assert usage == ["request"] and not rag.needs_generation([RED])
        repeated = await rag.generate([RED])
        assert repeated["explanations"][0]["cache_hit"] is True
        assert len(usage) == 1
    finally:
        rag.close()


@pytest.mark.asyncio
async def test_duplicate_and_concurrent_requests_generate_once_and_survive_restart(tmp_path, graph):
    generator, usage = FakeGenerator(), []
    rag = create_rag(tmp_path, graph, generator, usage)
    outputs = await asyncio.gather(rag.generate([RED, RED]), rag.generate([RED]), rag.generate([RED]))
    assert len(generator.contexts) == len(usage) == 1
    trace_id = outputs[0]["explanations"][0]["trace_id"]
    assert {output["explanations"][0]["trace_id"] for output in outputs} == {trace_id}
    rag.close()
    replacement = FakeGenerator()
    rag = create_rag(tmp_path, graph, replacement, usage)
    try:
        output = await rag.generate([RED])
        assert output["explanations"][0]["generation_status"] == "generated"
        assert output["explanations"][0]["trace_id"] == trace_id
        assert replacement.contexts == [] and len(usage) == 1
        assert rag.trace(trace_id)["status"] == "generated"
    finally:
        rag.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change_version", [False, True])
async def test_changed_retrieved_text_invalidates_cache_even_without_version_bump(tmp_path, graph, change_version):
    generator = FakeGenerator()
    rag = create_rag(tmp_path, graph, generator)
    try:
        original = await rag.generate([RED])
        data = json.loads(graph.read_text(encoding="utf-8"))
        next(node for node in data["nodes"] if node["id"] == "definition:red_flash")["text"] = "적색 변화가 반복되는 유형입니다."
        if change_version:
            data["knowledge_version"] = "revised-v2"
        graph.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        assert rag.needs_generation([RED])
        revised = await rag.generate([RED])
        assert len(generator.contexts) == 2
        assert generator.contexts[-1]["definition_text"] == "적색 변화가 반복되는 유형입니다."
        assert revised["explanations"][0]["trace_id"] != original["explanations"][0]["trace_id"]
    finally:
        rag.close()


@pytest.mark.asyncio
async def test_unknown_missing_graph_and_unconfigured_generation_never_call_model(tmp_path, graph):
    generator, usage = FakeGenerator(), []
    rag = create_rag(tmp_path, graph, generator, usage)
    try:
        result = await rag.generate(["없는 유형"])
        assert not result["explanations"][0]["found"]
        assert result["explanations"][0]["description"] == "등록된 설명이 없습니다."
        assert not rag.needs_generation(["없는 유형"])
        graph.unlink()
        result = await rag.generate([RED])
        assert result["knowledge_version"] is None and not result["explanations"][0]["found"]
        assert usage == [] and generator.contexts == []
    finally:
        rag.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", [True, False])
async def test_configuration_guard_or_absent_generator_uses_no_budget(tmp_path, graph, configuration):
    generator, usage = FakeGenerator(), []
    rag = create_rag(tmp_path, graph, generator if configuration else None, usage,
                     configuration_message="무료 프로젝트 확인 필요" if configuration else None)
    try:
        assert not rag.needs_generation([RED])
        result = await rag.generate([RED])
        assert result["explanations"][0]["generation_status"] == "unavailable"
        assert usage == [] and generator.contexts == []
    finally:
        rag.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_citation", [False, True])
async def test_failed_generation_is_not_retried_until_explicit_request(tmp_path, graph, invalid_citation):
    generator, usage = FakeGenerator(), []
    generator.invalid = invalid_citation
    generator.fail = not invalid_citation
    rag = create_rag(tmp_path, graph, generator, usage)
    try:
        result = await rag.generate([RED])
        entry = result["explanations"][0]
        assert entry["generation_status"] == "failed"
        failed_trace = rag.trace(entry["trace_id"])
        assert failed_trace["status"] == "failed" and failed_trace["output"] is None
        assert "do-not-record-this-key" not in json.dumps(failed_trace)
        assert not rag.needs_generation([RED]) and rag.needs_generation([RED], retry_failed=True)
        await rag.generate([RED])
        assert len(generator.contexts) == len(usage) == 1
        generator.invalid = generator.fail = False
        retried = await rag.generate([RED], retry_failed=True)
        assert retried["explanations"][0]["generation_status"] == "generated"
        assert len(generator.contexts) == len(usage) == 2
    finally:
        rag.close()


@pytest.mark.asyncio
async def test_cancellation_persists_a_non_generated_trace_without_auto_retry(tmp_path, graph):
    generator = FakeGenerator()
    generator.block = asyncio.Event()
    rag = create_rag(tmp_path, graph, generator)
    try:
        task = asyncio.create_task(rag.generate([RED]))
        await asyncio.wait_for(generator.entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        entry = rag.read([RED])["explanations"][0]
        assert entry["generation_status"] == "failed"
        assert rag.trace(entry["trace_id"])["status"] == "cancelled"
        assert not rag.needs_generation([RED])
        await rag.generate([RED])
        assert len(generator.contexts) == 1
    finally:
        rag.close()


@pytest.mark.asyncio
async def test_completed_video_upgrades_rag_without_redetection_or_image_call(tmp_path, monkeypatch):
    from core.explanation.hazard_subtitles import service as service_module
    from core.explanation.hazard_subtitles.contracts import Hazard
    from core.explanation.hazard_subtitles.service import LocalSubtitleService
    from shared.config import Settings
    from shared.schemas import MediaMetadata

    video = tmp_path / "cached-video.mp4"
    video.write_bytes(b"source-for-identity")
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,))
    calls = []

    async def probe(*args):
        calls.append("probe")
        return MediaMetadata(duration_ms=6000, width=160, height=90, fps=30)

    async def extract(*args):
        calls.append("extract")
        return b"fake-jpeg"

    class Captioner:
        async def describe(self, *args):
            calls.append("image-description")
            return "장면 설명"

    monkeypatch.setattr(service_module, "probe_video", probe)
    monkeypatch.setattr(service_module, "extract_jpeg", extract)
    hazards = [Hazard(start_ms=4000, end_ms=5000, risk_types=[RED])]

    async def finish(service, job_id):
        async with asyncio.timeout(5):
            while service.status(job_id)["status"] in ("queued", "running"):
                await asyncio.sleep(0.01)
        assert service.status(job_id)["status"] == "completed"

    service = LocalSubtitleService(settings, captioner=Captioner(), free_project_confirmed=True)
    first = await service.start(str(video), hazards)
    await finish(service, first["job_id"])
    first_result = service.result(first["job_id"])
    assert calls == ["probe", "extract", "image-description"]
    await service.close()

    async def forbidden(*args):
        pytest.fail("A completed video must only upgrade its missing RAG generation")

    class ForbiddenCaptioner:
        async def describe(self, *args):
            pytest.fail("An existing scene caption must be reused")

    monkeypatch.setattr(service_module, "probe_video", forbidden)
    monkeypatch.setattr(service_module, "extract_jpeg", forbidden)
    monkeypatch.setattr(service_module, "detect_hazards", forbidden)
    generator = FakeGenerator()
    service = LocalSubtitleService(settings, captioner=ForbiddenCaptioner(), rag_generator=generator,
                                   free_project_confirmed=True)
    try:
        used_before = service.capabilities()["daily_requests_used"]
        upgraded = await service.start(str(video), hazards)
        assert upgraded["job_id"] == first["job_id"] and upgraded["cached"] is True
        await finish(service, upgraded["job_id"])
        result = service.result(upgraded["job_id"])
        assert result["subtitles"] == first_result["subtitles"]
        assert result["events"] == first_result["events"]
        assert result["hazard_explanations"][0]["generation_status"] == "generated"
        assert len(generator.contexts) == 1
        assert service.capabilities()["daily_requests_used"] == used_before + 1
    finally:
        await service.close()
