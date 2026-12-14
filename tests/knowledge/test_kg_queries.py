"""K-4 지식그래프 질의(명세 13 §3): KnowledgeGraph 인터페이스, json 백엔드, 답변 문구.

실제 Neo4j·OpenAI는 부르지 않는다. 스냅샷(knowledge/sources/kg_snapshot.json)과 그 사본을 고친 것으로만 확인한다.
- 질의 3개(kg_trace, kg_compare_versions, kg_get_sources)와 엔진·유형 조회는 인터페이스 뒤에 있고 json으로 동작한다.
- 답변 문구: role(근거/참고/대조), provenance(표준 값 그대로/해석·적용/LUMI가 정한 값), op(초과/이상/미만/이하).
- 값은 분석한 엔진 버전의 값이다. 규칙 단위 참고(FLA-2, W05-2)는 기준의 근거처럼 말하지 않는다.
"""

import copy
import json
from types import SimpleNamespace

import pytest

from knowledge.graph import wording
from knowledge.graph.build import PHRASE_LIMIT
from knowledge.graph.graph import (
    BACKEND_ENV, JsonKnowledgeGraph, KGBackendError, KGQueryError, KnowledgeGraph, load_knowledge_graph,
    snapshot_path,
)
from shared.config import PROJECT_ROOT

COMMIT_10 = "8f70d413b7cece00bf310158c836dff6dc46359f"
A1_ENGINE = "lumi-lab-rockrovks/vdcorefs"


@pytest.fixture(scope="module")
def snapshot():
    return json.loads(snapshot_path().read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def kg(snapshot):
    return JsonKnowledgeGraph(snapshot)


def edited(snapshot, node_id, **props):
    """스냅샷 사본에서 노드 속성 하나를 바꾼 그래프(버전별 값이 다를 때를 흉내 낸다)."""
    data = copy.deepcopy(snapshot)
    node = next(n for n in data["nodes"] if n["id"] == node_id)
    node["props"].update(props)
    return JsonKnowledgeGraph(data)


# --- 백엔드 ------------------------------------------------------------------------------------------------------

def test_service_backend_defaults_to_neo4j(monkeypatch, runtime_loader):
    from knowledge.graph.neo4j_backend import Neo4jKnowledgeGraph
    monkeypatch.delenv(BACKEND_ENV, raising=False)
    load_knowledge_graph.cache_clear()
    graph = load_knowledge_graph()
    assert isinstance(graph, Neo4jKnowledgeGraph) and isinstance(graph, KnowledgeGraph)
    assert load_knowledge_graph() is graph                         # 한 번 읽으면 다시 읽지 않는다
    # neo4j 백엔드(K-5)는 tests/test_kg_neo4j.py에서 가짜 드라이버로 확인한다
    for name in ("json", "cypher"):
        monkeypatch.setenv(BACKEND_ENV, name)
        with pytest.raises(KGBackendError, match="neo4j"):
            load_knowledge_graph().engines()
        with pytest.raises(KGBackendError, match="neo4j"):
            load_knowledge_graph(name)
    assert snapshot_path() == PROJECT_ROOT / "knowledge/sources/kg_snapshot.json"


def test_interface_has_no_raw_query():
    # 고정 질의만 있다. 원시 Cypher·임의 질의를 받는 메서드는 없다.
    public = {name for name in dir(KnowledgeGraph) if not name.startswith("_")}
    assert public == {"engines", "kg_trace", "kg_compare_versions", "kg_get_sources", "kg_risk_reasons",
                      "engine_hazard_types", "resolve_engine"}


# --- 엔진·유형 ------------------------------------------------------------------------------------------------------

def test_engine_types_come_from_the_graph(kg):
    engines = {item["name"]: item for item in kg.engines()}
    assert list(engines) == ["lumi-1.0", "lumi-1.1"]
    assert kg.engine_hazard_types("lumi-1.0") == ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장",
                                                  "적색 연장", "정적 공간 패턴"]
    assert kg.engine_hazard_types("lumi-1.1") == kg.engine_hazard_types("lumi-1.0") + ["동적 공간 패턴"]
    assert engines["lumi-1.0"]["label"] == "루미 1.0" and engines["lumi-1.0"]["aliases"] == [A1_ENGINE]
    with pytest.raises(KGQueryError, match="엔진 버전"):
        kg.engine_hazard_types("lumi-1.2")


