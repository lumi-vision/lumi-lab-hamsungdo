"""Type definitions follow structured hazard intervals without additional requests."""

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from player.mcp_client import MCPClient, MCPToolError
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


def test_scene_button_adds_tag_without_sending(window, app):
    data = result_data()
    data["hazard_job_id"] = "verified-job"
    data["hazard_events"][0].update(event_id="event-1", start_ms=500, warning_start_ms=0)
    window.media_id = data["media_id"]
    window._result_ready(window.generation, AnalysisResult.model_validate(data))
    window.chat.input.setText("왜 감지됐나요?")
    window.scene_question.click()
    app.processEvents()
    assert window.chat.selected == 1 and not window.chat.pending
    assert window.chat.input.text() == "왜 감지됐나요?"
    window.chat.tag.click()
    assert window.chat.selected is None
    window.chat.close()


def explanation(risk_type="적색 플래시", description="강한 적색 계열의 변화가 빠르게 반복되는 유형입니다."):
    return {
        "risk_type": risk_type, "type_id": "hazard:red_flash", "description": description,
        "found": True, "scope": "type_meaning", "sources": [{
            "id": "source:temporal", "title": "루미 유형 정의 참고", "revision": "8f70d413b7cece00bf310158c836dff6dc46359f",
            "url": "https://github.com/lumi-vision/lumi-lab-rockrovks/blob/8f70d413b7cece00bf310158c836dff6dc46359f/Fullscreen/A1/vdcorefs/temporal.py",
            "section": "TemporalTransitionEngine.red_flash_state",
        }],
    }


def result_data(media_id="media-a", *, events=None, explanations=None):
    if events is None:
        events = [{"start_ms": 4050, "end_ms": 5500, "warning_start_ms": 1050, "risk_types": ["적색 플래시"]}]
    return {
        "media_id": media_id, "feature": "hazard_subtitles", "model_version": "test",
        "metadata": {"duration_ms": 8000, "width": 160, "height": 90, "fps": 30},
        "results": [], "is_mock": False, "hazard_count": len(events), "hazard_events": events,
        "hazard_explanations": [explanation()] if explanations is None else explanations,
        "hazard_knowledge_version": "hazard-types-v1",
    }


def load(window, **kwargs):
    window.media_id = "media-a"
    window._result_ready(window.generation, AnalysisResult.model_validate(result_data(**kwargs)))


