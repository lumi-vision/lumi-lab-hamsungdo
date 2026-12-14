"""Exercise P2 using the active tools and an explicit mock of the future scene handoff."""

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import httpx2
import numpy as np
import pytest
import sqlite3

from core.explanation.config import load_config
from core.explanation.contracts import SceneDescription
from core.explanation.gate import scene_low_info
from core.explanation.hazard_subtitles.openai_client import OpenAIResponses
from core.explanation.hazard_subtitles.pattern_evidence import collect_pattern_evidence
from core.explanation.tools import DescriberError, EvidenceError, measure, scene
from core.explanation.tools.pattern_observation import (
    MeasurementStatus as Status, SceneRange, measure_independent_pattern, summarize_observation,
)
from core.explanation.vlm.base import PatternSceneOutput, SceneOutput, VlmError
from core.explanation.vlm.gemini_backend import GeminiSceneDescriber
from core.explanation.vlm.openai_backend import OpenAISceneDescriber
from core.explanation.vlm.qwen_llama_backend import QwenLlamaSceneDescriber
from knowledge.graph import graph, neo4j_backend
from knowledge.graph.features import RISK_REASONS, STATIC_PATTERN
from knowledge.rag import pdf_rag
from scripts.knowledge import kg_sync
from test_kg_neo4j import FakeDriver


RANGE = SceneRange("test-video", "test-segment", 100, 400)
CONFIG = load_config()
STRIPES = [{"ms": 100, "area": 0.45, "pairs": 6, "cpd": 2.5},
           {"ms": 200, "area": 0.2, "pairs": 3, "cpd": 2.0},
           {"ms": 300, "area": 0.9, "pairs": 7, "cpd": 3.0}]
FLAT = [{"ms": 100, "area": 0.0, "pairs": 0, "cpd": 0.0}]


@pytest.fixture
def repository(approved_seed, monkeypatch):
    driver = FakeDriver(reverse=True)
    kg_sync.sync(driver, "neo4j", approved_seed)
    driver.statements.clear()
    kg = neo4j_backend.Neo4jKnowledgeGraph(driver)
    monkeypatch.setattr(graph, "_load", lambda: kg)
    return kg, driver


@pytest.fixture
def pdf_index(tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / "evidence.sqlite3") as conn:
        conn.execute("CREATE TABLE metadata(version TEXT)")
        conn.execute("INSERT INTO metadata VALUES (?)", (pdf_rag.INDEX_VERSION,))
        conn.execute("CREATE TABLE topics(label TEXT, vector BLOB)")
        conn.execute("CREATE TABLE passages(id TEXT, cards TEXT, body TEXT, vector BLOB)")
        for passage_id, card in [("PDF-W79-11-1", "W79-10"), ("PDF-F25-4-1", "F25-4"),
                                 ("PDF-ITU-6-1", "ITU-4"), ("PDF-W79-14-9", "ITU-4")]:
            conn.execute("INSERT INTO passages VALUES (?, ?, ?, ?)",
                         (passage_id, json.dumps([card]), "mock chunk", np.array([1], "<f4").tobytes()))
    monkeypatch.setattr(pdf_rag, "cached_encoder", lambda _: SimpleNamespace(encode=lambda *_: np.array([[1]])))
    return tmp_path


