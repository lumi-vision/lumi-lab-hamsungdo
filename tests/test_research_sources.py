"""K-1(명세 13 §4, 완료 조건 K03·K04): 근거 카드의 출처 유형과 원문 링크.

K03: 근거 카드는 §4.2 출처 유형(pdf·web_snapshot·code)을 갖고 Notion 링크가 없다.
     예외: W79-1·W79-2는 사용자 지시로 손대지 않는다. 출처 유형이 없고 옛 `card` 필드가 남아 있지만,
     링크 함수는 이 두 카드에도 Notion이 아니라 DOI를 건다.
K04: 로컬에 있는 PDF는 sha256이 등록값과 같고, 구절 시작·끝 문구가 그 쪽에 있다(색인 코드와 같은 방식).
"""

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.hazard_subtitles.chat import answer_question
from server.hazard_subtitles.index_pdfs import digest, read_passages
from server.hazard_subtitles.research_graph import load_research_graph
from shared.config import PROJECT_ROOT

UNTOUCHED = {"W79-1", "W79-2"}
REQUIRED = {"pdf": {"document_id", "passage_index"},
            "web_snapshot": {"url", "retrieved", "section", "snapshot", "sha256"},
            "code": {"repository", "path", "commit", "lines"}}
JOR_DOI = "https://doi.org/10.1145/3694790"


def load(name):
    return json.loads((PROJECT_ROOT / "config" / name).read_text(encoding="utf8"))


def test_every_card_has_a_source_type_and_no_notion_link():
    research, manifest = load("hazard_research.json"), load("pdf_evidence.json")
    docs = {d["id"]: d for d in manifest["documents"]}
    cards = {c["id"]: c for c in research["sources"]}
    assert "notion" not in json.dumps(research["rules"])
    for cid, card in cards.items():
        if cid in UNTOUCHED:
            assert "evidence" not in card
            continue
        assert "card" not in card and "notion" not in json.dumps(card), cid
        evidence = card["evidence"]
        assert REQUIRED[evidence["source_type"]] <= evidence.keys(), cid
        if evidence["source_type"] == "pdf":
            doc = docs[evidence["document_id"]]
            listed = [i for i, p in enumerate(doc["passages"], 1) if cid in p[3]]
            assert listed and evidence["passage_index"] == listed, cid
            assert re.fullmatch(r"[0-9a-f]{64}", doc["sha256"]) and doc["url"].startswith("https://")
        elif evidence["source_type"] == "code":
            first, last = evidence["lines"]
            assert re.fullmatch(r"[0-9a-f]{40}", evidence["commit"]) and 0 < first <= last
        else:
            assert evidence["url"].startswith("https://")
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", evidence["retrieved"])
    # 원문 구절이 가리키는 카드는 모두 pdf 출처이고, 반대 방향 연결도 같다.
    for doc in manifest["documents"]:
        for i, passage in enumerate(doc["passages"], 1):
            for cid in passage[3]:
                evidence = cards[cid]["evidence"]
                assert evidence["document_id"] == doc["id"] and i in evidence["passage_index"]
    # 모든 카드가 어떤 규칙의 출처로 쓰이고, 규칙의 출처는 모두 등록된 카드다.
    assert {s for rule in research["rules"] for s in rule["sources"]} == set(cards)


def test_jor4_passage_is_registered_on_the_table_page():
    jor = next(d for d in load("pdf_evidence.json")["documents"] if d["id"] == "JOR")
    page, printed, section, card_ids, start, end = jor["passages"][-1]
    assert (page, printed, section, card_ids) == (7, "17:7", "Table 1", ["JOR-4"])
    # 시작·끝 문구는 위치를 찾는 짧은 문구만 저장한다(원문을 길게 저장하지 않음).
    assert len(start) <= 60 and len(end) <= 60


