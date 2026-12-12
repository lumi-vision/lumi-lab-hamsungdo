"""K-1(명세 13 §4, 완료 조건 K03·K04): 근거 카드의 출처 유형과 원문 링크.

K03: 근거 카드는 §4.2 출처 유형(pdf·web_snapshot·code)을 갖고 Notion 링크가 없다.
     W79-1·W79-2도 2026-12-10 제외 해제로 W79 PDF 구절을 가리킨다(옛 `card` 필드를 지웠다).
     규칙 출처가 아닌 카드는 해석 주의 카드(F05-1), 위험 이유 카드(12-11 확정, 백로그 18), 매핑에서 규칙 참고로만
     잇는 카드(F25-10)이고, 그 구절은 규칙 근거 검색에 쓰지 않는다(rules: []).
K04: 로컬에 있는 PDF는 sha256이 등록값과 같고, 구절 시작·끝 문구가 그 쪽에 있다(색인 코드와 같은 방식).
     끝 문구가 빈 문자열이면 그 쪽 끝까지다(W79-7의 환자 M.T. 재검사 구절).
"""

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.explanation.hazard_subtitles.chat import answer_question
from knowledge.rag.index_pdfs import digest, read_passages
from knowledge.graph.research_graph import load_research_graph
from shared.config import PROJECT_ROOT

INTERPRETATION = {"F05-1"}   # 어느 기준·규칙에도 잇지 않는 해석 주의 카드(12-10 사용자 결정)
# 위험 이유에만 쓰는 카드(12-11 사용자 검증, knowledge/sources/kg_mapping.yaml의 risk_reasons)와
# 규칙 출처를 고치지 않고 매핑의 added_sources로 정적 공간 패턴 참고에 잇는 카드
RISK_REASON_ONLY = {f"W79-{n}" for n in range(3, 12)} | {"F25-4", "F25-5"}
MAPPING_ONLY = {"F25-10"}
OUTSIDE_RULE_SOURCES = INTERPRETATION | RISK_REASON_ONLY | MAPPING_ONLY
REQUIRED = {"pdf": {"document_id", "passage_index"},
            "web_snapshot": {"url", "retrieved", "section", "snapshot", "sha256"},
            "code": {"repository", "path", "commit", "lines"}}
JOR_DOI = "https://doi.org/10.1145/3694790"


def load(name):
    return json.loads((PROJECT_ROOT / "knowledge" / "sources" / name).read_text(encoding="utf8"))


def test_every_card_has_a_source_type_and_no_notion_link():
    research, manifest = load("hazard_research.json"), load("pdf_evidence.json")
    docs = {d["id"]: d for d in manifest["documents"]}
    cards = {c["id"]: c for c in research["sources"]}
    assert "notion" not in json.dumps(research["rules"])
    for cid, card in cards.items():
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
    # 해석 주의·위험 이유·매핑 참고 카드 말고는 모든 카드가 어떤 규칙의 출처로 쓰이고, 규칙의 출처는 모두 등록된 카드다.
    assert {s for rule in research["rules"] for s in rule["sources"]} == set(cards) - OUTSIDE_RULE_SOURCES
    # 그 카드들의 구절은 모두 규칙 근거 검색에 쓰지 않는다고 표시돼 있다.
    for cid in OUTSIDE_RULE_SOURCES:
        evidence = cards[cid]["evidence"]
        for i in evidence["passage_index"]:
            assert manifest["passage_metadata"][f"PDF-{evidence['document_id']}-{i}"]["rules"] == [], cid


