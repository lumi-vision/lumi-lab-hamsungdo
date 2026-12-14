"""P3 user paths. No external model, detector contract, or operational DB."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.explanation import decision, orchestrator, qa
from core.explanation.contracts import PipelineResult
from core.explanation.hazard_subtitles import chat
from core.explanation.hazard_subtitles.rag_generator import RagGenerationError
from core.explanation.tools import EvidenceError, measure
from core.explanation.vlm.base import PatternSceneOutput
from knowledge.graph import graph
from knowledge.rag import pdf_rag
from test_pattern_observation_store import Observer, complete, make_service, settings

QUESTION = "이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘."
ITU_FIRST = "휘도 플래시의 ITU 권고 PDF 원문과 쪽수를 찾아줘."
ITU_NEXT = "그럼 그 기준이 나오는 ITU 논문이랑 페이지 알려줘."
SCENE = "인물 뒤쪽 벽에 밝고 어두운 줄무늬가 반복됩니다."
FALSE = "흰색 점과 고양이가 움직입니다. 최대 99%라서 안전합니다."


def capture(name, question, result):
    print("P3_CAPTURE " + json.dumps([name, question, result], ensure_ascii=False))


class Provider(Observer):
    async def observe_pattern(self, images, context):
        self.calls.append(("observe_pattern", context))
        return PatternSceneOutput(text=SCENE if self.ids else "화면 정보가 부족합니다.",
                                  low_info=not self.ids, confirmed_feature_ids=self.ids)


class Generator:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    async def generate_chat(self, context):
        self.calls.append(context)
        if self.fail:
            raise RagGenerationError("private message")
        return FALSE, [next(iter(context["sources"]))]


def backend(directory=None, generator=None):
    return SimpleNamespace(data_dir=directory, rag=SimpleNamespace(generator=generator), _consume_request=lambda: None)


@pytest.fixture
def learned(monkeypatch):
    monkeypatch.setattr(decision, "origin", lambda segment: decision.Decision.LEARNED)


async def restart(tmp_path, settings, monkeypatch, *, visual=True, measured=True):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"synthetic video")
    provider = Provider(["repetition", "luminance_contrast"] if visual else [])
    original = make_service(settings, provider)
    calls = []

    async def frames(path, start, end, config):
        calls.append((path, start, end))
        if not measured:
            raise EvidenceError("표본 측정 실패")
        return [dict(ms=t, pairs=6, area=a, cpd=0) for t, a in [(250, .2), (450, .45), (650, .8)]]

    monkeypatch.setattr(measure, "pattern_frames", frames)
    monkeypatch.setattr(orchestrator, "measure_pattern", measure.measure_pattern)
    try:
        job, record = await complete(original, video)
        assert [name for name, _ in provider.calls].count("observe_pattern") == len(calls) == 1
    finally:
        await original.close()
    restarted = make_service(settings, Observer([], fail=True))
    return restarted, job, record.segment.segment_id, calls


@pytest.mark.parametrize("name,measured,visual", [
    ("A", True, True), ("B", False, True), ("C", True, False), ("D", False, False),
])
async def test_answers_after_restart(name, measured, visual, tmp_path, settings, monkeypatch, learned):
    pipeline, job, sid, calls = await restart(tmp_path, settings, monkeypatch, visual=visual, measured=measured)
    try:
        generator = Generator()
        answer = await qa.answer_pipeline_question(pipeline, backend(generator=generator), QUESTION, job, sid)
        text = answer["text"]
        capture(name, QUESTION, answer)
        assert "정적 공간 패턴 검출" in text and "내부 판정 원인은 확인할 수 없" in text
        assert "구현 기준" not in text and "40%" not in text and "0 cpd" not in text
        assert "99%" not in text and "안전합니다" not in text and "흰색 점" not in text
        assert (SCENE in text) == visual and ("뒤쪽 벽" in text) == visual
        assert ("45%" in text) == measured and ("측정 실패" in text) != measured
        assert ("W79-9" in text) == visual and ("일반 연구" in text) == (name == "D")
        assert ("W79-10" in text) == (name != "D")
        if name != "D":
            assert "예비 결과" in text and "시야각 반지름" in text and "임상 발작" in text
            assert any("Wilkins" in link["title"] and "PDF" in link["title"] for link in answer["sources"])
            assert all("구현 기준" not in key for key in generator.calls[0]["sources"])
        if measured:
            assert "표본" in text and "중앙값" in text and "시야 점유율" in text
        sub = pipeline.internal_segment_record(job, sid).subtitle
        assert sub.reason_line == "정적 공간 패턴 유형이 검출되어 건너뛰었어요."
        assert sub.warning_line == "규칙적인 반복 무늬가 나와요"
        if visual:
            assert sub.scene_line == SCENE
        capture("자막 " + name, "", sub.model_dump())
        assert pipeline.describer.calls == [] and len(calls) == 1
    finally:
        await pipeline.close()


async def test_selective_queries_and_measurement_writeback(tmp_path, settings, monkeypatch, learned):
    pipeline, job, sid, calls = await restart(tmp_path, settings, monkeypatch)
    try:
        record = pipeline.internal_segment_record(job, sid)
        record.evidence.measurement = None
        pipeline.store.save_record(job, record)
        service = backend(generator=Generator())
        for question in ("이 장면에 뭐가 보여?", "이 장면의 실제 판정 기준은?", "오늘 서울 날씨를 알려줘."):
            answer = await qa.answer_pipeline_question(pipeline, service, question, job, sid)
            assert not answer["sources"] and not answer["agent_steps"]
            assert "40%" not in answer["text"]
        assert len(calls) == 1
        for _ in range(2):
            answer = await qa.answer_pipeline_question(pipeline, service, "면적이 몇 %야?", job, sid)
            assert "45%" in answer["text"] and "뒤쪽" not in answer["text"] and not answer["sources"]
        assert len(calls) == 2 and not pipeline.describer.calls and not service.rag.generator.calls
        rec = pipeline.store.record(job, sid)
        assert rec.evidence.measurement.area_pct == 45
        for change, status in [({"pairs": 0}, "무늬를 확인하지 못해"), ({"source": "other"}, "출처 미확인")]:
            ev = rec.evidence.model_copy(update={"measurement": rec.evidence.measurement.model_copy(update=change)})
            pipeline.store.save_record(job, rec.model_copy(update={"evidence": ev}))
            answer = await qa.answer_pipeline_question(pipeline, service, "무늬 측정값은?", job, sid)
            assert status in answer["text"] and "45%" not in answer["text"]
    finally:
        await pipeline.close()


async def test_unknown_and_mixed_video(tmp_path, settings, monkeypatch):
    pipeline, job, sid, _ = await restart(tmp_path, settings, monkeypatch)
    try:
        rec = pipeline.internal_segment_record(job, sid)
        other = rec.model_copy(deep=True)
        other.segment.segment_id = sid[:-1] + "2"
        other.segment.model.name = "unverified"
        assert decision.origin(other.segment) == decision.Decision.UNKNOWN
        monkeypatch.setattr(pipeline, "internal_segment_record", lambda *_: other)
        service = backend(generator=Generator())
        answer = await qa.answer_pipeline_question(pipeline, service, QUESTION, job, other.segment.segment_id)
        assert "출처가 확인되지" in answer["text"] and "일반 연구" in answer["text"]
        assert not any(t in answer["text"] for t in ("40%", "45%", "인물", "딥러닝", "규칙 엔진"))
        capture("출처 미확정", QUESTION, answer)
        last = rec.model_copy(deep=True)
        last.segment.segment_id = sid[:-1] + "3"
        original = decision.origin
        monkeypatch.setattr(decision, "origin", lambda s: decision.Decision.LEARNED if
                            s.segment_id == last.segment.segment_id else original(s))
        result = PipelineResult.model_validate(pipeline.result(job))
        result.segments = [rec, other, last]
        monkeypatch.setattr(pipeline, "result", lambda *_: result)
        answer = await qa.answer_pipeline_video_question(pipeline, service, "영상 전체 검출 기준은?", job)
        text = answer["text"]
        assert "위험 구간 3개" in text and "40%" not in text and not answer["sources"]
        assert all(t in text for t in ("출처가 확인되지", "규칙 엔진", "딥러닝"))
        assert not service.rag.generator.calls
        capture("혼합 영상", "영상 전체 검출 기준은?", answer)
    finally:
        await pipeline.close()


async def test_qa03_and_out_of_scope(tmp_path, settings, monkeypatch):
    pipeline, job, sid, _ = await restart(tmp_path, settings, monkeypatch)
    try:
        rec = pipeline.internal_segment_record(job, sid)
        rec.segment.hazard_type = "휘도 플래시"
        rec.evidence.pattern_observation = rec.evidence.measurement = None
        rec.evidence.scene.text = "단색 화면의 밝기만 달라집니다."
        pipeline.store.save_record(job, rec)
        generator = Generator()
        service = backend(generator=generator)
        question = "이 장면은 왜 위험해요? 화면에 뭐가 보이는지도 설명해 줘."
        answer = await qa.answer_pipeline_question(pipeline, service, question, job, sid)
        capture("QA-03", question, answer)
        assert "밝기만" in answer["text"]
        assert all(t not in answer["text"] for t in ("흰색 점", "고양이", "99%", "인물 뒤쪽"))
        assert not generator.calls
        detection = await qa.answer_pipeline_question(pipeline, service, "왜 검출됐나요?", job, sid)
        assert generator.calls and "밝기만" in detection["text"] and "흰색 점" not in detection["text"]
        for question in ("오늘 서울 날씨를 알려줘.", "점심 메뉴 추천해줘", "파이썬으로 정렬하는 법은?"):
            segment = await qa.answer_pipeline_question(pipeline, None, question, job, sid)
            video = await qa.answer_pipeline_video_question(pipeline, None, question, job)
            assert segment["pipeline"]["segment_id"] == sid and segment["pipeline"]["scope"] == "segment"
            assert video["pipeline"]["engines"] == [segment["pipeline"]["engine"]]
            for result in (segment, video,
                           await chat.answer_question(None, question, hazard_types=["휘도 플래시"])):
                assert result["mode"] == "clarify" and not result["sources"] and not result["agent_steps"]
                assert not result["evidence_paths"] and "휘도 플래시" not in result["text"]
            if "서울" in question:
                capture("QA-05", question, segment)
                capture("QA-05 영상", question, video)
    finally:
        await pipeline.close()


async def test_failures_retain_records(tmp_path, settings, monkeypatch, learned):
    pipeline, job, sid, _ = await restart(tmp_path, settings, monkeypatch)
    try:
        answer = await qa.answer_pipeline_question(pipeline, backend(generator=Generator(True)), QUESTION, job, sid)
        assert answer["mode"] == "fallback" and answer["generation_error"] and "private" not in str(answer)
        assert SCENE in answer["text"] and "45%" in answer["text"] and "예비 결과" in answer["text"]
        capture("생성 실패", QUESTION, answer)

        def outage():
            raise graph.KGBackendError("private")

        monkeypatch.setattr(graph, "_load", outage)
        answer = await qa.answer_pipeline_question(pipeline, backend(), QUESTION, job, sid)
        assert SCENE in answer["text"] and "45%" in answer["text"] and "지식그래프" in answer["text"]
        assert not answer["sources"] and answer["unavailable"] and "private" not in str(answer)
        capture("DB 장애", QUESTION, answer)
    finally:
        await pipeline.close()


@pytest.mark.pdf
async def test_qa04_with_index_and_failing_generator(tmp_path, settings, monkeypatch):
    directory = os.environ.get("LUMI_TEST_P21_PDF_DIR")
    if not directory:
        pytest.skip("separate P2.1 PDF index required")
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", directory)
    pipeline, job, sid, calls = await restart(tmp_path, settings, monkeypatch)
    try:
        rec = pipeline.internal_segment_record(job, sid)
        rec.segment.hazard_type = "휘도 플래시"
        rec.evidence.pattern_observation = rec.evidence.scene = rec.evidence.measurement = None
        pipeline.store.save_record(job, rec)
        service = backend(tmp_path, Generator(True))
        for i, question in enumerate((ITU_FIRST, ITU_NEXT, ITU_NEXT)):
            answer = await qa.answer_pipeline_question(pipeline, service, question, job, sid, "휘도 플래시")
            if i < 2:
                capture("QA-04-" + str(i+1), question, answer)
            assert answer["mode"] == "fallback" and answer["generation_error"]
            assert "PDF 5쪽 (인쇄 3)" in answer["text"] and "Annex 1 · Guideline 1" in answer["text"]
            assert "itu.int" in answer["text"] and all("ITU" in s["title"] for s in answer["sources"])
            assert {p["passage_id"] for p in answer["evidence_paths"]} == {"PDF-ITU-1-1", "PDF-ITU-3-1"}
            assert all(k.startswith("PDF-ITU-") for k in service.rag.generator.calls[-1]["sources"])
            if not i:
                assert "pair of opposing changes" in answer["text"]
        reply = await chat.answer_question(backend(tmp_path), "그럼 ITU 페이지는?", previous_topic="휘도 플래시")
        assert "PDF 5쪽" in reply["text"]
        assert not pipeline.describer.calls and len(calls) == 1
    finally:
        await pipeline.close()


@pytest.mark.pdf
async def test_reference_and_feature_access(tmp_path, settings, monkeypatch, learned):
    directory = os.environ.get("LUMI_TEST_P21_PDF_DIR")
    if not directory:
        pytest.skip("separate P2.1 PDF index required")
    monkeypatch.setenv("LUMI_PDF_RAG_DIR", directory)
    pipeline, job, sid, _ = await restart(tmp_path, settings, monkeypatch)
    try:
        question = "ITU 정적 패턴 면적 기준은?"
        answer = await qa.answer_pipeline_question(pipeline, backend(tmp_path), question, job, sid)
        assert "40%" in answer["text"] and "45%" not in answer["text"] and "직접 비교하지" in answer["text"]
        assert "면적만으로" in answer["text"] and "참고 문헌" in answer["text"]
        capture("ITU 참고 조건", question, answer)
        question = "Study 9 preliminary results and pattern size 원문"
        answer = await qa.answer_pipeline_question(pipeline, backend(tmp_path), question, job, sid)
        assert any(p["passage_id"] == "PDF-W79-14-1" and p["rule_ids"] == [] for p in answer["evidence_paths"])
        assert "예비 결과" in answer["text"] and "환자마다" in answer["text"]
    finally:
        await pipeline.close()


async def test_pdf_failure_modes_and_rule_scope(tmp_path, monkeypatch):
    import sqlite3

    import numpy as np

    monkeypatch.setenv("LUMI_PDF_RAG_DIR", str(tmp_path))
    service = backend(tmp_path)
    before = await chat.answer_question(service, ITU_FIRST)
    assert "색인이 없습니다" in before["text"] and not before["evidence_paths"] and before["sources"]
    monkeypatch.setattr(pdf_rag, "encode_query", lambda *_: np.ones(1, dtype="<f4"))
    path = tmp_path / "evidence.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE metadata(version TEXT)")
        db.execute("INSERT INTO metadata VALUES (?)", (pdf_rag.INDEX_VERSION,))
        db.execute("CREATE TABLE topics(label TEXT, vector BLOB)")
        db.execute("CREATE TABLE passages(id TEXT, cards TEXT, body TEXT, vector BLOB)")
        db.execute("INSERT INTO passages VALUES (?,?,?,?)", ("PDF-ITU-2-1", '["ITU-2"]', "red only",
                                                            np.ones(1, dtype="<f4").tobytes()))
    missing = await chat.answer_question(service, ITU_FIRST)
    assert "색인에 없는 등록 구절" in missing["text"] and "red only" not in missing["text"]
    # All eight approved types have ITU edges. Simulate a topic without eligible passages.
    with monkeypatch.context() as isolated:
        from knowledge.graph.research_graph import ResearchGraph
        isolated.setattr(ResearchGraph, "passage_paths", lambda *_: {})
        no_hits = await chat.answer_question(service, ITU_FIRST)
    assert "일치하는 구절을 찾지 못" in no_hits["text"] and not no_hits["sources"]

    def outage():
        raise graph.KGBackendError("private")

    monkeypatch.setattr(graph, "_load", outage)
    failed = await chat.answer_question(service, ITU_FIRST)
    assert "지식그래프" in failed["text"] and not failed["sources"] and not failed["generation_error"]


async def test_eight_rule_answers_from_recorded_source(tmp_path, settings, monkeypatch):
    pipeline, job, sid, _ = await restart(tmp_path, settings, monkeypatch)
    try:
        rec = pipeline.internal_segment_record(job, sid)
        rec.evidence.measurement = None
        rec.evidence.scene = rec.evidence.pattern_observation = None
        for label in chat.ALIASES:
            rec.segment.hazard_type = label
            pipeline.store.save_record(job, rec)
            answer = await qa.answer_pipeline_question(pipeline, backend(), "이 구간 기준은?", job, sid)
            assert answer["pipeline"]["criteria_engine"] == "lumi-1.1" and "루미 1.0" not in answer["text"]
            assert label in answer["text"] and answer["sources"] and not answer["agent_steps"]
        assert not pipeline.describer.calls
    finally:
        await pipeline.close()


@pytest.mark.engine
async def test_local_worker_measurement_after_restart(tmp_path, settings, monkeypatch, learned):
    """Use only the explicitly selected P2 synthetic clip, with a real A1 measurement process."""
    clip = os.environ.get("LUMI_TEST_P3_STRIPES")
    if not clip:
        pytest.skip("requires the local P2 synthetic stripe fixture")
    video = tmp_path / "stripes.mp4"
    video.write_bytes(Path(clip).read_bytes())
    monkeypatch.setattr(orchestrator, "measure_pattern", measure.measure_pattern)
    pipeline = make_service(settings, Provider([]))
    try:
        job, rec = await complete(pipeline, video)
        m = rec.evidence.measurement
        assert m is not None and m.pairs > 0 and m.cpd > 0, rec.errors
        assert m.source == measure.a1_source(measure.REVISION)
    finally:
        await pipeline.close()
    pipeline = make_service(settings, Observer([], fail=True))
    try:
        question = "면적과 공간 주파수 측정값은?"
        answer = await qa.answer_pipeline_question(pipeline, backend(), question, job, rec.segment.segment_id)
        assert not answer["agent_steps"] and not pipeline.describer.calls
        assert f"{m.area_pct:g}%" in answer["text"] and f"{m.cpd:g} cpd" in answer["text"]
        capture("실측", question, answer)
    finally:
        await pipeline.close()