def test_engine_is_resolved_by_name_or_by_alias_at_the_same_commit(kg):
    assert kg.resolve_engine("lumi-1.1", "d7b1e87") == "lumi-1.1"
    assert kg.resolve_engine(A1_ENGINE, COMMIT_10) == "lumi-1.0"       # 루트 A1 내장 엔진 = 루미 1.0 같은 커밋
    assert kg.resolve_engine(A1_ENGINE, "0000000") is None             # 다른 커밋이면 그 버전으로 보지 않는다
    assert kg.resolve_engine("cnn-8class", "x") is None


# --- kg_trace ----------------------------------------------------------------------------------------------------

def test_trace_follows_type_rule_criteria_values_claims_and_assumptions(kg):
    trace = kg.kg_trace("정적 공간 패턴", "lumi-1.1")
    assert trace["checked"] and trace["engine_label"] == "루미 1.1" and trace["display"] == ["공간 패턴"]
    [rule] = trace["rules"]
    assert rule["id"] == "O07" and rule["part_of"] is None
    ids = [c["id"] for c in rule["criteria"]]
    assert ids[:2] == ["O07.area", "O07.pairs"] and "O07.cpd" in ids
    area = rule["criteria"][0]["parameters"][0]
    assert {k: area[k] for k in ("name", "label", "op", "value", "unit", "provenance", "metrics")} == {
        "name": "pattern_area_min", "label": "무늬 면적", "op": ">", "value": 0.4, "unit": "화면 비율",
        "provenance": "standard_as_is", "metrics": ["pattern_area"]}
    assert area["code"]["file"] and area["code"]["line"]
    cpd = next(c for c in rule["criteria"] if c["id"] == "O07.cpd")
    assert [(c["id"], c["role"]) for c in cpd["claims"]] == [("F25-1", "reference"), ("HAR-2", "reference"),
                                                              ("W79-1", "reference")]
    assert [(c["id"], c["role"]) for c in rule["rule_references"]] == [("F25-10", "reference"),
                                                                         ("W05-2", "reference")]
    assert rule["rule_references"][0]["note"]
    assert {a["name"] for a in trace["assumptions"]} == {"display_peak_luminance", "viewing_geometry"}
    assert trace["metrics"]["pattern_area"].startswith("무늬 면적 비율")


def test_trace_of_a_type_the_version_does_not_check_is_empty(kg):
    trace = kg.kg_trace("동적 공간 패턴", "lumi-1.0")
    assert trace["checked"] is False and trace["rules"] == [] and trace["assumptions"] == []
    with pytest.raises(KGQueryError, match="위험 유형"):
        kg.kg_trace("휘도 반전", "lumi-1.1")


def test_trace_of_the_intersection_walks_its_parts_and_shows_both_names(kg):
    for engine in ("lumi-1.0", "lumi-1.1"):
        trace = kg.kg_trace("교집합", engine)
        assert trace["display"] == ["휘도 플래시", "빠른 장면 전환"]    # hazard_display.json 순서 그대로
        assert [(r["id"], r["part_of"]) for r in trace["rules"]] == [("O02", None), ("O01", "O02"), ("O03", "O02")]
    assert kg.kg_trace("휘도 플래시", "lumi-1.1")["display"] == ["휘도 플래시"]


def test_flash_metrics_are_narrowed_per_criterion(kg):
    # 휘도·적색 플래시는 같은 파라미터를 쓰지만 측정 열은 각자의 것만 비교한다.
    lum = {c["id"]: c for r in kg.kg_trace("휘도 플래시", "lumi-1.1")["rules"] for c in r["criteria"]}
    red = {c["id"]: c for r in kg.kg_trace("적색 플래시", "lumi-1.1")["rules"] for c in r["criteria"]}
    assert lum["O01.area"]["parameters"][0]["metrics"] == ["lum_step_area"]
    assert red["O04.area"]["parameters"][0]["metrics"] == ["red_step_area"]


# --- kg_compare_versions -----------------------------------------------------------------------------------------