def test_links_follow_the_source_type():
    graph = load_research_graph()
    links = {cid: graph.source_link(cid) for cid in graph.cards}
    assert all("notion" not in link["url"] for link in links.values())
    # pdf: 문서 제목 + 쪽 + DOI(DOI가 없는 표준 문서는 공식 PDF의 해당 쪽)
    assert links["JOR-4"]["url"] == JOR_DOI
    assert links["JOR-4"]["title"].endswith("Jordan & Vanderheiden (2024) · PDF 7쪽 (인쇄 17:7)")
    assert links["ITU-4"]["url"].endswith("PDF-E.pdf#page=8") and "PDF 8쪽 (인쇄 6)" in links["ITU-4"]["title"]
    assert "PDF 6·7쪽" in links["FLA-2"]["title"] and "인쇄" not in links["FLA-2"]["title"]
    # web_snapshot: URL + 조회일
    assert links["W3C-1"]["url"].startswith("https://www.w3.org/WAI/WCAG22/Understanding/")
    assert "2026-12-08 조회" in links["W3C-1"]["title"]
    # code: 커밋 고정 링크와 줄 범위
    assert links["IRIS-1"]["url"] == ("https://github.com/electronicarts/IRIS/blob/"
                                      "6b901dee2a3c9f1f22f2ac3848154e9dc8853f48/config/appsettings.json#L28-L34")
    assert links["LUMI11-1"]["url"] == (
        "https://github.com/lumi-vision/lumi-lab-kim-gwanuk/blob/d7b1e8783e96f77acc97c384ec9035110a48a298/"
        "%EC%9B%B9%ED%94%8C%EB%A0%88%EC%9D%B4%EC%96%B4/colab/lumi11/vdcoreps/spatial_stft.py#L890-L968")
    # 출처 유형이 없는 카드는 DOI만(옛 Notion 카드 링크를 쓰지 않는다).
    assert links["W79-1"]["url"] == "https://doi.org/10.1093/brain/102.1.1"


def test_dynamic_pattern_code_source_points_at_the_motion_rule():
    # LUMI11-1은 d7b1e87의 루미 1.1 코드다. web_player/는 지금 lumi 260f170 사본이지만 spatial_stft.py와
    # config.py는 d7b1e87과 같아서(web_player/SOURCE.md) 같은 줄 번호로 확인한다.
    folder = PROJECT_ROOT / "web_player/colab/lumi11/vdcoreps"
    stft = (folder / "spatial_stft.py").read_text(encoding="utf8").splitlines()
    config = (folder / "config.py").read_text(encoding="utf8").splitlines()
    assert "Motion Discrimination" in stft[890] and stft[967].strip() == "is_dynamic = bool(has_dyn_area and is_moving)"
    assert [line.split("=")[1].split("#")[0].strip() for line in config[175:180]] == [
        "0.25", "0.50", "15.0", "8.0", "0.90"]
    rule = load_research_graph().rules["동적 공간 패턴"]
    assert rule["id"] == "O08" and rule["sources"] == ["ITU-4", "LUMI11-1"]
    for value in ("0.5 Hz", "15°/s", "8 cd/m²", "IoU <0.90", ">25%"):
        assert value in rule["bounds"]


@pytest.mark.asyncio
async def test_chat_sources_have_no_notion_links():
    service = SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=None))
    for label in load_research_graph().rules:
        reply = await answer_question(service, "기준이 뭐야?", hazard_types=[label])
        assert reply["sources"] and reply["unavailable"] == [], label
        assert all("notion" not in source["url"] for source in reply["sources"]), label


def test_local_pdfs_match_registered_versions_and_passage_bounds():
    pytest.importorskip("pymupdf")
    folder = Path(os.getenv("LUMI_TEST_PDF_DIR") or PROJECT_ROOT / "data/hazard_subtitles/pdf_rag/papers")
    checked = []
    for doc in load("pdf_evidence.json")["documents"]:
        path = folder / doc["filename"]
        if not path.is_file():
            continue
        assert digest(path) == doc["sha256"], doc["id"]
        assert len(list(read_passages(path, doc))) >= len(doc["passages"]), doc["id"]
        checked.append(doc["id"])
    if not checked:
        pytest.skip("로컬 PDF가 없습니다(LUMI_TEST_PDF_DIR 또는 PDF 색인 폴더의 papers).")
