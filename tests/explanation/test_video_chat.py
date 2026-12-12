"""Whole-video tools, model-chosen lookup sequences and local MCP chat regressions."""

import json
from copy import deepcopy
from types import SimpleNamespace

import httpx2
import pytest

from core.explanation.hazard_subtitles.chat import answer_question
from core.explanation.hazard_subtitles.rag_generator import GeminiRagGenerator, RagGenerationError
from core.explanation.hazard_subtitles.video_chat import VideoTools

FIRST = {"channel": "lum", "relation": "overlap", "start_ms": 33.33, "end_ms": 833.33,
         "transitions": 7, "min_area_pct": 58.9275, "max_spacing_ms": 300.0,
         "spacing_stride": 2, "spacing_limit_ms": 333.3}
EVENTS = [
    {"event_id": "event-1", "start_ms": 0, "end_ms": 2600, "risk_types": ["휘도 플래시"],
     "measurements": {"휘도 플래시": [FIRST]}},
    {"event_id": "event-2", "start_ms": 7633, "end_ms": 9033, "risk_types": ["휘도 플래시"],
     "measurements": {"휘도 플래시": [{**FIRST, "min_area_pct": 75.6884, "max_spacing_ms": 133.33}]}},
]


def backend(events, generator=None):
    return SimpleNamespace(result=lambda _: {"events": events}, rag=SimpleNamespace(generator=generator),
                           configuration_message=None, _consume_request=lambda: None)


def choice(action, **kwargs):
    return {"action": action, "risk_type": "", "scene_numbers": [], "selection": "specified",
            "query": "", "card_id": "", "reason": "조회 목적", "answer": "", "source_ids": [], **kwargs}


