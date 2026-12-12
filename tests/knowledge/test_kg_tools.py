"""명세 13 K-6: 공개 지식그래프 Tool(kg_trace · kg_compare_versions · kg_get_sources).

- /mcp와 /mcp/public 둘 다 같은 Tool로 등록된다. 고정 질의·읽기 전용이고 원시 Cypher Tool은 없다.
- 결과에 출처 유형(provenance)과 근거 카드 역할(role), 확정 근거 카드가 있는 위험 이유(risk_reasons)가 있다.
- json 백엔드와 neo4j 백엔드(가짜 드라이버로 동기화한 그래프)가 같은 Tool 결과를 낸다.
- 공개 응답 규칙: decision_authority·engine_version·notice.
"""
import itertools

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from apps.mcp_server.kg_tools import KG_TOOLS, kg_compare_result, kg_sources_result, kg_trace_result
from knowledge.graph.neo4j_backend import Neo4jKnowledgeGraph
from apps.mcp_server.main import create_servers
from apps.mcp_server.public import NOTICE
from shared.config import Settings
from test_kg_neo4j import kg_json, query_inputs, snapshot, synced  # noqa: F401  (픽스처·도우미)


def servers(tmp_path):
    return create_servers(Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,), model_version=""))


async def call(server, name, arguments):
    return (await server.call_tool(name, arguments)).structured_content


async def test_kg_tools_are_on_both_endpoints_and_read_only(tmp_path):
    internal, public = servers(tmp_path)
    for server in (internal, public):
        names = {tool.name for tool in await server.list_tools()}
        assert set(KG_TOOLS) <= names
        assert not {name for name in names if "cypher" in name.lower() or name.startswith("kg_sync")}
    tools = {tool.name: tool for tool in await public.list_tools()}
    assert set(tools["kg_trace"].input_schema["properties"]) == {"hazard_type", "engine"}
    assert set(tools["kg_compare_versions"].input_schema["properties"]) == {"hazard_type", "a", "b"}
    assert set(tools["kg_get_sources"].input_schema["properties"]) == {"item_id"}


async def test_trace_has_provenance_roles_and_confirmed_risk_reasons(tmp_path, kg_json):
    internal, public = servers(tmp_path)
    shown = await call(public, "kg_trace", {"hazard_type": "정적 공간 패턴", "engine": "lumi-1.1"})
    assert shown == await call(internal, "kg_trace", {"hazard_type": "정적 공간 패턴", "engine": "lumi-1.1"})
    criteria = [criterion for rule in shown["rules"] for criterion in rule["criteria"]]
    parameters = [parameter for criterion in criteria for parameter in criterion["parameters"]]
    assert parameters and all(parameter["provenance"] in {"standard_as_is", "standard_interpreted", "lumi_design"}
                              for parameter in parameters)
    assert any(claim["role"] for criterion in criteria for claim in criterion["claims"])
    # 위험 이유: 확정 근거 카드가 있는 것만, 카드마다 역할이 있다(RR-O07-4는 W79-7 근거).
    reasons = shown["risk_reasons"]
    assert [reason["id"] for reason in reasons] == [r["id"] for r in kg_json.kg_risk_reasons("정적 공간 패턴")
                                                    if r["claims"]]
    assert all(reason["claims"] and all(claim["role"] for claim in reason["claims"]) for reason in reasons)
    rr4 = next(reason for reason in reasons if reason["id"] == "RR-O07-4")
    assert "W79-7" in {claim["id"] for claim in rr4["claims"]}
    # 구절은 위치 정보만 있다(원문 본문 없음).
    passages = [p for reason in reasons for claim in reason["claims"] for p in claim.get("passages", [])]
    assert passages and all(set(p) <= {"document", "document_title", "url", "pdf_page", "printed_page", "section",
                                       "start", "end"} for p in passages)
    # 공개 응답 규칙
    commit = next(item["commit"] for item in kg_json.engines() if item["name"] == "lumi-1.1")
    assert shown["decision_authority"] == "lumi-1.1" and shown["engine_version"] == f"lumi-1.1@{commit}"
    assert shown["notice"] == NOTICE


async def test_type_without_confirmed_reasons_has_none(tmp_path):
    _, public = servers(tmp_path)
    shown = await call(public, "kg_trace", {"hazard_type": "휘도 플래시", "engine": "lumi-1.0"})
    assert shown["risk_reasons"] == [] and shown["checked"] is True


async def test_compare_and_sources_and_errors(tmp_path):
    _, public = servers(tmp_path)
    compared = await call(public, "kg_compare_versions", {"hazard_type": "정적 공간 패턴", "a": "lumi-1.0",
                                                          "b": "lumi-1.1"})
    assert compared["only_in"]["lumi-1.1"] == ["동적 공간 패턴"]
    assert all("provenance" in parameter for criterion in compared["criteria"] for parameter in criterion["parameters"])
    assert set(compared["engine_version"]) == {"lumi-1.0", "lumi-1.1"} and compared["notice"] == NOTICE
    sources = await call(public, "kg_get_sources", {"item_id": "W79-7"})
    assert sources["claims"][0]["id"] == "W79-7" and sources["notice"] == NOTICE
    for name, arguments in [("kg_trace", {"hazard_type": "없는 유형", "engine": "lumi-1.1"}),
                            ("kg_trace", {"hazard_type": "정적 공간 패턴", "engine": "lumi-9.9"}),
                            ("kg_get_sources", {"item_id": "MATCH (n) DETACH DELETE n"})]:
        with pytest.raises(ToolError):
            await public.call_tool(name, arguments)


def test_json_and_neo4j_backends_give_the_same_tool_results(snapshot, kg_json, synced):
    kg = Neo4jKnowledgeGraph(synced, "neo4j")
    hazards, engines, items = query_inputs(snapshot)
    for hazard, engine in itertools.product(hazards, engines):
        assert kg_trace_result(kg, hazard, engine) == kg_trace_result(kg_json, hazard, engine), (hazard, engine)
    for hazard in hazards:
        for a, b in itertools.permutations(engines, 2):
            assert kg_compare_result(kg, hazard, a, b) == kg_compare_result(kg_json, hazard, a, b), (hazard, a)
    for item in items:
        assert kg_sources_result(kg, item) == kg_sources_result(kg_json, item), item
    assert {mode for _, _, mode in synced.statements} == {"READ"}                # 읽기 세션만
