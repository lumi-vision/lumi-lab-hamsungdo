"""K09–K11. Use only temporary SQLite, fake Neo4j and approved offline fixtures."""

import builtins
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from core.engine.catalog import list_models
from core.explanation.contracts import DetectionEngine, PipelineResult, SegmentRecord
from core.explanation.hazard_subtitles import chat
from core.explanation.hazard_subtitles.video_chat import VideoTools
from core.explanation.qa import answer_pipeline_question, answer_pipeline_video_question
from core.explanation.subtitles import build_warning_result
from knowledge.graph import graph, neo4j_backend
from knowledge.graph.build import load_sources, load_snapshot
from knowledge.graph.hazard_knowledge import KnowledgeGraph, explain_types, load_graph
from knowledge.graph.migration import p1_seed
from knowledge.graph.neo4j_backend import Neo4jKnowledgeGraph
from knowledge.graph.research_graph import ResearchGraph, load_research_graph
from knowledge.rag import pdf_rag
from scripts.knowledge import kg_sync
from shared.schemas import MediaMetadata
from test_kg_neo4j import FakeDriver


@pytest.fixture
def db(approved_seed, monkeypatch):
    driver = FakeDriver(reverse=True)
    kg_sync.sync(driver, "neo4j", approved_seed)
    driver.statements.clear()
    kg = Neo4jKnowledgeGraph(driver)
    monkeypatch.setattr(graph, "_load", lambda: kg)
    return driver


def test_seed_is_repeatable_and_preserves_v25(approved_seed, db):
    snapshot, sources = load_snapshot(), load_sources()
    assert approved_seed == p1_seed(snapshot, sources)
    assert not kg_sync.validate(approved_seed)
    assert approved_seed["edges"] == snapshot["edges"]
    assert len(approved_seed["nodes"]) == len(snapshot["nodes"]) + 1
    kg_sync.sync(db, "neo4j", approved_seed)
    assert kg_sync.compare(db, "neo4j", approved_seed) == []
    assert load_graph() == KnowledgeGraph.model_validate(sources["knowledge"])
    pdf = sources["pdf"]
    before = ResearchGraph(sources["research"], pdf["passage_metadata"], pdf["documents"])
    after = load_research_graph()
    assert list(before.rules.items()) == list(after.rules.items())
    assert list(before.cards.items()) == list(after.cards.items())
    assert after.passage_metadata == before.passage_metadata
    assert list(before.answer_cards) == list(after.answer_cards)
    assert len(after.cards) == 35 and len(after.answer_cards) == 22
    assert "F25-10" not in after.answer_sources(after.rules_by_id["O07"])
    for label in before.rules:
        assert list(before.walk_rules([label])) == list(after.walk_rules([label]))
    for code in before.cards:
        assert before.source_link(code) == after.source_link(code)
    expected = graph.MemoryGraph(snapshot)
    current = graph.load_knowledge_graph()
    for hazard in before.rules:
        assert current.kg_risk_reasons(hazard) == expected.kg_risk_reasons(hazard)
        for engine in list_models():
            assert current.kg_trace(hazard, engine.engine) == expected.kg_trace(hazard, engine.engine)
    for code in before.cards:
        assert current.kg_get_sources(code) == expected.kg_get_sources(code)


def test_passage_scope_and_stale_sqlite_tags(db):
    research = load_research_graph()
    assert len(research.index_passages) == 43
    assert "rules" not in research.passage_metadata["PDF-ITU-1"]
    assert research.passage_metadata["PDF-ITU-2"]["rules"] == ["O04"]
    assert research.passage_metadata["PDF-JOR-6"]["rules"] == ["O03"]
    assert sum(m.get("rules") == [] for m in research.passage_metadata.values()) == 19
    passages = [{"id": f"{prefix}-1", "cards": row[3]} for prefix, (_, row) in research.index_passages.items()]
    passages += [{"id": "PDF-ITU-6-2", "cards": ["ITU-1"]}, {"id": "PDF-UNKNOWN-1-1", "cards": ["ITU-1"]}]
    selected = research.passage_paths(research.walk_rules(["휘도 플래시"]), passages)
    assert {k for k in selected if k.startswith("PDF-ITU")} == {"PDF-ITU-1-1", "PDF-ITU-3-1"}
    assert "PDF-UNKNOWN-1-1" not in selected
    red = research.passage_paths(research.walk_rules(["적색 플래시"]), passages)
    assert "PDF-ITU-2-1" in red
    all_paths = research.passage_paths(research.walk_rules(research.rules), passages)
    assert all(research.passage_metadata.get(k.rsplit("-", 1)[0], {}).get("rules") != [] for k in all_paths)