@pytest.mark.parametrize("measured,confirmed,reason_ids", [
    (True, True, ["RR-O07-1", "RR-O07-2", "RR-O07-5", "RR-O07-3"]),
    (False, True, ["RR-O07-1", "RR-O07-3"]),
    (True, False, ["RR-O07-1", "RR-O07-2", "RR-O07-5"]),
    (False, False, []),
], ids=["A", "B", "C", "D"])
async def test_measurement_and_observation_cases(measured, confirmed, reason_ids, repository, pdf_index, monkeypatch):
    kg, driver = repository
    calls = []

    async def worker(module, args, *, timeout_s, name):
        calls.append(module)
        if not measured:
            raise measure.DetectorError("fixture measurement failure")
        assert args[args.index("--start-ms") + 1] == "100"
        assert args[args.index("--end-ms") + 1] == "400"
        return json.dumps({"revision": measure.REVISION, "frames": STRIPES}).encode()

    async def keyframe(path, ms, *_):
        return b"stripes" if confirmed else b"uniform"

    class Observer:
        backend = "fake"
        model = "fixture"

        async def observe_pattern(self, images, context):
            calls.append("observe")
            assert len(images) == 2
            assert set(context) == {"prompt_version", "frames"}
            text = "벽에 밝고 어두운 줄이 반복됩니다." if confirmed else "균일한 화면의 밝기가 두 프레임에서 다릅니다."
            ids = ["repetition", "luminance_contrast"] if confirmed else []
            return PatternSceneOutput(text=text, low_info=False, confirmed_feature_ids=ids)

    monkeypatch.setattr(measure, "run_detector_worker", worker)
    monkeypatch.setattr(scene, "keyframe_jpeg", keyframe)
    measurement = await measure_independent_pattern(Path("mock.mp4"), RANGE, CONFIG.evidence.measurement)
    observation = await scene.observe_pattern_scene(Path("mock.mp4"), RANGE, SimpleNamespace(keyframes_ms=[100, 300]),
                                                    Observer(), CONFIG.vlm)
    result = await collect_pattern_evidence(RANGE, STATIC_PATTERN, "어떤 특징이 보이나요?", measurement=measurement,
                                            observation=observation, directory=pdf_index)
    assert calls == [measure.PATTERN_WORKER, "observe"]
    assert result["confirmed_feature_ids"] == (("repetition", "luminance_contrast") if confirmed else ())
    assert result["measurement"].status == (Status.VALID if measured else Status.FAILED)
    assert [item["reason"]["id"] for item in result["literature"]] == reason_ids
    assert len(driver.statements) == bool(reason_ids)
    if not reason_ids:
        assert result["status"] == "no_features" and result["pdf"] is None
    else:
        assert result["status"] == "ok"
        assert "PDF-W79-14" in result["pdf"]["missing"]
        assert "PDF-ITU-6-1" not in [hit["id"] for hit in result["pdf"]["hits"]]
        assert "PDF-W79-14-9" not in [hit["id"] for hit in result["pdf"]["hits"]]
        w79 = next(hit for hit in result["pdf"]["hits"] if hit["index_prefix"] == "PDF-W79-11")
        assert {trace["role"] for trace in w79["paths"]} == {"support"}
    if measured:
        assert measurement.metrics["pattern_area"].value == 45
        assert measurement.sampled_ms == (100, 200, 300)
        area = next(item for item in result["literature"] if item["feature_id"] == "pattern_area")
        assert area["reference"]["comparison"] == "not_comparable"
        assert area["reference"]["provenance"] == ["standard_as_is"]
        assert area["reference"]["claims"][0]["id"] == "ITU-4"
        claims = {c["id"]: c for c in area["reason"]["claims"]}
        assert claims["W79-10"]["role"] == "support" and claims["W79-10"]["limit"]
        assert claims["F25-5"]["role"] == "reference" and claims["F25-5"]["condition"]
        assert area["metric"]["id"] == "metric:pattern_area"


async def test_measurement_status_and_scope(repository):
    flat = summarize_observation(RANGE, FLAT, 8)
    assert flat.status == Status.PATTERN_UNCONFIRMED
    assert flat.metrics["pattern_area"].status == Status.ZERO
    assert flat.metrics["pattern_pairs"].value == 0
    assert flat.metrics["pattern_cpd"].status == Status.PATTERN_UNCONFIRMED
    assert flat.metrics["pattern_cpd"].value is None
    assert flat.comparison == Status.NOT_COMPARABLE
    even = summarize_observation(RANGE, [dict(STRIPES[0], pairs=1), dict(STRIPES[1], pairs=2)], 8)
    assert even.metrics["pattern_pairs"].value == 1.5
    missing = summarize_observation(RANGE, [{"ms": 100}], 8)
    assert missing.status == missing.metrics["pattern_cpd"].status == Status.MISSING
    assert summarize_observation(RANGE, [dict(STRIPES[0], cpd=0)], 8).metrics["pattern_cpd"].status == Status.MISSING
    assert (await measure_independent_pattern(Path("unused"), RANGE, None)).status == Status.NOT_RUN
    assert (await measure_independent_pattern(Path("unused"), RANGE, None, supported=False)).status == Status.UNSUPPORTED
    with pytest.raises(EvidenceError):
        summarize_observation(RANGE, [dict(STRIPES[0], ms=400)], 8)
    wrong = replace(RANGE, media_id="other")
    observation = scene.SceneObservation(wrong, (100,), "fake", "fixture",
                                         PatternSceneOutput(text="줄무늬", low_info=False,
                                                            confirmed_feature_ids=["repetition"]))
    result = await collect_pattern_evidence(RANGE, STATIC_PATTERN, "", measurement=replace(flat, scene=wrong),
                                            observation=observation)
    assert result["unavailable"] == ["measurement_scope_mismatch", "observation_scope_mismatch"]
    assert not result["literature"]
    assert not repository[1].statements


@pytest.mark.parametrize("ids,expected", [(None, None), ([], ()), (["bad"], None), (["pattern_area"], None),
                                        (["pattern_orientation_shape"], None), (["bad", "repetition"], ("repetition",))])
