"""Regression checks for binding event questions, safe fallbacks and Qt tag editing."""
import json
import os
from types import SimpleNamespace

import httpx2
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from player.hazard_chat import HazardChat
from server.hazard_subtitles.chat import answer_question
from server.hazard_subtitles.rag_generator import GeminiRagGenerator


EVENT = {"event_id": "event-1", "start_ms": 2000, "end_ms": 2600,
         "risk_types": ["적색 플래시"], "measurements": {"적색 플래시": [
             {"channel": "red", "relation": "overlap", "start_ms": 2000, "end_ms": 2570,
              "transitions": 7, "min_area_pct": 30.5, "max_spacing_ms": 160,
              "spacing_stride": 2, "spacing_limit_ms": 333.3}]}}


def service(events, generator=None):
    return SimpleNamespace(rag=SimpleNamespace(generator=generator), configuration_message=None,
                           _consume_request=lambda: None, result=lambda job: {"events": events})


@pytest.mark.asyncio
async def test_real_retrieval_and_generated_answer_have_linked_evidence():
    def handler(request):
        payload = json.loads(request.content)
        data = json.loads(payload["contents"][0]["parts"][0]["text"])
        assert "W3C-1" in data["sources"] and "O04" in data["sources"]
        assert "30.5%" in data["event_observations"][0]
        part = {"answer": "포화 적색의 교대 변화가 감지됐어요.", "source_ids": ["O04", "W3C-1"]}
        return httpx2.Response(200, json={"candidates": [{"finishReason": "STOP",
                              "content": {"parts": [{"text": json.dumps(part)}]}}]})
    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    answer = await answer_question(service([EVENT], generator), "", "job", "event-1")
    assert answer["mode"] == "generated"
    assert "30.5%" in answer["text"] and len(answer["sources"]) == 2
    assert all(s["url"].startswith("https://") for s in answer["sources"])


@pytest.mark.asyncio
async def test_general_followup_missing_and_wrong_event():
    backend = service([{**EVENT, "measurements": {}}])
    general = await answer_question(backend, "적색 플래시는 뭔가요?")
    assert general["topic"] == "적색 플래시" and general["sources"]
    followup = await answer_question(backend, "면적 기준은?", previous_topic=general["topic"])
    assert ">25%" in followup["text"]
    legacy = await answer_question(backend, "왜?", "job", "event-1")
    assert "실제 측정값은 확인할 수 없어요" in legacy["text"]
    with pytest.raises(ValueError, match="찾지 못"):
        await answer_question(backend, "왜?", "job", "event-999")


def test_draft_tag_completion_free_text_and_stale_response():
    app = QApplication.instance() or QApplication([])
    chat = HazardChat(None)
    chat.show()
    event = SimpleNamespace(start_ms=2000, end_ms=2600, risk_types=["적색 플래시"], event_id="event-1")
    chat.reset(SimpleNamespace(hazard_job_id="abc", hazard_events=[event]))
    sent = []
    chat.submitted.connect(lambda serial, args: sent.append((serial, args)))
    chat.input.setText("왜인가요? ")
    chat.select(1)
    assert not sent and chat.input.text() == "왜인가요? "
    chat.tag.click()
    assert chat.selected is None and chat.input.text() == "왜인가요? "
    chat.input.setText("@장면")
    chat.complete("@장면")
    popup = chat.completer.popup()
    popup.setCurrentIndex(chat.completer.completionModel().index(0, 0))
    QTest.keyClick(popup, Qt.Key.Key_Return)
    app.processEvents()
    assert chat.selected == 1 and not sent and not chat.input.text()
    chat.send.click()
    assert sent[-1][1]["event_id"] == "event-1" and sent[-1][1]["question"]
    chat.reset(SimpleNamespace(hazard_job_id="xyz", hazard_events=[event]))
    chat.receive(sent[-1][0], {"text": "stale"})
    assert not chat.history.toPlainText()
    chat.input.setText("1번 장면은 왜 잡혔어?")
    chat.submit()
    assert len(sent) == 2 and sent[-1][1]["job_id"] == "xyz"
    chat.close()