def make_pipeline():
    media_id = "a" * 64
    record = SegmentRecord(
        media_id=media_id, created_at=datetime.now(timezone.utc), pipeline_version="fixture",
        gate=dict(uncertain=False, config_hash="0" * 12),
        segment=dict(segment_id=media_id[:12] + "-s001", start_ms=1200, end_ms=1800,
                     hazard_type="휘도 플래시", source="vendor", model=dict(name="lumi-1.1", version="fixture")),
        evidence=dict(scene=dict(text="밝은 화면", low_info=False, model="fixture", backend="fake")))
    metadata = MediaMetadata(duration_ms=6000, width=320, height=180, fps=25)
    warning = build_warning_result(media_id, metadata, "fixture", [record])
    result = PipelineResult.assemble(warning, [record])
    return SimpleNamespace(result=lambda *_: result, segment_record=lambda *_: record,
                           config=SimpleNamespace(evidence=SimpleNamespace(adjacent_scenes=0)),
                           describer=SimpleNamespace(backend="fake"))


def service(directory=None):
    return SimpleNamespace(data_dir=directory, rag=SimpleNamespace(generator=None),
                           result=lambda _: {"events": []}, configuration_message=None)


def make_index(directory, monkeypatch):
    with sqlite3.connect(directory / "evidence.sqlite3") as conn:
        conn.execute("CREATE TABLE metadata(version TEXT)")
        conn.execute("INSERT INTO metadata VALUES (?)", (pdf_rag.INDEX_VERSION,))
        conn.execute("CREATE TABLE topics(label TEXT, vector BLOB)")
        conn.execute("CREATE TABLE passages(id TEXT, cards TEXT, body TEXT, vector BLOB)")
        for index, card in [(1, "ITU-1"), (2, "ITU-2"), (3, "ITU-3")]:
            conn.execute("INSERT INTO passages VALUES (?,?,?,?)",
                         (f"PDF-ITU-{index}-1", json.dumps([card]), "fixture", np.array([1], "<f4").tobytes()))
    monkeypatch.setattr(pdf_rag, "cached_encoder", lambda _: SimpleNamespace(encode=lambda *_: np.array([[1]])))
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(directory))


async def test_runtime_without_knowledge_files(db, monkeypatch, tmp_path):
    make_index(tmp_path, monkeypatch)
    blocked = {"kg_snapshot.json", "kg_mapping.yaml", "hazard_knowledge.json",
               "hazard_research.json", "pdf_evidence.json"}

    def guard(opener):
        def check(file, *args, **kwargs):
            if not isinstance(file, int) and Path(file).name in blocked:
                pytest.fail(f"runtime knowledge file access: {file}")
            return opener(file, *args, **kwargs)
        return check

    for module in (builtins, io):
        monkeypatch.setattr(module, "open", guard(module.open))
    kg = graph.load_knowledge_graph()
    assert len(explain_types()["explanations"]) == 8
    assert kg.kg_compare_versions("휘도 플래시", "lumi-1.0", "lumi-1.1")
    assert len(kg.kg_risk_reasons("정적 공간 패턴")) == 6
    assert kg.kg_get_sources("ITU-1")["claims"][0]["id"] == "ITU-1"
    assert kg.kg_trace("휘도 플래시", "lumi-1.1")["checked"]
    answer = await chat.answer_question(service(tmp_path), "정적 공간 패턴은 왜 위험해요?")
    assert answer["sources"]
    for label in load_research_graph().rules:
        reply = await chat.answer_question(service(tmp_path), "기준은?", hazard_types=[label])
        assert label in reply["text"] and reply["sources"]
    pipeline = make_pipeline()
    for reply in (await answer_pipeline_question(pipeline, service(tmp_path), "왜 검출됐나요?", "job", "seg"),
                  await answer_pipeline_video_question(pipeline, service(tmp_path), "전체 영상 결과는?", "job")):
        assert reply["evidence_paths"] and "휘도 플래시" in reply["text"]
        assert {p["passage_id"] for p in reply["evidence_paths"]} == {"PDF-ITU-1-1", "PDF-ITU-3-1"}
    extra = await VideoTools(service(tmp_path), "job").search_evidence("휘도 플래시", "휘도 플래시", "ITU-1")
    assert "PDF-ITU-1-1" in extra["sources"]
    assert {s for s, _, _ in db.statements} == set(neo4j_backend.READ_QUERIES)
    assert {mode for _, _, mode in db.statements} == {"READ"}


