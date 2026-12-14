"""Regression checks for evidence retrieval; the model smoke test uses an existing local index."""

import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import httpx2

from knowledge.rag import pdf_rag
from core.explanation.hazard_subtitles.chat import answer_scene_question as answer_question
from knowledge.rag.pdf_rag import retrieve
from core.explanation.hazard_subtitles.rag_generator import GeminiRagGenerator
from knowledge.graph.research_graph import load_research_graph
from shared.config import PROJECT_ROOT


def test_every_output_has_a_verified_pdf_scope():
    spec = json.loads((PROJECT_ROOT / "knowledge/sources/pdf_evidence.json").read_text(encoding="utf8"))
    rules = json.loads((PROJECT_ROOT / "knowledge/sources/hazard_research.json").read_text(encoding="utf8"))["rules"]
    required_doc = next(d for d in spec["documents"] if d["id"] == "ITU")
    graph = load_research_graph()
    passages = [{"id": f"PDF-ITU-{i}-1", "cards": p[3]}
                for i, p in enumerate(required_doc["passages"], 1)]
    paths = graph.passage_paths(graph.walk_rules(graph.rules), passages)
    assert len(rules) == 8  # K-1에서 동적 공간 패턴(O08)을 넣었다.
    assert {link["topic"] for links in paths.values() for link in links} == set(graph.rules)
    assert {r["id"] for r in rules} == set(spec["topics"])


@pytest.mark.asyncio
async def test_scene_chat_changes_retrieved_pdf_when_component_edge_is_removed(tmp_path, monkeypatch):
    # A legacy index keeps the original tags and vectors in both runs.
    with sqlite3.connect(tmp_path / "evidence.sqlite3") as db:
        db.execute("CREATE TABLE metadata(version TEXT)")
        db.execute("INSERT INTO metadata VALUES (?)", (pdf_rag.INDEX_VERSION,))
        db.execute("CREATE TABLE topics(label TEXT, vector BLOB)")
        db.execute("""CREATE TABLE passages(id TEXT, title TEXT, page INT, printed TEXT, section TEXT,
                    url TEXT, body TEXT, cards TEXT, labels TEXT, vector BLOB)""")
        for passage_id, card_id, vector in (("PDF-ITU-3-1", "ITU-2", [0, 1]),
                                            ("PDF-ITU-4-1", "ITU-7", [1, 0])):
            db.execute("INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (passage_id, "ITU", 5, "3", "Guideline 1", "https://example.org/manual.pdf",
                        "Test passage", json.dumps([card_id]), '["교집합"]',
                        np.array(vector, dtype="<f4").tobytes()))

    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    monkeypatch.setattr(pdf_rag, "cached_encoder", lambda _: SimpleNamespace(
        encode=lambda *_: np.array([[1, 0]], dtype="<f4")))
    graph = load_research_graph()
    monkeypatch.setattr("core.explanation.hazard_subtitles.chat.load_research_graph", lambda: graph)
    event = {"event_id": "event-1", "risk_types": ["교집합"], "start_ms": 20, "end_ms": 80}
    contexts = []

    async def generate_chat(context):
        contexts.append(context)
        return "답변", [next(iter(context["sources"]))]

    backend = SimpleNamespace(data_dir=tmp_path, rag=SimpleNamespace(
        generator=SimpleNamespace(generate_chat=generate_chat)),
        configuration_message=None, _consume_request=lambda: None,
        result=lambda _: {"events": [event]})
    question = "이 장면은 왜 잡혔어?"

    reply = await answer_question(backend, question, "job", "event-1")
    assert [(p["rule_ids"], p["passage_id"]) for p in reply["evidence_paths"]] == [
        (["O02", "O03"], "PDF-ITU-4-1"), (["O02", "O01"], "PDF-ITU-3-1")]
    assert "PDF-ITU-4-1" in contexts[-1]["sources"]

    graph.rules_by_id["O02"]["components"] = ["O01"]
    reply = await answer_question(backend, question, "job", "event-1")
    assert [(p["rule_ids"], p["passage_id"]) for p in reply["evidence_paths"]] == [
        (["O02", "O01"], "PDF-ITU-3-1")]
    assert "PDF-ITU-4-1" not in contexts[-1]["sources"]