def _fake_index(tmp_path, monkeypatch, manifest=None):
    """모델·PDF 없이 색인 만들기를 돌린다(구절 본문은 가짜, 연결·유형 검사는 실제 코드)."""
    import sqlite3

    import numpy as np

    from knowledge.rag import index_pdfs

    class FakeEncoder:
        def __init__(self, assets):
            pass

        def encode(self, texts, prefix):
            return np.zeros((len(texts), 4), dtype="<f4")

    def fake_passages(path, doc):
        for i, (page, printed, section, cards, _start, _end) in enumerate(doc["passages"], 1):
            yield {"id": f"PDF-{doc['id']}-{i}-1", "title": doc["title"], "page": page, "printed": printed,
                   "section": section, "url": doc["url"], "cards": cards, "body": "가짜 본문"}

    root = tmp_path / "root"
    (root / "knowledge" / "sources").mkdir(parents=True)
    (root / "knowledge/sources/hazard_research.json").write_text(json.dumps(load("hazard_research.json")), encoding="utf8")
    (root / "knowledge/sources/pdf_evidence.json").write_text(json.dumps(manifest or load("pdf_evidence.json")), encoding="utf8")
    papers = tmp_path / "index/papers"
    papers.mkdir(parents=True)
    for doc in load("pdf_evidence.json")["documents"]:
        (papers / doc["filename"]).write_bytes(b"")
    monkeypatch.setattr(index_pdfs, "PROJECT_ROOT", root)
    monkeypatch.setattr(index_pdfs, "Encoder", FakeEncoder)
    monkeypatch.setattr(index_pdfs, "verified_copy", lambda *args, **kwargs: None)
    monkeypatch.setattr(index_pdfs, "read_passages", fake_passages)
    count, covered = index_pdfs.build(tmp_path / "index", [])
    with sqlite3.connect(tmp_path / "index/evidence.sqlite3") as db:
        labels = {pid: json.loads(value) for pid, value in db.execute("SELECT id, labels FROM passages")}
    return count, covered, labels


def test_index_keeps_interpretation_passages_without_types(tmp_path, monkeypatch):
    count, covered, labels = _fake_index(tmp_path, monkeypatch)
    assert covered == 8 and count == len(labels)
    # 해석 주의 카드(F05-1) 구절은 유형 없이 색인된다: 규칙에서 닿지 않아 근거 검색 결과에 나오지 않는다.
    assert {pid: labels[pid] for pid in labels if pid.startswith("PDF-F05-")} == {
        "PDF-F05-1-1": [], "PDF-F05-2-1": [], "PDF-F05-3-1": []}
    # W79 구절은 정적 공간 패턴 근거로 닿는다.
    assert labels["PDF-W79-1-1"] == labels["PDF-W79-2-1"] == ["정적 공간 패턴"]


def test_index_still_rejects_passages_that_reach_no_type_without_the_mark(tmp_path, monkeypatch):
    manifest = load("pdf_evidence.json")
    del manifest["passage_metadata"]["PDF-F05-2"]["rules"]          # 표시를 지우면 연결 빠짐으로 멈춘다
    with pytest.raises(ValueError, match="위험 유형에 연결되지 않은 원문입니다: PDF-F05-2-1"):
        _fake_index(tmp_path, monkeypatch, manifest)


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
    # W79(스캔본, PDF 쪽 = 인쇄 쪽): DOI와 쪽
    assert links["W79-1"]["url"] == "https://doi.org/10.1093/brain/102.1.1"
    assert links["W79-1"]["title"].endswith("PDF 4쪽 (인쇄 4)") and links["W79-2"]["title"].endswith("PDF 23쪽 (인쇄 23)")


def test_dynamic_pattern_code_source_points_at_the_motion_rule():
    # LUMI11-1은 d7b1e87의 루미 1.1 코드다. web_player/는 지금 lumi 260f170 사본이지만 spatial_stft.py와
    # config.py는 d7b1e87과 같아서(web_player/SOURCE.md) 같은 줄 번호로 확인한다.
    folder = PROJECT_ROOT / "core/engine/runner/lumi11/vdcoreps"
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