def test_engine_validation_does_not_open_db(runtime_loader, monkeypatch):
    monkeypatch.setattr(neo4j_backend, "neo4j_settings", lambda: pytest.fail("input validation opened the DB"))
    for backend in ("neo4j", "json"):
        monkeypatch.setenv(graph.BACKEND_ENV, backend)
        for model in list_models():
            data = dict(model_id=model.model_id, name=model.engine, version="fixture",
                        hazard_types_supported=list(model.hazard_types))
            assert DetectionEngine(**data).hazard_types_supported == list(model.hazard_types)
            for invalid in [list(model.hazard_types[:-1]), [*model.hazard_types, model.hazard_types[0]],
                            list(next(item for item in list_models() if item != model).hazard_types)]:
                with pytest.raises(ValidationError):
                    DetectionEngine(**{**data, "hazard_types_supported": invalid})
    with pytest.raises(graph.KGQueryError):
        graph.load_knowledge_graph().engine_hazard_types("lumi-1.2")


async def test_outage_keeps_records_and_does_not_invent_sources(db):
    assert explain_types(["미등록"])["explanations"][0]["generation_status"] == "not_found"
    db.fail = OSError("secret")
    assert explain_types(["휘도 플래시"])["explanations"][0]["generation_status"] == "unavailable"
    pipeline = make_pipeline()
    scene = await answer_pipeline_question(pipeline, service(), "왜 검출됐나요?", "job", "seg")
    video = await answer_pipeline_video_question(pipeline, service(), "전체 영상 결과는?", "job")
    for reply in (scene, video):
        assert reply["mode"] == "recorded" and reply["unavailable"]
        assert not reply["sources"] and not reply["evidence_paths"]
        assert "휘도 플래시" in reply["text"] and "secret" not in str(reply)
    assert "밝은 화면" in scene["text"]
    assert "1개" in video["text"]
    db.fail = None
    assert load_graph().lookup("휘도 플래시").found


async def test_missing_card_fails_closed(db):
    db.detach_delete({db.kg_node("claim:ITU-1")})
    reply = await chat.answer_question(service(), "휘도 플래시 기준은?")
    assert "ITU-1" in reply["unavailable"][0]["reason"] and not reply["sources"]


def test_missing_restriction_never_widens_search(approved_seed):
    seed = deepcopy(approved_seed)
    next(n for n in seed["nodes"] if n["id"] == "passage:ITU#2")["props"].pop("allowed_rules")
    with pytest.raises(graph.KGDataError):
        graph.MemoryGraph(seed).research()


async def test_index_absent_is_distinct_from_no_hit(db, tmp_path, monkeypatch):
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    reply = await chat.answer_question(service(tmp_path), "휘도 플래시 기준은?")
    assert "색인이 없습니다" in reply["unavailable"][0]["reason"]
    make_index(tmp_path, monkeypatch)
    assert pdf_rag.retrieve(tmp_path, "기준은?", ["미등록"])["hits"] == []
    reply = await chat.answer_question(service(tmp_path), "정적 공간 패턴 기준은?")
    assert "구절을 찾지 못" in reply["unavailable"][0]["reason"]
    assert not reply["evidence_paths"] and reply["sources"]


async def test_eight_answers_and_version_query_match_v25(db, monkeypatch):
    """Compare the entire response against the original pre-migration data, including citations."""
    sources = load_sources()
    old = graph.MemoryGraph(load_snapshot())
    definitions = KnowledgeGraph.model_validate(sources["knowledge"])
    manifest = sources["pdf"]
    research = ResearchGraph(sources["research"], manifest["passage_metadata"], manifest["documents"])
    questions = [f"{label} 기준의 출처는?" for label in research.rules]
    questions += ["루미 1.0과 1.1의 차이는?", "정적 공간 패턴은 왜 위험해요?",
                  "휘도 플래시의 ITU 권고 PDF 원문과 쪽수를 찾아줘."]
    with monkeypatch.context() as before:
        before.setattr(chat, "load_graph", lambda: definitions)
        before.setattr(chat, "load_research_graph", lambda: research)
        before.setattr(chat, "load_knowledge_graph", lambda: old)
        expected = [await chat.answer_question(service(), question) for question in questions]
    assert all(reply["sources"] for reply in expected)
    assert [await chat.answer_question(service(), question) for question in questions] == expected


def test_offline_plan_does_not_connect_or_write(monkeypatch, capsys):
    def fail(*args):
        pytest.fail("opened a driver during offline validation")
    assert kg_sync.main(["--p1", "--dry-run"], connect=fail) == 0
    assert "P1 seed:" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        kg_sync.main(["--p1"], connect=fail)