def test_structured_ids_never_derived_from_free_text(ids, expected):
    data = {"text": "줄무늬인지 확인하기 어렵습니다.", "low_info": False}
    assert PatternSceneOutput.model_validate(data, strict=True).confirmed_feature_ids is None
    assert PatternSceneOutput.model_validate({**data, "confirmed_feature_ids": ids},
                                            strict=True).confirmed_feature_ids == expected


async def test_all_six_reasons_and_pdf_limit(repository, pdf_index, tmp_path):
    kg, driver = repository
    results = kg.feature_evidence(STATIC_PATTERN, RISK_REASONS)
    assert {item["reason"]["id"] for item in results} == set(RISK_REASONS.values())
    assert kg.feature_evidence("휘도 플래시", ["repetition"]) == []
    # W79-10 is absent from the O07 rule card list. This access is allowed by RiskReason, including for rules: [].
    area = [item for item in results if item["feature_id"] == "pattern_area"]
    pdf = pdf_rag.retrieve_feature_passages(pdf_index, "크기", area)
    assert pdf["status"] == "retrieved" and "PDF-W79-14" in pdf["missing"]
    assert {hit["index_prefix"] for hit in pdf["hits"]} == {"PDF-W79-11"}
    assert pdf_rag.retrieve_feature_passages(tmp_path / "missing", "크기", area)["status"] == "index_missing"
    assert not kg.research().passage_paths(kg.research().walk_rules([STATIC_PATTERN]),
                                          [{"id": "PDF-W79-11-1", "cards": ["W79-10"]}])
    driver.fail = OSError("not displayed")
    result = await collect_pattern_evidence(RANGE, STATIC_PATTERN, "크기",
                                            measurement=summarize_observation(RANGE, STRIPES, 8))
    assert result["status"] == "knowledge_unavailable" and not result["literature"]


@pytest.mark.parametrize("backend", ["openai", "gemini", "qwen_llama"])
async def test_one_scene_request_on_uniform_flash(backend, monkeypatch):
    calls = []
    payload = {"text": "두 단색 화면의 밝기가 다릅니다. 제공된 프레임에서는 반복 무늬를 식별할 수 없습니다.",
               "low_info": False, "confirmed_feature_ids": []}

    def reply(request):
        data = json.loads(request.content)
        calls.append(data)
        if backend == "openai":
            assert "confirmed_feature_ids" in data["text"]["format"]["schema"]["required"]
            assert "위험 유형과 측정 요약은 화면에서 확인한 사실이 아닙니다" in data["instructions"]
            return httpx2.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(payload)}]}]})
        return httpx2.Response(200, json={"candidates": [
            {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(payload)}]}}]})

    if backend == "openai":
        client = OpenAIResponses("sk-fixture", "gpt-4.1-mini", timeout=30, transport=httpx2.MockTransport(reply))
        observer = OpenAISceneDescriber(client)
    elif backend == "gemini":
        observer = GeminiSceneDescriber("fixture", "gemini-3.5-flash-lite", transport=httpx2.MockTransport(reply))
    else:
        observer = object.__new__(QwenLlamaSceneDescriber)

        async def qwen_reply(prompt, context, images, tokens):
            assert "단색 또는 거의 균일한 화면" in prompt and "confirmed_feature_ids" in prompt
            calls.append(context)
            return payload

        monkeypatch.setattr(observer, "_json", qwen_reply)
    images = []
    for level in (24, 215):
        ok, jpeg = cv2.imencode(".jpg", np.full((32, 32), level, dtype=np.uint8))
        assert ok
        images.append(jpeg.tobytes())
    result = await observer.observe_pattern(images, {"hazard_type": STATIC_PATTERN})
    assert len(calls) == 1
    assert result.confirmed_feature_ids == () and not result.low_info and "흰색 점" not in result.text
    legacy = SceneDescription(text=result.text, low_info=result.low_info, backend=backend, model="fixture")
    assert not scene_low_info(legacy, CONFIG.uncertainty_gate.VLM_LOW_INFO)


async def test_observation_reports_absent_frames_and_provider_failure(monkeypatch):
    calls = []

    async def keyframe(*_):
        return b"frame"

    async def fail(images, context):
        calls.append(images)
        raise VlmError("fixture unavailable")

    monkeypatch.setattr(scene, "keyframe_jpeg", keyframe)
    observer = SimpleNamespace(observe_pattern=fail)
    with pytest.raises(EvidenceError, match="시간 범위"):
        await scene.observe_pattern_scene(Path("mock.mp4"), RANGE, SimpleNamespace(keyframes_ms=[]),
                                          observer, CONFIG.vlm)
    assert not calls
    with pytest.raises(DescriberError, match="fixture unavailable"):
        await scene.observe_pattern_scene(Path("mock.mp4"), RANGE, SimpleNamespace(keyframes_ms=[100]),
                                          observer, CONFIG.vlm)
    assert len(calls) == 1
    assert set(SceneOutput.model_fields) == {"text", "low_info"}