def test_compare_versions_lists_types_only_in_one_version(kg):
    result = kg.kg_compare_versions("동적 공간 패턴", "lumi-1.0", "lumi-1.1")
    assert result["checked"] == {"lumi-1.0": False, "lumi-1.1": True}
    assert result["only_in"] == {"lumi-1.0": [], "lumi-1.1": ["동적 공간 패턴"]}
    assert result["changed"] == []                                     # 한쪽에 없는 기준은 값 변경이 아니다
    rows = [row for c in result["criteria"] for row in c["parameters"]]
    assert all(row["lumi-1.0"] is None and row["same"] is None for row in rows)
    assert "dynamic_pattern_area_min = 0.25" in result["engine_diff"]["pse_added"]
    same = kg.kg_compare_versions("정적 공간 패턴", "lumi-1.0", "lumi-1.1")
    assert same["changed"] == [] and all(row["same"] for c in same["criteria"] for row in c["parameters"])


def test_compare_versions_reports_changed_values(snapshot):
    graph = edited(snapshot, "parameter:lumi-1.1:pattern_area_min", value=0.5)
    result = graph.kg_compare_versions("정적 공간 패턴", "lumi-1.0", "lumi-1.1")
    assert result["changed"] == ["pattern_area_min"]
    row = next(r for c in result["criteria"] for r in c["parameters"] if r["name"] == "pattern_area_min")
    assert (row["lumi-1.0"], row["lumi-1.1"], row["op"]) == (0.4, 0.5, ">")


# --- kg_get_sources ----------------------------------------------------------------------------------------------

def test_sources_of_a_criterion_rule_and_claim(kg):
    criterion = kg.kg_get_sources("O07.cpd")
    assert criterion["kind"] == "criterion" and criterion["rule"] == "O07"
    assert [(c["id"], c["role"]) for c in criterion["claims"]] == [("F25-1", "reference"), ("HAR-2", "reference"),
                                                              ("W79-1", "reference")]
    assert kg.kg_get_sources("criterion:O07.cpd") == criterion
    rule = kg.kg_get_sources("O03")
    assert rule["kind"] == "rule" and [(c["id"], c["role"]) for c in rule["claims"]] == [("FLA-2", "reference")]
    claim = kg.kg_get_sources("ITU-4")["claims"][0]
    assert claim["passages"] and claim["url"]
    for passage in claim["passages"]:   # 위치 정보만: 쪽, 절, 짧은 시작 문구(본문 없음)
        assert set(passage) == {"document", "document_title", "url", "pdf_page", "printed_page", "section", "start"}
        assert len(passage["start"]) <= PHRASE_LIMIT
    with pytest.raises(KGQueryError, match="기준·규칙·근거 카드"):
        kg.kg_get_sources("O99")
    # 12-10 W79 제외 해제: 카드와 구절 위치가 그래프에 있다(PDF 쪽 = 인쇄 쪽)
    w79 = kg.kg_get_sources("W79-2")["claims"][0]
    assert [(p["document"], p["pdf_page"], p["printed_page"], p["section"]) for p in w79["passages"]] == [
        ("W79", 23, "23", "Summary")]
    # 해석 주의 카드(F05-1)는 어느 기준에도 잇지 않았지만 카드·구절 조회는 된다
    f05 = kg.kg_get_sources("F05-1")["claims"][0]
    assert [p["pdf_page"] for p in f05["passages"]] == [2, 3, 4]


# --- 답변 문구 ----------------------------------------------------------------------------------------------------

def test_wording_keeps_op_provenance_and_role(kg):
    lines = wording.criteria_text(kg, "정적 공간 패턴", "lumi-1.1")
    assert lines[0] == "[루미 1.1 값]"
    assert "- 무늬가 차지하는 면적: 무늬 면적 40% 초과 (표준 값 그대로) · 근거 ITU-4, 참고 W79-2" in lines
    assert "- 밝고 어두운 줄의 쌍 수: 명암 쌍 수 6쌍 이상 (표준 값 그대로) · 근거 ITU-4" in lines
    cpd = next(line for line in lines if "공간 주파수 하한" in line)
    assert cpd.endswith("공간 주파수 하한 1 cpd 이상, 공간 주파수 상한 10 cpd 이하 (LUMI가 정한 값) · 참고 F25-1·HAR-2·W79-1")
    contrast = next(line for line in lines if "마이컬슨" in line)
    assert "어두운 쪽 휘도 160 cd/m² 미만 (표준 값 그대로)" in contrast
    assert "밝은 화면의 마이컬슨 대비 1/17(약 0.0588) 초과 (표준을 LUMI가 해석·적용)" in contrast
    scene = wording.criteria_text(kg, "빠른 장면 전환", "lumi-1.1")
    assert any("함께 바뀐 화면 면적 80% 이상 (LUMI가 정한 값) · 대조(표준과 다른 점) ITU-7·JOR-4" in line
               for line in scene)
    assert any("한 전이로 보는 최대 시간 66.8 ms 이하 (표준을 LUMI가 해석·적용) · 참고 JOR-1" in line for line in scene)