@pytest.mark.asyncio
async def test_unavailable_pdf_falls_back_without_inventing_a_page(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    service = SimpleNamespace(data_dir=tmp_path, rag=SimpleNamespace(generator=None))
    reply = await answer_question(service, "적색 플래시의 기준은?")
    assert reply["topic"] == "적색 플래시"
    assert "근거 카드" in reply["text"]
    assert all("PDF 원문 ·" not in s["title"] for s in reply["sources"])
    assert not (tmp_path / "evidence.sqlite3").exists()


@pytest.mark.pdf
@pytest.mark.asyncio
async def test_local_model_all_topics_and_scene_evidence(monkeypatch):
    directory = os.getenv("LUMI_TEST_PDF_RAG_DIR")
    if not directory:
        pytest.skip("Set LUMI_TEST_PDF_RAG_DIR to exercise an installed PDF index")
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", directory)
    root = Path(directory)
    cases = {
        "빛이 밝아졌다 어두워졌다 번쩍여요": "휘도 플래시",
        "밝기가 번쩍일 때 화면까지 동시에 바뀌면 어떻게 분류해?": "교집합",
        "컷이 휙휙 바뀌는 장면은 왜 잡혀?": "빠른 장면 전환",
        "빨간빛이 화면 한구석에서 잠깐 번쩍여도 걸려?": "적색 플래시",
        "밝은 빛이 몇 초 동안 계속 깜빡이면?": "휘도 연장",
        "붉은 불빛이 한참 동안 계속 깜박거려": "적색 연장",
        "가만히 있는 검은색 흰색 줄이 촘촘한 것도 잡아?": "정적 공간 패턴",
    }
    service = SimpleNamespace(data_dir=root.parent, rag=SimpleNamespace(generator=None))
    for question, label in cases.items():
        reply = await answer_question(service, question)
        assert reply["topic"] == label
        assert any("PDF " in s["title"] for s in reply["sources"])
    hits = retrieve(root, "빨간빛이 화면 한구석에서 잠깐 번쩍여도 걸려?", [])["hits"]
    assert "combined area" in hits[0]["body"] and hits[0]["page"] == 5
    assert not retrieve(root, "오늘 점심 메뉴 추천해줘", [])["hits"]
    event = {"event_id": "event-1", "start_ms": 2000, "end_ms": 2600, "risk_types": ["적색 플래시"],
             "measurements": {"적색 플래시": [{"channel": "red", "relation": "overlap",
                 "start_ms": 2000, "end_ms": 2570, "transitions": 7, "min_area_pct": 30.5,
                 "spacing_stride": 2, "max_spacing_ms": 160, "spacing_limit_ms": 333.3}]}}
    service.result = lambda job: {"events": [event]}
    reply = await answer_question(service, "면적 기준은?", "job", "event-1")
    assert "30.5%" in reply["text"] and "교대 전이 7회" in reply["text"]
    assert any("PDF " in s["title"] for s in reply["sources"])


@pytest.mark.pdf
@pytest.mark.asyncio
async def test_agent_adds_missing_definition_from_the_real_pdf_index(monkeypatch):
    directory = os.getenv("LUMI_TEST_PDF_RAG_DIR")
    if not directory:
        pytest.skip("Set LUMI_TEST_PDF_RAG_DIR to exercise an installed PDF index")
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", directory)
    event = {"event_id": "event-1", "start_ms": 2000, "end_ms": 2600, "risk_types": ["휘도 플래시"],
             "measurements": {"휘도 플래시": [{"channel": "lum", "relation": "overlap",
                 "start_ms": 2000, "end_ms": 2570, "transitions": 7, "min_area_pct": 30.5,
                 "spacing_stride": 2, "max_spacing_ms": 160, "spacing_limit_ms": 333.3}]}}
    used = []
    required = "PDF-ITU-1-1"
    question = "문헌의 플래시 횟수랑 이 장면의 교대 전이 횟수가 같은 뜻이야?"

    def handler(request):
        payload = json.loads(request.content)
        context = json.loads(payload["contents"][0]["parts"][0]["text"])
        assert "30.5%" in context["event_observations"][0]
        if "available_evidence_search" in context:
            assert required not in context["sources"]
            assert "ITU-1" in context["available_evidence_search"]
            part = {"answer": "", "source_ids": [], "search_card_id": "ITU-1"}
        else:
            assert "opposing changes in luminance" in context["sources"][required]["원문"]
            assert context["additional_evidence"]["card_id"] == "ITU-1"
            # V2.5 model_context exposes a display name. A generator cannot cite the hidden O01 key.
            assert "O01" not in context["sources"] and "휘도 플래시 구현 기준" in context["sources"]
            part = {"answer": "장면 기록은 교대 전이 7회예요. 문헌에서는 서로 반대인 휘도 변화 쌍을 설명해요.",
                    "source_ids": ["휘도 플래시 구현 기준", required]}
        return httpx2.Response(200, json={"candidates": [{"finishReason": "STOP",
                               "content": {"parts": [{"text": json.dumps(part)}]}}]})

    generator = GeminiRagGenerator("fake", "gemini-3.5-flash-lite", httpx2.MockTransport(handler))
    service = SimpleNamespace(data_dir=Path(directory), rag=SimpleNamespace(generator=generator),
                              configuration_message=None, _consume_request=lambda: used.append(1),
                              result=lambda _: {"events": [event]})
    reply = await answer_question(service, question, "job", "event-1")
    assert len(used) == 2 and reply["mode"] == "generated"
    assert any(s["title"].startswith("O01") for s in reply["sources"])
    assert [step["action"] for step in reply["agent_steps"]] == ["search_evidence", "answer"]
    assert required in reply["agent_steps"][0]["new_source_ids"]
    assert any(path["passage_id"] == required and path["card_id"] == "ITU-1"
               for path in reply["evidence_paths"])