def test_an_empty_end_phrase_reads_to_the_end_of_the_page(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    path = tmp_path / "one.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "First sentence here. Second sentence starts. Last words.")
        pdf.save(path)
    doc = {"id": "T", "title": "t", "url": "https://example.org", "passages": [
        [1, "1", "s", ["T-1"], "Second sentence", ""],
        [1, "1", "s", ["T-1"], "First sentence", "Last words"]]}
    bodies = [p["body"] for p in read_passages(path, doc)]
    assert bodies == ["Second sentence starts. Last words.", "First sentence here. Second sentence starts."]


@pytest.mark.pdf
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


# --- F25: 노션 F25 페이지 첨부본으로 다시 등록(2026-12-10) -----------------------------------------------------------
# 첨부본은 쪽 머리글 번호가 1–17이다(카드 원문 위치 "pp. 9–11"이 이 번호). 예전 판본의 인쇄 쪽 575는 쓰지 않는다.
F25_SHA256 = "54c10a037696ce4cf43fa4722cb080c529cc44b8d17c820220dd715476b2080f"
F25_LOCATION = "첨부 PDF §§5.3–5.4 및 Table 4, pp. 9–11"


def f25_registry():
    document = next(d for d in load("pdf_evidence.json")["documents"] if d["id"] == "F25")
    card = next(c for c in load("hazard_research.json")["sources"] if c["id"] == "F25-1")
    return document, card


def test_f25_passages_are_registered_in_order_and_card_location_is_unchanged():
    document, card = f25_registry()
    assert document["sha256"] == F25_SHA256
    assert [tuple(p[:4]) for p in document["passages"]] == [
        (11, "11", "§5.7 · Overview for designers", ["F25-1"]),
        (9, "9", "§5.3 · Flicker", ["F25-1"]),
        (10, "10", "§5.4 · Patterns", ["F25-1"]),
        # 12-11 위험 이유 검증으로 확정한 카드(뒤에 붙여 앞 구절 번호를 바꾸지 않는다)
        (3, "3", "PPR과 시각 유발 발작", ["F25-4"]),
        (6, "6", "PPR의 임상적 의미", ["F25-4"]),
        (11, "11", "Table 4 · 마지막 설명", ["F25-5"]),
        (10, "10", "§5.4 · Patterns", ["F25-10"])]
    assert all(len(p[4]) <= 60 and len(p[5]) <= 60 for p in document["passages"])
    # 카드의 원문 위치 문구(Table 4 포함)는 그대로 두고, 구절 연결만 세 구절로 넓힌다.
    assert card["location"] == F25_LOCATION
    assert card["evidence"]["passage_index"] == [1, 2, 3]


@pytest.mark.pdf
def test_f25_value_passages_hold_the_card_values_in_one_or_two_sentences():
    pymupdf = pytest.importorskip("pymupdf")
    folder = Path(os.getenv("LUMI_TEST_PDF_DIR") or PROJECT_ROOT / "data/hazard_subtitles/pdf_rag/papers")
    path = folder / "Fisher-consensus.pdf"
    if not path.is_file():
        pytest.skip("로컬 F25 PDF가 없습니다.")
    document, card = f25_registry()
    assert digest(path) == F25_SHA256
    flicker, cycles = re.findall(r"\d+–\d+", card["value"])      # "고위험 점멸 10–20 Hz 및 패턴 약 1–8 cpd"
    bodies = {p["id"]: p["body"] for p in read_passages(path, document)}
    assert list(bodies) == [f"PDF-F25-{i}-1" for i in range(1, 8)]
    assert f"{flicker} Hz" in bodies["PDF-F25-2-1"]                 # §5.3 Flicker
    assert f"{cycles} cycles per degree" in bodies["PDF-F25-3-1"]   # §5.4 Patterns (cpd = cycles per degree)
    for passage_id in ("PDF-F25-2-1", "PDF-F25-3-1"):
        body = bodies[passage_id]
        assert 1 <= len(re.split(r"(?<=[.!?]) (?=[A-Z])", body)) <= 2 and len(body) <= 300, passage_id
    # 인쇄 쪽 표시는 그 쪽 머리글의 번호와 같다.
    with pymupdf.open(path) as pdf:
        for page, printed, *_ in document["passages"]:
            blocks = pdf[page - 1].get_text("blocks")
            top = " ".join(" ".join(b[4] for b in blocks if b[6] == 0).split())[:40]
            assert re.match(rf"(?:\| )?{printed}(?: \|)? FISHER et al\.", top), (page, top)


def test_pdf_index_without_papers_prints_the_optional_step_and_stops(tmp_path, monkeypatch, capsys):
    """PDF 원문은 git에 없다: papers 폴더가 없거나 비었으면 오류 대신 안내 한 줄만 내고 아무것도 내려받지 않는다."""
    from knowledge.rag import index_pdfs

    monkeypatch.setattr(index_pdfs, "build", lambda *args: pytest.fail("색인을 만들려고 했습니다."))
    assert index_pdfs.main(["--directory", str(tmp_path / "pdf_rag")]) == 0
    (tmp_path / "pdf_rag" / "papers").mkdir(parents=True)
    (tmp_path / "pdf_rag" / "papers" / "notes.txt").write_text("x", encoding="utf-8")
    assert index_pdfs.main(["--directory", str(tmp_path / "pdf_rag")]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == [index_pdfs.SKIP_NOTICE] * 2 and "data/hazard_subtitles/pdf_rag" in lines[0]
    assert not (tmp_path / "pdf_rag" / "assets").exists()
    (tmp_path / "pdf_rag" / "papers" / "paper.pdf").write_bytes(b"%PDF")
    assert index_pdfs.has_papers(tmp_path / "pdf_rag", []) and index_pdfs.has_papers(tmp_path / "없음", [tmp_path])
