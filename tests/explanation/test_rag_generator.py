"""The generation request really contains retrieval evidence and bounded citations."""

import json
from pathlib import Path

import httpx2 as httpx
import pytest

from core.explanation.hazard_subtitles.rag_generator import (
    GeminiRagGenerator, RagGenerationError, build_request, validate_generation,
)


@pytest.fixture
def context():
    return {
        "knowledge_version": "types-v1", "scope": "type_meaning", "risk_type": "적색 플래시",
        "type_id": "hazard:red_flash", "definition_id": "definition:red_flash",
        "definition_text": "강한 적색 계열의 변화가 빠르게 반복되는 유형입니다.",
        "sources": [{"id": "source:red", "title": "루미 적색 유형", "url": "https://example.com/pinned",
                     "revision": "revision1", "section": "red_flash_state"}],
        "video_path": "private-video.mp4", "start_ms": 20000, "api_key": "must-not-be-forwarded",
    }


def output():
    return {"risk_type": "적색 플래시", "explanation": "강한 붉은색의 변화가 빠르게 반복되는 유형입니다.",
            "source_ids": ["source:red"]}


def response(payload=None, finish="STOP", extra_parts=None):
    return {"candidates": [{"finishReason": finish, "content": {
        "parts": (extra_parts or []) + [{"text": json.dumps(output() if payload is None else payload, ensure_ascii=False)}],
    }}]}


def test_template_preserves_pre_migration_request_and_prompt_version():
    sample_path = Path(__file__).resolve().parents[1] / "fixtures" / "rag_trace_example.json"
    trace = json.loads(sample_path.read_text(encoding="utf-8"))["trace"]
    # A template-only change must not alter model input or invalidate paid/cached output.
    from core.explanation.hazard_subtitles.rag_generator import RAG_PROMPT_VERSION
    assert RAG_PROMPT_VERSION == trace["prompt_version"]
    assert build_request(trace["retrieval"], trace["model"]) == trace["request"]


def test_retrieved_braces_and_template_syntax_remain_literal_user_data(context):
    definition = '적색 변화 유형입니다. {api_key} {{system}} {"risk_type": "다른 유형"}'
    body = build_request({**context, "definition_text": definition})
    retrieved = json.loads(body["contents"][0]["parts"][0]["text"])["retrieved_context"]
    assert retrieved["definition_text"] == definition
    assert definition not in body["systemInstruction"]["parts"][0]["text"]
    assert "must-not-be-forwarded" not in json.dumps(body)


@pytest.mark.asyncio
@pytest.mark.parametrize("model,thinking", [
    ("gemini-2.5-flash-lite", {"thinkingBudget": 0}),
    ("gemini-3.5-flash-lite", {"thinkingLevel": "minimal"}),
])
async def test_retrieved_text_and_source_ids_reach_model_without_private_inputs(context, model, thinking):
    calls = []

    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        assert body == build_request(context, model)
        text = body["contents"][0]["parts"][0]["text"]
        retrieved = json.loads(text)["retrieved_context"]
        assert retrieved["definition_text"] == context["definition_text"]
        assert retrieved["sources"][0]["id"] == "source:red"
        assert "private-video" not in text and "20000" not in text and "must-not-be-forwarded" not in text
        assert body["generationConfig"]["thinkingConfig"] == thinking
        assert body["generationConfig"]["maxOutputTokens"] == 256
        assert request.headers["x-goog-api-key"] == "fake-key"
        assert "key=" not in str(request.url)
        return httpx.Response(200, json=response(extra_parts=[{"text": "hidden thought", "thought": True}]))

    generator = GeminiRagGenerator("fake-key", model, httpx.MockTransport(handler))
    assert await generator.generate(context) == output()
    assert len(calls) == 1


@pytest.mark.parametrize("changed", [
    {"risk_type": "휘도 플래시"}, {"source_ids": []}, {"source_ids": ["invented"]},
    {"source_ids": ["source:red", "source:red"]}, {"source_ids": "source:red"},
    {"explanation": "a" * 10}, {"explanation": "가" * 181},
    {"explanation": "이 장면은 적색 변화 때문에 검출되었습니다."},
    {"explanation": "안전합니다."}, {"start_ms": 20000},
])
def test_output_cannot_change_type_invent_citations_or_explain_interval(context, changed):
    with pytest.raises(RagGenerationError):
        validate_generation({**output(), **changed}, context)


@pytest.mark.parametrize("changed", [{"scope": "interval_reason"}, {"sources": []}, {"definition_text": ""}])
def test_no_valid_retrieval_means_no_generation(context, changed):
    with pytest.raises(RagGenerationError):
        build_request({**context, **changed})


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 404, 429, 500])
async def test_http_errors_are_redacted_and_never_retried(context, status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text="fake-key secret raw provider details")

    with pytest.raises(RagGenerationError) as error:
        await GeminiRagGenerator("fake-key", "gemini-3.5-flash-lite", httpx.MockTransport(handler)).generate(context)
    assert len(calls) == 1
    assert "fake-key" not in str(error.value) and "raw provider" not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {}, {"candidates": []}, {"candidates": [None]},
    response(finish="MAX_TOKENS"), response(finish="SAFETY"),
    {"candidates": [{"finishReason": "STOP", "content": {"parts": [None]}}]},
    {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "not-json"}]}}]},
])
async def test_malformed_blocked_and_incomplete_response_rejected(context, payload):
    generator = GeminiRagGenerator("fake-key", "gemini-3.5-flash-lite",
                                   httpx.MockTransport(lambda request: httpx.Response(200, json=payload)))
    with pytest.raises(RagGenerationError):
        await generator.generate(context)


@pytest.mark.asyncio
async def test_network_error_does_not_expose_provider_details(context):
    def handler(request):
        raise httpx.ConnectError("fake-key raw details", request=request)

    with pytest.raises(RagGenerationError) as error:
        await GeminiRagGenerator("fake-key", "gemini-3.5-flash-lite", httpx.MockTransport(handler)).generate(context)
    assert "fake-key" not in str(error.value)
