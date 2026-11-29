"""Regression checks for evidence retrieval; the model smoke test uses an existing local index."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.hazard_subtitles.chat import answer_question
from server.hazard_subtitles.pdf_rag import retrieve
from shared.config import PROJECT_ROOT


def test_every_output_has_a_verified_pdf_scope():
    spec = json.loads((PROJECT_ROOT / "config/pdf_evidence.json").read_text(encoding="utf8"))
    rules = json.loads((PROJECT_ROOT / "config/hazard_research.json").read_text(encoding="utf8"))["rules"]
    required_doc = next(d for d in spec["documents"] if d["id"] == "ITU")
    ids = {card for p in required_doc["passages"] for card in p[3]}
    assert len(rules) == 7
    assert all(ids.intersection(r["sources"]) and r["id"] in spec["topics"] for r in rules)


@pytest.mark.asyncio
async def test_unavailable_pdf_falls_back_without_inventing_a_page(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    service = SimpleNamespace(data_dir=tmp_path, rag=SimpleNamespace(generator=None))
    reply = await answer_question(service, "적색 플래시의 기준은?")
    assert reply["topic"] == "적색 플래시"
    assert "근거 카드" in reply["text"]
    assert all("PDF 원문 ·" not in s["title"] for s in reply["sources"])
    assert not (tmp_path / "evidence.sqlite3").exists()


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