@pytest.mark.parametrize("hazard, card", [("빠른 장면 전환", "FLA-2"), ("정적 공간 패턴", "W05-2"),
                                          ("정적 공간 패턴", "F25-10")])
def test_rule_level_references_are_never_called_the_basis(kg, hazard, card):
    lines = wording.criteria_text(kg, hazard)
    head = "- 규칙 배경 참고(기준값의 근거 아님) · "
    assert any(line.startswith(head) and card in line[len(head):].split("·") for line in lines)
    assert not any(card in line and "근거 " + card in line for line in lines)
    roles = wording.card_roles(kg, hazard)
    assert roles[card] == ["규칙 배경 참고(기준값의 근거 아님)"]          # 규칙 ID 없이(K-4 보완)
    assert wording.role_tags(kg, [hazard])[card] == ["규칙 배경 참고(기준값의 근거 아님)"]


def test_values_follow_the_analysed_engine_version(snapshot):
    graph = edited(snapshot, "parameter:lumi-1.0:pattern_area_min", value=0.3)
    assert "- 무늬가 차지하는 면적: 무늬 면적 30% 초과 (표준 값 그대로) · 근거 ITU-4, 참고 W79-2" in \
        wording.criteria_text(graph, "정적 공간 패턴", "lumi-1.0")
    assert "- 무늬가 차지하는 면적: 무늬 면적 40% 초과 (표준 값 그대로) · 근거 ITU-4, 참고 W79-2" in \
        wording.criteria_text(graph, "정적 공간 패턴", "lumi-1.1")
    blocks = wording.criteria_blocks(graph, "정적 공간 패턴")            # 버전을 모르면 버전별로 따로
    assert [b["label"] for b in blocks] == ["루미 1.0", "루미 1.1"]


def test_without_an_engine_equal_values_are_written_once(kg):
    assert [b["label"] for b in wording.criteria_blocks(kg, "정적 공간 패턴")] == ["루미 1.0·1.1 공통"]
    # 1.0이 검사하지 않는 유형은 1.0 구간이어도 검사하는 버전(1.1)의 값으로만 설명한다
    assert wording.criteria_text(kg, "동적 공간 패턴", "lumi-1.0")[0] == "[루미 1.1 값]"


def test_measured_values_are_compared_with_the_same_version_criteria(kg):
    trace = kg.kg_trace("정적 공간 패턴", "lumi-1.1")
    frames = {"pattern_area": [0.4, 0.5, None], "pattern_pairs": [7, 5, None], "pattern_cpd": [3.0, 12.0, None]}
    lines = wording.measured_lines(trace, frames)
    assert lines[0] == ("측정 비교 · 무늬 면적 비율: 구간 2프레임의 측정 범위 40%–50%, "
                        "기준(무늬 면적 40% 초과)을 만족한 프레임 1개.")         # 40%는 「초과」가 아니다
    assert "측정 비교 · 명암 쌍 수: 구간 2프레임의 측정 범위 5쌍–7쌍, 기준(명암 쌍 수 6쌍 이상)을 만족한 프레임 1개." in lines
    assert any("공간 주파수 상한 10 cpd 이하)을 만족한 프레임 1개" in line for line in lines)
    assert lines[-1] == wording.MEASURED_NOTE
    assert wording.measured_lines(trace, {"pattern_area": [None]}) == []
    flash = kg.kg_trace("휘도 플래시", "lumi-1.0")
    lines = wording.measured_lines(flash, {"lum_step_area": [0.2, 0.3], "red_step_area": [0.9]})
    assert lines[0].startswith("측정 비교 · 프레임별 휘도 전이 면적 비율: 구간 2프레임")
    assert not any("적색" in line for line in lines)                    # 휘도 구간에 적색 측정을 섞지 않는다
    summary = wording.summary_lines(trace, SimpleNamespace(area_pct=40.0, pairs=6, cpd=3.21))
    assert summary[0] == "측정 비교 · 무늬 면적 비율 구간 중앙값 40%: 기준(무늬 면적 40% 초과) 만족하지 않음."
    assert summary[1] == "측정 비교 · 명암 쌍 수 구간 중앙값 6쌍: 기준(명암 쌍 수 6쌍 이상) 만족."
