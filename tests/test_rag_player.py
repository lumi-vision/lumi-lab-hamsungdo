"""RAG output is distinguishable from reference text and has local inspectable provenance."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from player.mcp_client import MCPClient
from player.ui import PlayerWindow
from shared.config import Settings
from shared.schemas import AnalysisResult


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    return application


@pytest.fixture
def window(app):
    widget = PlayerWindow(Settings(), connect_on_start=False)
    yield widget
    widget.close()
    deadline = time.monotonic() + 4
    while widget.worker.isRunning() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert not widget.worker.isRunning()


def explanation(**changes):
    return {
        "risk_type": "적색 플래시", "type_id": "hazard:red_flash", "found": True,
        "description": "적색 계열의 깜박임이 반복되는 유형입니다.", "scope": "type_meaning",
        "generation_status": "generated", "generation_model": "gemini-3.5-flash-lite",
        "trace_id": "trace-example-1", "cache_hit": False,
        "retrieved_definition": "강한 적색 계열의 변화가 빠르게 반복되는 유형입니다.",
        "knowledge_version": "knowledge-v1",
        "sources": [{"id": "source:temporal", "title": "시간 변화 유형", "url": "https://example.com/source",
                     "revision": "revision-1", "section": "red_flash_state"}],
        **changes,
    }


def result_data(entry):
    return {
        "media_id": "media-a", "feature": "hazard_subtitles", "model_version": "test",
        "metadata": {"duration_ms": 8000, "width": 160, "height": 90, "fps": 30},
        "results": [], "is_mock": False, "hazard_count": 1,
        "hazard_events": [{"start_ms": 4000, "end_ms": 5500, "warning_start_ms": 1000, "risk_types": ["적색 플래시"]}],
        "hazard_explanations": [entry], "hazard_knowledge_version": "knowledge-v1",
    }


def load(window, monkeypatch, entry):
    monkeypatch.setattr(window.media_player, "position", lambda: 1500)
    window.media_id = "media-a"
    window._result_ready(window.generation, AnalysisResult.model_validate(result_data(entry)))


def test_generated_and_cached_explanation_are_labelled(window, monkeypatch):
    load(window, monkeypatch, explanation(cache_hit=True))
    text = window.hazard_knowledge_browser.toPlainText()
    assert "RAG 생성 설명" in text and "저장된 응답" in text
    assert "적색 계열의 깜박임" in text
    assert "검색한 원문" not in text
    assert not window.rag_details_toggle.isChecked()


@pytest.mark.parametrize("status,label", [
    ("retrieved", "RAG 미생성"), ("failed", "RAG 생성 실패"), ("unavailable", "RAG 사용 불가"),
])
def test_reference_and_failed_generation_never_claim_rag_generation(window, monkeypatch, status, label):
    load(window, monkeypatch, explanation(generation_status=status, trace_id=None))
    text = window.hazard_knowledge_browser.toPlainText()
    assert "참고 정의" in text and label in text
    assert "RAG 생성 설명" not in text


def test_details_toggle_shows_retrieved_text_model_version_and_trace_without_requests(window, monkeypatch):
    calls = []
    monkeypatch.setattr(window.worker, "submit", lambda *args: calls.append(args))
    entry = explanation()
    load(window, monkeypatch, entry)
    window.rag_details_toggle.setChecked(True)
    text = window.hazard_knowledge_browser.toPlainText()
    for expected in ("검색한 원문", entry["retrieved_definition"], "knowledge-v1", "source:temporal",
                     "gemini-3.5-flash-lite", "trace-example-1"):
        assert expected in text
    window._refresh_hazard_knowledge(5500)
    assert "trace-example-1" not in window.hazard_knowledge_browser.toPlainText()
    window._refresh_hazard_knowledge(1500)
    assert "trace-example-1" in window.hazard_knowledge_browser.toPlainText()
    assert calls == []


def test_rag_details_are_escaped_and_old_payloads_remain_reference_only(window, monkeypatch):
    entry = explanation(retrieved_definition='<img src="file:///secret">원문', trace_id='<script>bad()</script>')
    load(window, monkeypatch, entry)
    window.rag_details_toggle.setChecked(True)
    html = window.hazard_knowledge_browser.toHtml()
    assert '<img src="file:///secret">' not in html and "&lt;img" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    old_entry = {key: value for key, value in explanation().items() if key not in {
        "generation_status", "generation_model", "trace_id", "cache_hit", "retrieved_definition", "knowledge_version",
    }}
    load(window, monkeypatch, old_entry)
    assert "RAG 미생성" in window.hazard_knowledge_browser.toPlainText()


@pytest.mark.asyncio
async def test_client_preserves_rag_fields_in_the_existing_result_request(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    data = result_data(explanation(cache_hit=True))
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        return {
            "media_id": "media-a", "model": "test", "time_unit": "ms", "lead_ms": 3000,
            "duration_ms": 8000, "metadata": data["metadata"], "events": data["hazard_events"],
            "subtitles": [], "hazard_explanations": data["hazard_explanations"],
            "hazard_knowledge_version": "knowledge-v1",
        }

    monkeypatch.setattr(client, "_call", call)
    result = await client.get_hazard_subtitle_result("job")
    saved = result.hazard_explanations[0]
    assert saved.generation_status == "generated" and saved.cache_hit
    assert saved.trace_id == "trace-example-1" and saved.retrieved_definition == explanation()["retrieved_definition"]
    assert calls == [("get_hazard_subtitle_result", {"job_id": "job"})]
