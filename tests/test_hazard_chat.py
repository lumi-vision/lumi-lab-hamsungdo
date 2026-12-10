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
from server.hazard_subtitles.chat import answer_scene_question as answer_question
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
        # 모델 입력의 규칙 근거 키는 규칙 ID 대신 유형 이름이다(답에 규칙 ID를 옮겨 쓰지 않게, 2026-12-10)
        assert "W3C-1" in data["sources"] and "적색 플래시 구현 기준" in data["sources"] and "O04" not in data["sources"]
        assert "W3C-1" in data["available_evidence_search"]
        assert "30.5%" in data["event_observations"][0]
        part = {"answer": "포화 적색의 교대 변화가 감지됐어요.", "source_ids": ["적색 플래시 구현 기준", "W3C-1"],
                "search_card_id": ""}
        return httpx2.Response(200, json={"candidates": [{"finishReason": "STOP",
                              "content": {"parts": [{"text": json.dumps(part)}]}}]})
    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    answer = await answer_question(service([EVENT], generator), "", "job", "event-1")
    assert answer["mode"] == "generated"
    assert "30.5%" in answer["text"] and len(answer["sources"]) == 2
    assert answer["agent_steps"] == [{"action": "answer"}]
    # K-1: 구현 규칙(O04)은 원문이 없어 제목만, 근거 카드(W3C-1)는 웹 문서 URL과 조회일. Notion 링크는 없다.
    rule, card = answer["sources"]
    assert rule == {"title": "O04 · 적색 플래시 구현 기준", "url": ""}
    assert card["url"].startswith("https://www.w3.org/") and "조회" in card["title"]


@pytest.mark.asyncio
async def test_general_followup_missing_and_wrong_event():
    backend = service([{**EVENT, "measurements": {}}])
    general = await answer_question(backend, "적색 플래시는 뭔가요?")
    assert general["topic"] == "적색 플래시" and general["sources"]
    followup = await answer_question(backend, "면적 기준은?", previous_topic=general["topic"])
    assert "같은 방향으로 바뀐 면적 25% 초과 (표준 값 그대로)" in followup["text"]
    legacy = await answer_question(backend, "왜?", "job", "event-1")
    assert "실제 측정값은 확인할 수 없어요" in legacy["text"]
    with pytest.raises(ValueError, match="찾지 못"):
        await answer_question(backend, "왜?", "job", "event-999")


@pytest.mark.asyncio
async def test_agent_rejects_unlinked_card_and_uses_existing_evidence():
    calls = []

    def handler(request):
        calls.append(1)
        part = {"answer": "", "source_ids": [], "search_card_id": "JOR-6"}
        return httpx2.Response(200, json={"candidates": [{"finishReason": "STOP",
                              "content": {"parts": [{"text": json.dumps(part)}]}}]})

    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    answer = await answer_question(service([EVENT], generator), "", "job", "event-1")
    assert len(calls) == 1 and answer["mode"] == "fallback"
    assert not answer["agent_steps"]
    assert "30.5%" in answer["text"] and answer["sources"]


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
    chat.receive(sent[-1][0], {"text": "근거를 찾았어요.", "evidence_paths": [{
        "topic": "교집합", "rule_ids": ["O02", "O03"], "card_id": "ITU-7",
        "passage_id": "PDF-ITU-4-1", "page": 5,
    }], "agent_steps": [{"action": "search_evidence", "card_id": "ITU-7", "title": "빠른 컷",
                         "new_source_ids": ["PDF-ITU-4-1"]}, {"action": "answer"}]})
    assert "교집합 → O02 → O03 → ITU-7 → PDF-ITU-4-1" in chat.history.toPlainText()
    assert "추가 조회 · ITU-7 빠른 컷 → PDF-ITU-4-1" in chat.history.toPlainText()
    chat.close()