@pytest.mark.asyncio
async def test_client_preserves_event_intervals_definitions_and_version_without_extra_calls(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    calls = []
    data = result_data()
    raw_event = {**data["hazard_events"][0], "description": "警車", "representative_ms": 4500, "event_id": "event-1"}
    raw_event.pop("warning_start_ms")  # Older cached events receive the original 3s warning bound.
    payload = {
        "media_id": "media-a", "model": "test", "time_unit": "ms", "lead_ms": 3000,
        "duration_ms": 8000, "metadata": data["metadata"], "events": [raw_event],
        "subtitles": [], "hazard_explanations": data["hazard_explanations"],
        "hazard_knowledge_version": data["hazard_knowledge_version"],
    }

    async def call(name, arguments):
        calls.append((name, arguments))
        return payload

    monkeypatch.setattr(client, "_call", call)
    result = await client.get_hazard_subtitle_result("job")
    assert calls == [("get_hazard_subtitle_result", {"job_id": "job"})]
    assert result.hazard_events[0].warning_start_ms == 1050
    assert result.hazard_events[0].risk_types == ["적색 플래시"]
    assert result.hazard_explanations[0].description == explanation()["description"]
    assert result.hazard_knowledge_version == "hazard-types-v1"


@pytest.mark.asyncio
async def test_client_rejects_invalid_event_bounds_and_causal_scope(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    payload = {
        "media_id": "media-a", "model": "test", "time_unit": "ms", "lead_ms": 3000,
        "duration_ms": 8000, "metadata": result_data()["metadata"], "subtitles": [],
        "events": [{"start_ms": 4050, "end_ms": 5500, "warning_start_ms": 4000, "risk_types": ["적색 플래시"]}],
    }

    async def call(*args):
        return payload

    monkeypatch.setattr(client, "_call", call)
    with pytest.raises(MCPToolError):
        await client.get_hazard_subtitle_result("job")
    payload["events"] = []
    payload["hazard_explanations"] = [{**explanation(), "scope": "interval_decision_reason"}]
    with pytest.raises(MCPToolError):
        await client.get_hazard_subtitle_result("job")


def test_explanation_is_visible_and_follows_warning_seek_and_half_open_end(window, monkeypatch):
    load(window)
    assert window.knowledge_toggle.isChecked()
    assert not window.hazard_knowledge_browser.isHidden()
    for position, present in ((1049, False), (1050, True), (4050, True), (5499, True), (5500, False), (2000, True)):
        monkeypatch.setattr(window.media_player, "position", lambda p=position: p)
        window._position_changed(position)
        text = window.hazard_knowledge_browser.toPlainText()
        assert ("강한 적색" in text) is present
        if present:
            assert "유형 설명 출처" in text and "위험 유형의 일반 설명입니다." in text
    window.knowledge_toggle.setChecked(False)
    assert window.hazard_knowledge_browser.isHidden()
    window.knowledge_toggle.setChecked(True)
    assert not window.hazard_knowledge_browser.isHidden()


def test_overlaps_deduplicate_types_and_show_each_definition(window):
    events = [
        {"start_ms": 4000, "end_ms": 5000, "warning_start_ms": 1000, "risk_types": ["적색 플래시"]},
        {"start_ms": 4500, "end_ms": 6000, "warning_start_ms": 1500, "risk_types": ["적색 플래시", "휘도 플래시"]},
    ]
    load(window, events=events, explanations=[explanation(), explanation("휘도 플래시", "밝기가 빠르게 반복 변화하는 유형입니다.")])
    window._refresh_hazard_knowledge(2000)
    text = window.hazard_knowledge_browser.toPlainText()
    assert text.count("강한 적색") == 1 and "밝기가 빠르게" in text
    window._refresh_hazard_knowledge(5500)
    assert "강한 적색" in window.hazard_knowledge_browser.toPlainText()
    window._refresh_hazard_knowledge(6000)
    assert "강한 적색" not in window.hazard_knowledge_browser.toPlainText()


def test_unknown_empty_and_legacy_results_do_not_invent_explanations(window):
    load(window, events=[{"start_ms": 3000, "end_ms": 4000, "warning_start_ms": 0, "risk_types": ["미등록 유형"]}], explanations=[])
    window._refresh_hazard_knowledge(1000)
    assert "미등록 유형" in window.hazard_knowledge_browser.toPlainText()
    assert "등록된 설명이 없습니다." in window.hazard_knowledge_browser.toPlainText()
    load(window, events=[], explanations=[])
    assert "검출된 위험 유형이 없습니다." in window.hazard_knowledge_browser.toPlainText()
    legacy = result_data(events=[], explanations=[])
    legacy.pop("hazard_events")
    legacy.pop("hazard_explanations")
    legacy["hazard_count"] = 2
    window._result_ready(window.generation, AnalysisResult.model_validate(legacy))
    assert "구간 정보가 없습니다" in window.hazard_knowledge_browser.toPlainText()


def test_stale_results_and_new_video_clear_type_explanations(window, monkeypatch, tmp_path):
    load(window)
    window._refresh_hazard_knowledge(2000)
    before = window.hazard_knowledge_browser.toPlainText()
    window._result_ready(window.generation - 1, AnalysisResult.model_validate(result_data(explanations=[])))
    window._result_ready(window.generation, AnalysisResult.model_validate(result_data("other-video")))
    assert window.hazard_knowledge_browser.toPlainText() == before
    monkeypatch.setattr(window.worker, "submit", lambda *args: None)
    new_video = tmp_path / "new.mp4"
    new_video.write_bytes(b"placeholder")
    window.open_video(new_video)
    assert "강한 적색" not in window.hazard_knowledge_browser.toPlainText()
    assert window._hazard_knowledge_result is None


def test_type_and_description_text_are_escaped_and_unsafe_source_links_not_activated(window):
    risk_type = '<img src="https://untrusted.example/tracker">'
    item = explanation(risk_type, '<script>alert("unsafe")</script>')
    item["sources"][0]["title"] = "<img src=x>"
    item["sources"][0]["url"] = "javascript:alert(1)"
    load(window, events=[{"start_ms": 3000, "end_ms": 4000, "warning_start_ms": 0, "risk_types": [risk_type]}], explanations=[item])
    window._refresh_hazard_knowledge(1000)
    text = window.hazard_knowledge_browser.toPlainText()
    html = window.hazard_knowledge_browser.toHtml()
    assert risk_type in text and '<script>alert("unsafe")</script>' in text
    assert "javascript:" not in html and "<script>" not in html
    assert "<img src=" not in html
