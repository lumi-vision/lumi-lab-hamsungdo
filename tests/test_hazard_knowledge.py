"""Type definitions and provenance are retrieved locally without model generation."""

import json

import pytest
from pydantic import ValidationError

from server.hazard_subtitles import knowledge
from server.hazard_subtitles.contracts import DescribedHazard, SubtitleResult, build_cues
from server.hazard_subtitles.service import LocalSubtitleService
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import MediaMetadata


def test_all_seven_types_have_definition_and_pinned_sources():
    data = knowledge.explain_types()
    assert data["scope"] == "type_meaning"
    assert len(data["explanations"]) == 7
    assert {item["risk_type"] for item in data["explanations"]} == {
        "휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "정적 공간 패턴",
    }
    for item in data["explanations"]:
        assert item["found"] and item["type_id"] and item["description"]
        assert item["scope"] == "type_meaning" and item["sources"]
        for source in item["sources"]:
            assert source["revision"] in source["url"] and source["section"]
    intersection = knowledge.load_graph().lookup("교집합")
    assert "휘도 플래시" in intersection.description and "빠른 장면 전환" in intersection.description


def test_unknown_empty_and_duplicate_types_are_explicit():
    data = knowledge.explain_types([" 적색 플래시 ", "적색 플래시", "없는 위험", ""])
    assert len(data["explanations"]) == 3
    assert data["explanations"][0]["found"]
    assert all(not item["found"] and item["description"] == "등록된 설명이 없습니다."
               for item in data["explanations"][1:])
    assert knowledge.explain_types([])["explanations"] == []


@pytest.mark.parametrize("damage", ["duplicate_node", "missing_target", "wrong_direction", "missing_source", "bad_scope", "bad_url"])
def test_invalid_graph_connections_and_scope_are_rejected(damage):
    data = json.loads(knowledge.DEFAULT_GRAPH_PATH.read_text(encoding="utf-8"))
    if damage == "duplicate_node":
        data["nodes"].append(data["nodes"][0])
    elif damage == "missing_target":
        data["edges"][0]["target"] = "missing"
    elif damage == "wrong_direction":
        data["edges"][0]["source"], data["edges"][0]["target"] = data["edges"][0]["target"], data["edges"][0]["source"]
    elif damage == "missing_source":
        data["edges"] = [edge for edge in data["edges"] if edge["relation"] != "SUPPORTED_BY"]
    elif damage == "bad_scope":
        data["scope"] = "interval_reason"
    elif damage == "bad_url":
        next(node for node in data["nodes"] if node["kind"] == "Source")["url"] = "javascript:alert(1)"
    with pytest.raises(ValidationError):
        knowledge.KnowledgeGraph.model_validate(data)


@pytest.mark.parametrize("contents", [None, "not-json", '{"schema_version":1}'])
def test_missing_or_damaged_graph_returns_unavailable_without_invention(tmp_path, contents):
    path = tmp_path / "graph.json"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    response = knowledge.explain_types(["적색 플래시"], path=path)
    assert response["knowledge_version"] is None
    item = response["explanations"][0]
    assert not item["found"] and item["sources"] == []
    assert "불러오지 못" in item["description"]


@pytest.mark.asyncio
async def test_cached_results_get_current_json_meanings_without_model_requests(tmp_path, monkeypatch):
    graph_path = tmp_path / "graph.json"
    graph_data = json.loads(knowledge.DEFAULT_GRAPH_PATH.read_text(encoding="utf-8"))
    graph_path.write_text(json.dumps(graph_data, ensure_ascii=False), encoding="utf-8")

    class NoModelCalls:
        async def describe(self, *args):
            pytest.fail("Type lookup must never generate a new scene description")

    video = tmp_path / "original.mp4"
    video.write_bytes(b"cached-original-identity")
    identity = identify_media(video)
    service = LocalSubtitleService(Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,)),
                                   captioner=NoModelCalls(), free_project_confirmed=True)
    service.rag.graph_path = graph_path
    metadata = MediaMetadata(duration_ms=6000, width=160, height=90, fps=30)
    event = DescribedHazard(start_ms=4000, end_ms=5000, risk_types=["적색 플래시"],
                           warning_start_ms=1000, representative_ms=4500, event_id="e1", description="장면 설명")
    result = SubtitleResult(media_id=identity.media_id, model=service.model, duration_ms=6000,
                            metadata=metadata, events=[event], subtitles=build_cues([event]))
    job_id = "a" * 64
    service._write("INSERT INTO jobs VALUES (?, ?, ?, 'completed', 'completed', 100, NULL, ?)",
                   (job_id, identity.media_id, str(video), result.model_dump_json()))
    try:
        first = service.result(job_id)
        assert first["hazard_explanations"][0]["risk_type"] == "적색 플래시"
        assert first["events"] == result.model_dump()["events"]
        assert first["subtitles"] == result.model_dump()["subtitles"]
        graph_data["knowledge_version"] = "edited-v2"
        next(node for node in graph_data["nodes"] if node["id"] == "definition:red_flash")["text"] = "수정한 유형 설명"
        graph_path.write_text(json.dumps(graph_data, ensure_ascii=False), encoding="utf-8")
        second = service.result(job_id)
        assert second["hazard_knowledge_version"] == "edited-v2"
        assert second["hazard_explanations"][0]["description"] == "수정한 유형 설명"
        assert service.capabilities()["daily_requests_used"] == 0
    finally:
        await service.close()