def response(payload):
    return httpx2.Response(200, json={"candidates": [{"finishReason": "STOP",
                           "content": {"parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}}]})


def test_summary_counts_types_once_and_retains_ties_and_empty_results():
    events = deepcopy(EVENTS)
    events[0]["risk_types"] += ["적색 플래시", "적색 플래시"]
    events[1]["risk_types"] += ["적색 플래시"]
    summary = VideoTools(backend(events), "job").summarize_video()
    assert [r["count"] for r in summary["counts"]] == [2, 2]
    assert VideoTools(backend([]), "job").summarize_video()["counts"] == []


def test_comparison_precision_legacy_and_invalid_scene():
    tools = VideoTools(backend(EVENTS), "job")
    result = tools.read_scenes([], "휘도 플래시", "first_last")
    delta = result["differences"][0]["second_minus_first"]
    assert delta == {"transitions": 0, "min_area_pct": 16.7609, "max_spacing_ms": -166.67}
    with pytest.raises(ValueError):
        tools.read_scenes([999], "", "specified")
    legacy = deepcopy(EVENTS)
    legacy[1]["measurements"] = {}
    assert not VideoTools(backend(legacy), "job").read_scenes([1, 2], "", "specified")["differences"]
    incompatible = deepcopy(EVENTS)
    incompatible[1]["measurements"]["휘도 플래시"][0]["spacing_stride"] = 1
    assert not VideoTools(backend(incompatible), "job").read_scenes([1, 2], "", "specified")["differences"]


@pytest.mark.asyncio
async def test_model_chooses_followup_using_actual_summary_and_evidence(monkeypatch, tmp_path):
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    phases = []
    calls = []

    def handler(request):
        payload = json.loads(request.content)
        context = json.loads(payload["contents"][0]["parts"][0]["text"])
        history = context["results"]
        phases.append(len(history))
        if not history:
            return response(choice("summarize_video"))
        if len(history) == 1:
            summary = history[0]["result"]["counts"][0]
            assert summary["count"] == 2 and summary["risk_type"] == "휘도 플래시"
            return response(choice("read_scenes", risk_type=summary["risk_type"], selection="first_last"))
        if len(history) == 2:
            assert history[1]["result"]["differences"][0]["second_minus_first"]["min_area_pct"] == 16.7609
            return response(choice("search_evidence", risk_type="휘도 플래시", query="휘도 플래시 판정 기준"))
        assert "O01" in history[2]["result"]["sources"]
        return response(choice("finish", answer="휘도 플래시가 2구간에서 검출됐어요.",
                               source_ids=["video-summary", "scene-comparison", "O01"]))

    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    service = backend(EVENTS, generator)
    service.data_dir = tmp_path
    service._consume_request = lambda: calls.append(1)
    reply = await answer_question(service, "이 영상의 가장 많은 유형과 첫·마지막 구간을 비교하고 근거도 알려줘.", "job")
    assert phases == [0, 1, 2, 3] and len(calls) == 4
    assert reply["topic"] == "휘도 플래시"
    assert "16.7609" in reply["text"]
    assert [s.get("tool", s["action"]) for s in reply["agent_steps"]] == [
        "summarize_video", "read_scenes", "search_evidence", "answer"]


@pytest.mark.asyncio
async def test_single_selected_scene_uses_different_model_chosen_sequence():
    actions = []

    def handler(request):
        context = json.loads(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        actions.append(len(context["results"]))
        assert context["selected_scenes"] == [2]
        if not context["results"]:
            return response(choice("read_scenes", scene_numbers=[2]))
        return response(choice("finish", answer="선택한 장면의 기록을 확인했어요.", source_ids=["scene-2"]))

    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    reply = await answer_question(backend(EVENTS, generator), "이 장면의 기록은?", "job", "event-2")
    assert actions == [0, 1]
    assert "75.6884" in reply["text"]


@pytest.mark.asyncio
async def test_duplicate_model_call_stops_and_shows_real_retrieved_record():
    def handler(request):
        return response(choice("summarize_video"))
    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    reply = await answer_question(backend(EVENTS, generator), "영상 전체", "job")
    assert reply["mode"] == "fallback" and "반복" in reply["text"] and "2구간" in reply["text"]
    assert len(reply["agent_steps"]) == 1


@pytest.mark.asyncio
async def test_unknown_citations_and_invalid_arguments_are_rejected():
    from knowledge.graph.research_graph import load_research_graph

    for payload in [choice("finish", answer="근거", source_ids=["invented"]),
                    choice("read_scenes", scene_numbers=[True]),
                    choice("search_evidence", risk_type="미등록")]:
        generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite",
                                      httpx2.MockTransport(lambda _: response(payload)))
        with pytest.raises(RagGenerationError):
            await generator.choose_video_action({"tools": {"read_scenes": "", "search_evidence": "", "finish": ""}},
                                                {}, load_research_graph(), allow_tools=True)


@pytest.mark.asyncio
async def test_unavailable_model_multi_scene_and_empty_video_fallback():
    reply = await answer_question(backend(EVENTS), "비교", "job", event_ids=["event-1", "event-2"])
    assert "16.7609" in reply["text"] and not reply["agent_steps"]
    reply = await answer_question(backend([]), "영상 전체", "job")
    assert "저장된 검출 구간이 없어요" in reply["text"]
    reply = await answer_question(backend(EVENTS), "적색 플래시는 뭔가요?", "job")
    assert reply["topic"] == "적색 플래시" and reply["sources"]


@pytest.mark.asyncio
async def test_evidence_tool_keeps_explicit_type_and_invalid_selection_is_recoverable(monkeypatch, tmp_path):
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    tools = VideoTools(backend(EVENTS), "job")
    context = await tools.search_evidence("적색 플래시와 다른 점은?", "휘도 플래시", "")
    assert "O01" in context["sources"]
    phases = []

    def handler(request):
        context = json.loads(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        phases.append(len(context["results"]))
        if not context["results"]:
            return response(choice("read_scenes", scene_numbers=[999]))
        if len(context["results"]) == 1:
            assert "error" in context["results"][0]["result"]
            return response(choice("read_scenes", scene_numbers=[1]))
        return response(choice("finish", answer="첫 장면 기록을 확인했어요.", source_ids=["scene-1"]))

    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    reply = await answer_question(backend(EVENTS, generator), "첫 장면의 기록", "job")
    assert phases == [0, 1, 2] and reply["mode"] == "generated"


@pytest.mark.asyncio
async def test_nothing_detected_only_for_videos_without_segments_and_never_without_the_note():
    # 2026-12-08: "검출 없음"은 실제 구간 기록이 0개일 때만, 안전 보증이 아니라는 안내와 함께 말한다.
    from core.explanation.hazard_subtitles.chat import ABSENCE_REJECTED, SAFETY_NOTE

    def scripted(answer):
        def handler(request):
            context = json.loads(json.loads(request.content)["contents"][0]["parts"][0]["text"])
            if not context["results"]:
                return response(choice("summarize_video"))
            return response(choice("finish", answer=answer, source_ids=["video-summary"]))
        return GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))

    with_segments = await answer_question(backend(EVENTS, scripted("적색 플래시는 검출되지 않았어요.")), "영상 전체", "job")
    assert with_segments["mode"] == "fallback" and ABSENCE_REJECTED in with_segments["text"]
    assert "검출되지 않았어요" not in with_segments["text"] and "휘도 플래시 · 2구간" in with_segments["text"]
    # 구간이 있으면 안전 보증이 아니라는 단서가 같은 문장에 있어도, 표현을 바꿔도 쓰지 않는다.
    for answer in ("적색 플래시는 검출되지 않았지만 안전이 보장되지는 않아요.", "다른 위험은 탐지된 것이 없어요."):
        hedged = await answer_question(backend(EVENTS, scripted(answer)), "영상 전체", "job")
        assert hedged["mode"] == "fallback" and ABSENCE_REJECTED in hedged["text"] and answer not in hedged["text"]
    empty = await answer_question(backend([], scripted("이 영상에서 위험은 검출되지 않았어요.")), "영상 전체", "job")
    assert empty["mode"] == "generated" and empty["text"].startswith(SAFETY_NOTE)
    assert "검출되지 않았어요" in empty["text"] and "저장된 검출 구간이 없어요" in empty["text"]


@pytest.mark.asyncio
async def test_mcp_tool_answers_current_analysis_for_whole_video_and_multiple_scenes(tmp_path, monkeypatch):
    """옛 PySide6 플레이어 테스트(test_player_sends_current_analysis_for_whole_video_and_multiple_scenes)에서 옮김.

    플레이어 창(삭제됨)이 하던 일은 질문에 현재 분석 작업(job_id)과 고른 장면들(event_ids)을 실어 보내는 것이었다.
    같은 서비스 동작을 지금 인터페이스인 MCP Tool `ask_hazard_question`으로 확인한다: 영상 전체 질문은 그 작업의
    구간 전체를 집계하고, 여러 장면 질문은 고른 장면끼리 측정값을 비교한다. 화면 입력란·기록창 검사는 뺐다.
    """
    from apps.mcp_server.main import create_server
    from core.explanation.hazard_subtitles.service import LocalSubtitleService
    from shared.config import Settings

    asked = []

    def stored(self, job_id, format="json"):
        asked.append(job_id)
        return {"events": EVENTS}

    monkeypatch.setattr(LocalSubtitleService, "result", stored)
    server = create_server(Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,)))
    whole = (await server.call_tool("ask_hazard_question", {
        "question": "이 영상에서 가장 많이 검출된 유형은?", "job_id": "current-job"})).structured_content
    assert asked == ["current-job"]
    assert "영상 전체 집계" in whole["text"] and "휘도 플래시 · 2구간" in whole["text"]
    scenes = (await server.call_tool("ask_hazard_question", {
        "question": "1번 장면과 2번 장면의 차이를 알려줘", "job_id": "current-job",
        "event_ids": ["event-1", "event-2"]})).structured_content
    assert asked == ["current-job", "current-job"]
    assert "장면 1" in scenes["text"] and "장면 2" in scenes["text"] and "16.7609" in scenes["text"]
