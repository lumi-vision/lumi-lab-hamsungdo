"""K-5 지식그래프 Neo4j(명세 13 §3, K02·K05): scripts/knowledge/kg_sync.py 동기화와 neo4j 백엔드.

자동 테스트는 실제 Neo4j에 접속하지 않는다. 가짜 드라이버(FakeDriver)가 메모리 그래프로 이 저장소의 고정 Cypher를
흉내 낸다(문장 첫 줄의 "// kg_sync:…", "// kg:…" 표시로 종류를 알고, 라벨·관계 이름은 문장에서 읽는다).
- K05: 두 번 동기화해도 노드·관계 수가 같고 스냅샷과 같다. Passage에는 위치 정보만 있다. 미리보기 노드도 지운다.
- 비교·삭제는 LUMI 표시(kg: 'lumi')가 있는 노드·관계만 한다. 표시가 없는 것은 남는다. 쓰기 전에 EXPLAIN으로 점검한다.
- K02: 동기화한 그래프에서 json 백엔드와 neo4j 백엔드의 질의 결과가 같다(관계를 거꾸로 돌려줘도 같다).
- 접속 정보는 루트 .env에서만 읽고, 비밀번호는 출력·로그·문장에 나오지 않는다.

실제 AuraDB 확인(K02·K05 실물)은 LUMI_NEO4J_LIVE_TESTS=1일 때만 돈다. 읽기만 한다(동기화는 scripts/knowledge/kg_sync.py를
사람이 직접 실행한다). 접속 정보가 없거나 연결할 수 없으면(AuraDB Free 일시 정지 등) 건너뛴다.
"""

from __future__ import annotations

import copy
import itertools
import json
import logging
import os
import re
import sys
from collections import Counter

import pytest

from knowledge.graph import neo4j_backend
from knowledge.graph.build import build_snapshot, load_mapping
from knowledge.graph.graph import (
    BACKEND_ENV, JsonKnowledgeGraph, KGBackendError, KGQueryError, load_knowledge_graph, snapshot_path,
)
from knowledge.graph.neo4j_backend import (
    ENGINE_TYPES, MAX_DEPTH, READ_QUERIES, SOURCE_TYPES, TRACE_TYPES, Neo4jKnowledgeGraph, Neo4jSettings,
)
from shared.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "scripts" / "knowledge"))
import kg_sync  # noqa: E402

PASSWORD = "pw-never-shown-4821"
LIVE_ENV = "LUMI_NEO4J_LIVE_TESTS"


# --- 가짜 드라이버 -------------------------------------------------------------------------------------------------

class ConstraintError(Exception):
    pass


class FakeRecord:
    def __init__(self, data):
        self._data = data

    def data(self):
        return copy.deepcopy(self._data)


class FakeSession:
    def __init__(self, driver, mode):
        self.driver, self.mode = driver, mode

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, statement, parameters=None):
        self.driver.statements.append((statement, copy.deepcopy(parameters or {}), self.mode))
        return [FakeRecord(row) for row in self.driver.execute(statement, parameters or {})]


class FakeDriver:
    """메모리 그래프. 노드·관계는 내부 번호로 둔다(같은 id 속성의 노드가 둘일 수 있다: 미리보기·다른 사람 노드 등).

    LUMI 표시(kg: 'lumi')는 실제 Cypher처럼 다룬다: 동기화 문장은 표시가 있는 노드·관계만 비교·삭제하고,
    백엔드 질의는 표시가 있는 노드·관계만 따라간다. EXPLAIN 문장은 실행하지 않고 기록만 한다.
    """

    def __init__(self, reverse=True):
        self.nodes: dict[int, dict] = {}
        self.rels: dict[int, dict] = {}
        self.constraints: dict[str, str] = {}
        self.statements: list[tuple[str, dict, str | None]] = []
        self.explained: list[str] = []
        self.reverse = reverse          # 결과 순서를 거꾸로 돌려준다(Neo4j는 순서를 보장하지 않는다)
        self.closed = False
        self.fail: Exception | None = None
        self.explain_error: Exception | None = None
        self._ids = itertools.count(1)

    # 드라이버 API ------------------------------------------------------------------------------------------------
    def session(self, database=None, default_access_mode=None):
        assert database
        if self.fail:
            raise self.fail
        return FakeSession(self, default_access_mode)

    def verify_connectivity(self):
        if self.fail:
            raise self.fail

    def close(self):
        self.closed = True

    # 메모리 그래프 ------------------------------------------------------------------------------------------------
    def add_node(self, labels, props):
        key = next(self._ids)
        self.nodes[key] = {"labels": set(labels), "props": dict(props)}
        return key

    def add_rel(self, kind, start, end, props):
        key = next(self._ids)
        self.rels[key] = {"type": kind, "start": start, "end": end, "props": dict(props)}
        return key

    def detach_delete(self, keys):
        keys = set(keys)
        for rel_key in [k for k, rel in self.rels.items() if rel["start"] in keys or rel["end"] in keys]:
            del self.rels[rel_key]
        for key in keys:
            del self.nodes[key]
        return len(keys)

    def kg_node(self, node_id):
        found = [k for k, n in self.nodes.items() if "KG" in n["labels"] and lumi(n) and n["props"].get("id") == node_id]
        return found[0] if found else None

    def _order(self, items):
        items = list(items)
        return items[::-1] if self.reverse else items

    def counts(self):
        return (Counter(sorted(n["labels"] - {"KG"})[0] for n in self.nodes.values()),
                Counter(rel["type"] for rel in self.rels.values()))

    # 고정 Cypher 흉내 --------------------------------------------------------------------------------------------
    def execute(self, statement, params):
        if statement.startswith("EXPLAIN "):
            if self.explain_error:
                raise self.explain_error
            self.explained.append(statement[len("EXPLAIN "):])
            return []
        tag = re.match(r"// (\S+)\n", statement).group(1)
        handler = getattr(self, "q_" + tag.replace(":", "_"), None)
        assert handler, f"가짜 드라이버가 모르는 문장: {tag}"
        for needed in MARKED.get(tag, ()):   # 이 흉내가 기대는 LUMI 표시 조건이 실제 문장에 있어야 한다
            assert needed in statement, (tag, needed)
        return handler(statement, params)

    def _stale(self, ids):
        return [k for k, n in self.nodes.items() if lumi(n) and n["props"].get("id") not in ids]

    def q_kg_sync_delete_preview(self, statement, params):
        return [{"count": self.detach_delete(k for k, n in self.nodes.items() if n["props"].get("preview") is True)}]

    def q_kg_sync_stale_nodes(self, statement, params):
        counts = Counter((sorted(self.nodes[k]["labels"] - {"KG"}) or ["-"])[0] for k in self._stale(params["ids"]))
        return [{"label": label, "count": counts[label]} for label in sorted(counts)]

    def q_kg_sync_delete_stale_nodes(self, statement, params):
        return [{"count": self.detach_delete(self._stale(params["ids"]))}]

    def q_kg_sync_delete_relabeled(self, statement, params):
        wrong = [k for row in params["rows"] for k, n in self.nodes.items()
                 if "KG" in n["labels"] and lumi(n) and n["props"].get("id") == row["id"]
                 and not (row["label"] in n["labels"] and len(n["labels"]) == 2)]
        return [{"count": self.detach_delete(set(wrong))}]

    def q_kg_sync_constraint(self, statement, params):
        name, label = re.search(r"CREATE CONSTRAINT (\w+) IF NOT EXISTS FOR \(n:(\w+)\) REQUIRE n\.id IS UNIQUE",
                                statement).groups()
        ids = [n["props"].get("id") for n in self.nodes.values() if label in n["labels"]]
        if len(ids) != len(set(ids)):
            raise ConstraintError(f"{label}.id가 겹쳐 제약을 만들 수 없음")
        self.constraints[name] = label
        return []

    def q_kg_sync_merge_nodes(self, statement, params):
        label = re.search(r"MERGE \(n:KG:(\w+) \{id: row\.id, kg: 'lumi'\}\)", statement).group(1)
        for row in params["rows"]:
            found = [k for k, n in self.nodes.items()
                     if {"KG", label} <= n["labels"] and lumi(n) and n["props"].get("id") == row["id"]]
            if not found:
                for constrained in self.constraints.values():
                    if constrained in {"KG", label} and any(constrained in n["labels"] and n["props"].get("id") == row["id"]
                                                            for n in self.nodes.values()):
                        raise ConstraintError(f"{constrained}.id 고유 제약 위반: {row['id']}")
                found = [self.add_node({"KG", label}, {})]
            for key in found:
                self.nodes[key]["props"] = {**copy.deepcopy(row["props"]), "id": row["id"], "kg": "lumi"}
        return [{"count": len(params["rows"])}]

    def q_kg_sync_dedupe_edges(self, statement, params):
        groups: dict[str, list[int]] = {}
        for key, rel in self.rels.items():
            if lumi(rel) and rel["props"].get("key") is not None:
                groups.setdefault(rel["props"]["key"], []).append(key)
        extra = [key for keys in groups.values() for key in keys[1:]]
        for key in extra:
            del self.rels[key]
        return [{"count": len(extra)}]

    def q_kg_sync_delete_stale_edges(self, statement, params):
        stale = [k for k, rel in self.rels.items() if lumi(rel) and rel["props"].get("key") not in params["keys"]]
        for key in stale:
            del self.rels[key]
        return [{"count": len(stale)}]

    def q_kg_sync_merge_edges(self, statement, params):
        kind = re.search(r"MERGE \(a\)-\[r:`(\w+)` \{key: row\.key, kg: 'lumi'\}\]->\(b\)", statement).group(1)
        count = 0
        for row in params["rows"]:
            start, end = self.kg_node(row["source"]), self.kg_node(row["target"])
            if start is None or end is None:
                continue
            found = [k for k, rel in self.rels.items() if rel["type"] == kind and rel["start"] == start
                     and rel["end"] == end and lumi(rel) and rel["props"].get("key") == row["key"]]
            for key in found or [self.add_rel(kind, start, end, {})]:
                self.rels[key]["props"] = {**copy.deepcopy(row["props"]), "key": row["key"], "seq": row["seq"],
                                           "kg": "lumi"}
                count += 1
        return [{"count": count}]

    def q_kg_sync_read_nodes(self, statement, params):
        return [{"id": n["props"].get("id"), "kg_label": "KG" in n["labels"], "labels": sorted(n["labels"] - {"KG"}),
                 "props": n["props"]} for n in self._order(self.nodes.values()) if lumi(n)]

    def q_kg_sync_read_edges(self, statement, params):
        return [{"source": self.nodes[rel["start"]]["props"].get("id"), "type": rel["type"],
                 "target": self.nodes[rel["end"]]["props"].get("id"), "props": rel["props"]}
                for rel in self._order(self.rels.values()) if lumi(rel)]

    def q_kg_sync_unmarked_nodes(self, statement, params):
        return [{"count": sum(1 for n in self.nodes.values() if not lumi(n))}]

    def q_kg_sync_unmarked_edges(self, statement, params):
        return [{"count": sum(1 for rel in self.rels.values() if not lumi(rel))}]

    def _subgraph(self, statement, starts):
        types_text, depth = re.search(r"MATCH p = \(start\)-\[:([`A-Z_|]+)\*0\.\.(\d+)\]->", statement).groups()
        types = set(types_text.replace("`", "").split("|"))
        usable = [rel for rel in self.rels.values() if rel["type"] in types and lumi(rel)]
        starts = [k for k in starts if lumi(self.nodes[k])]
        reached, frontier = set(starts), set(starts)
        for _ in range(int(depth)):
            frontier = {rel["end"] for rel in usable if rel["start"] in frontier
                        and {"KG"} <= self.nodes[rel["end"]]["labels"] and lumi(self.nodes[rel["end"]])} - reached
            reached |= frontier
        rows = []
        for key in self._order(sorted(reached)):
            node = self.nodes[key]
            out = [{"type": rel["type"], "target": self.nodes[rel["end"]]["props"]["id"], "props": rel["props"]}
                   for rel in self._order(usable) if rel["start"] == key and rel["end"] in reached]
            rows.append({"id": node["props"]["id"], "labels": sorted(node["labels"] - {"KG"}), "props": node["props"],
                         "out": out})
        return rows

    def q_kg_engines(self, statement, params):
        return self._subgraph(statement, [k for k, n in self.nodes.items() if {"KG", "EngineVersion"} <= n["labels"]])

    def q_kg_definitions(self, statement, params):
        return self._subgraph(statement, [k for k, n in self.nodes.items() if "KG" in n["labels"]
                                          and {"KnowledgeSet", "HazardType"} & n["labels"]])

    def q_kg_research(self, statement, params):
        return self._subgraph(statement, [k for k, n in self.nodes.items() if "KG" in n["labels"]
                                          and {"KnowledgeSet", "Rule", "Claim"} & n["labels"]])

    def q_kg_hazard(self, statement, params):
        return self._subgraph(statement, [k for k, n in self.nodes.items() if {"KG", "HazardType"} <= n["labels"]
                                          and n["props"].get("label") == params["hazard"]])

    def q_kg_sources(self, statement, params):
        return self._subgraph(statement, [k for k, n in self.nodes.items()
                                          if "KG" in n["labels"] and n["props"].get("id") in params["ids"]])


SUBGRAPH_MARKS = ("(start:KG", "kg: 'lumi'})", "->(n:KG {kg: 'lumi'})", "rel.kg = 'lumi'", "{kg: 'lumi'}]->(b)")
MARKED = {
    "kg_sync:stale_nodes": ("n.kg = 'lumi'",), "kg_sync:delete_stale_nodes": ("n.kg = 'lumi'",),
    "kg_sync:delete_relabeled": ("MATCH (n:KG {id: row.id, kg: 'lumi'})",),
    "kg_sync:merge_nodes": ("{id: row.id, kg: 'lumi'}", "n.kg = 'lumi'"),
    "kg_sync:dedupe_edges": ("r.kg = 'lumi'",), "kg_sync:delete_stale_edges": ("r.kg = 'lumi'",),
    "kg_sync:merge_edges": ("(a:KG {id: row.source, kg: 'lumi'})", "(b:KG {id: row.target, kg: 'lumi'})",
                            "{key: row.key, kg: 'lumi'}", "r.kg = 'lumi'"),
    "kg_sync:read_nodes": ("n.kg = 'lumi'",), "kg_sync:read_edges": ("r.kg = 'lumi'",),
    "kg:engines": SUBGRAPH_MARKS, "kg:hazard": SUBGRAPH_MARKS, "kg:sources": SUBGRAPH_MARKS,
    "kg:definitions": SUBGRAPH_MARKS, "kg:research": SUBGRAPH_MARKS,
}


def lumi(item):
    """LUMI 표시(kg: 'lumi')가 있는 노드·관계인지."""
    return item["props"].get("kg") == "lumi"


# --- 준비 --------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def snapshot():
    return json.loads(snapshot_path().read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def kg_json(snapshot):
    return JsonKnowledgeGraph(snapshot)


@pytest.fixture
def synced(snapshot):
    driver = FakeDriver()
    kg_sync.sync(driver, "neo4j", snapshot)
    driver.statements.clear()
    return driver


def snapshot_counts(snapshot):
    return Counter(n["label"] for n in snapshot["nodes"]), Counter(e["type"] for e in snapshot["edges"])


def query_inputs(snapshot):
    hazards = sorted(n["props"]["label"] for n in snapshot["nodes"] if n["label"] == "HazardType")
    engines = sorted(n["props"]["name"] for n in snapshot["nodes"] if n["label"] == "EngineVersion")
    items = sorted(n["id"].split(":", 1)[1] for n in snapshot["nodes"] if n["label"] in ("Criterion", "Rule", "Claim"))
    return hazards, engines, items


def write_env(tmp_path, **values):
    path = tmp_path / ".env"
    path.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
    return path


# --- K05: 동기화 ---------------------------------------------------------------------------------------------------

def test_sync_twice_gives_the_same_graph_as_the_snapshot(snapshot):
    driver = FakeDriver()
    first = kg_sync.sync(driver, "neo4j", snapshot)
    counts = driver.counts()
    assert counts == snapshot_counts(snapshot)
    assert kg_sync.compare(driver, "neo4j", snapshot) == []
    second = kg_sync.sync(driver, "neo4j", snapshot)
    assert driver.counts() == counts                              # 두 번 실행해도 노드·관계 수가 같다(K05)
    assert kg_sync.compare(driver, "neo4j", snapshot) == []
    assert second["nodes"] == first["nodes"] == dict(sorted(snapshot_counts(snapshot)[0].items()))
    assert second["edges"] == first["edges"]
    assert (second["preview_deleted"], second["stale_nodes"], second["relabeled_deleted"],
            second["duplicate_edges_deleted"], second["stale_edges_deleted"]) == (0, {}, 0, 0, 0)
    assert set(driver.constraints) == {"kg_id"} | {f"kg_{label.lower()}_id" for label in snapshot_counts(snapshot)[0]}


def test_sync_removes_preview_stale_relabeled_nodes_and_stale_edges(snapshot):
    driver = FakeDriver()
    # 옛 미리보기(preview: true): 정식 노드와 같은 id·라벨이라 먼저 지우지 않으면 고유 제약에 걸린다
    hazard = driver.add_node({"HazardType"}, {"id": "hazard:luminance_flash", "name": "휘도 플래시", "preview": True})
    claim = driver.add_node({"Claim"}, {"id": "ITU-1", "preview": True})
    driver.add_rel("HAS_RULE", hazard, claim, {})
    kg_sync.sync(driver, "neo4j", snapshot)
    # 스냅샷에 없는 노드, 라벨이 바뀐 노드, 스냅샷에 없는 관계, 속성이 바뀐 관계, 겹친 관계
    gone = driver.add_node({"KG", "Rule"}, {"id": "rule:O99", "kg": "lumi"})
    driver.add_rel("COMBINES", gone, driver.kg_node("rule:O01"), {"key": "old", "seq": 0, "kg": "lumi"})
    driver.add_rel("CITES", driver.kg_node("claim:ITU-1"), driver.kg_node("claim:ITU-2"),
                   {"key": "old-2", "seq": 1, "kg": "lumi"})
    relabeled = driver.kg_node(next(n["id"] for n in snapshot["nodes"] if n["label"] == "Metric"))
    driver.nodes[relabeled]["labels"] = {"KG", "Parameter"}
    first_rel = next(iter(driver.rels))
    driver.rels[first_rel]["props"]["seq"] = 999
    driver.add_rel(driver.rels[first_rel]["type"], driver.rels[first_rel]["start"], driver.rels[first_rel]["end"],
                   dict(driver.rels[first_rel]["props"]))
    driver.nodes[driver.kg_node("hazard:red_flash")]["props"]["memo"] = "Neo4j에서 직접 고친 값"
    assert kg_sync.compare(driver, "neo4j", snapshot)               # 다른 점을 찾는다
    report = kg_sync.sync(driver, "neo4j", snapshot)
    assert report["preview_deleted"] == 0 and report["stale_nodes"] == {"Rule": 1}
    assert report["relabeled_deleted"] == 1 and report["duplicate_edges_deleted"] == 1
    assert report["stale_edges_deleted"] == 1
    assert driver.counts() == snapshot_counts(snapshot)
    assert kg_sync.compare(driver, "neo4j", snapshot) == []


def test_first_sync_reports_and_deletes_preview_nodes(snapshot):
    driver = FakeDriver()
    for index in range(3):
        driver.add_node({"Passage"}, {"id": f"passage:X#{index}", "preview": True, "start": "x"})
    report = kg_sync.sync(driver, "neo4j", snapshot)
    assert report["preview_deleted"] == 3 and report["stale_nodes"] == {}
    assert not any(n["props"].get("preview") for n in driver.nodes.values())
    assert kg_sync.compare(driver, "neo4j", snapshot) == []


def test_unmarked_nodes_and_relations_are_left_alone(snapshot, kg_json):
    # 같은 인스턴스에 다른 사람이 둔 노드·관계(LUMI 표시 없음): 스냅샷에 없어도 지우지 않고, 비교·질의에도 섞지 않는다
    driver = FakeDriver()
    other = driver.add_node({"Other"}, {"name": "다른 프로젝트"})
    foreign_rule = driver.add_node({"Rule"}, {"id": "rule:O99"})
    foreign_kg = driver.add_node({"KG", "Claim"}, {"id": "claim:FOREIGN"})
    driver.add_rel("NOTE", other, foreign_rule, {})
    first = kg_sync.sync(driver, "neo4j", snapshot)
    criterion = driver.kg_node("criterion:O07.area")
    unlinked = driver.kg_node("claim:JOR-4")                    # 이 기준과 연결되지 않은 카드
    driver.add_rel("SUPPORTED_BY", criterion, unlinked, {})     # 백엔드가 따라가는 종류지만 표시가 없는 관계
    driver.add_rel("NOTE", driver.kg_node("hazard:red_flash"), other, {})
    second = kg_sync.sync(driver, "neo4j", snapshot)
    for report in (first, second):
        assert report["stale_nodes"] == {} and report["stale_edges_deleted"] == 0
        assert report["relabeled_deleted"] == 0 and report["duplicate_edges_deleted"] == 0
    assert {other, foreign_rule, foreign_kg} <= set(driver.nodes)
    assert sum(1 for rel in driver.rels.values() if not lumi(rel)) == 3
    assert kg_sync.compare(driver, "neo4j", snapshot) == []
    assert kg_sync.unmarked(driver, "neo4j") == {"nodes": 3, "edges": 3}
    kg = Neo4jKnowledgeGraph(driver, "neo4j")
    assert kg.kg_get_sources("O07.area") == kg_json.kg_get_sources("O07.area")
    assert kg.kg_trace("정적 공간 패턴", "lumi-1.1") == kg_json.kg_trace("정적 공간 패턴", "lumi-1.1")
    assert kg.engines() == kg_json.engines()


def test_unmarked_node_with_a_lumi_id_stops_the_sync_instead_of_taking_it_over(snapshot, tmp_path, capsys):
    driver = FakeDriver()
    foreign = driver.add_node({"KG", "HazardType"}, {"id": "hazard:red_flash", "label": "남의 노드"})
    with pytest.raises(ConstraintError):
        kg_sync.sync(driver, "neo4j", snapshot)
    assert driver.nodes[foreign]["props"] == {"id": "hazard:red_flash", "label": "남의 노드"}
    env = write_env(tmp_path, NEO4J_URI="neo4j+s://a", NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD)
    assert kg_sync.main([], connect=lambda s: driver, env_file=env) == 1
    err = capsys.readouterr().err
    assert "Neo4j 작업 중 오류(ConstraintError" in err and PASSWORD not in err
    assert driver.nodes[foreign]["props"]["label"] == "남의 노드"


def test_statement_errors_found_by_explain_stop_before_any_write(snapshot, tmp_path, capsys):
    env = write_env(tmp_path, NEO4J_URI="neo4j+s://a", NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD)
    driver = FakeDriver()
    driver.add_node({"Rule"}, {"id": "rule:O01", "preview": True})
    driver.explain_error = SyntaxError("Invalid input")
    assert kg_sync.main([], connect=lambda s: driver, env_file=env) == 1
    assert "Neo4j 작업 중 오류(SyntaxError" in capsys.readouterr().err
    assert driver.statements and all(s.startswith("EXPLAIN ") for s, _, _ in driver.statements)
    assert len(driver.nodes) == 1                                   # 미리보기 노드도 지우지 않았다


def test_passage_nodes_carry_location_only(snapshot):
    driver = FakeDriver()
    kg_sync.sync(driver, "neo4j", snapshot)
    sent = [row for statement, params, _ in driver.statements if "MERGE (n:KG:Passage " in statement
            for row in params["rows"]]
    assert len(sent) == snapshot_counts(snapshot)[0]["Passage"]
    assert all(set(row["props"]) <= kg_sync.PASSAGE_FIELDS for row in sent)          # 보내는 행에 본문이 없다
    stored = [n for n in driver.nodes.values() if "Passage" in n["labels"]]
    assert all(set(n["props"]) - {"id", "kg"} <= kg_sync.PASSAGE_FIELDS for n in stored)
    assert all(len(n["props"].get(key, "")) <= kg_sync.PHRASE_LIMIT for n in stored for key in ("start", "end"))
    # 본문 필드가 든 스냅샷은 동기화하지 않는다
    edited = copy.deepcopy(snapshot)
    passage = next(n for n in edited["nodes"] if n["label"] == "Passage")
    passage["props"]["body"] = "Rapidly changing image sequences ..."
    passage["props"]["start"] = "x" * (kg_sync.PHRASE_LIMIT + 1)
    errors = kg_sync.validate(edited)
    assert any("PDF 본문" in e and "body" in e for e in errors) and any("40자" in e for e in errors)


def test_validate_rejects_values_neo4j_cannot_store(snapshot):
    assert kg_sync.validate(snapshot) == []
    edited = copy.deepcopy(snapshot)
    node = next(n for n in edited["nodes"] if n["label"] == "Rule")
    node["props"]["nested"] = {"a": 1}
    node["props"]["empty"] = None
    node["props"]["mixed"] = [1, "a"]
    node["props"]["kg"] = "lumi"
    node["props"]["preview"] = True
    edge = edited["edges"][0]
    edge["props"]["seq"] = 3
    errors = kg_sync.validate(edited)
    assert sum("넣을 수 없는 속성 값" in e for e in errors) == 3
    assert any("seq는 동기화가 쓴다" in e for e in errors) and any("kg는 동기화가 쓴다" in e for e in errors)
    assert any("preview: true" in e for e in errors)


def test_edge_keys_separate_relations_that_differ_only_in_properties(snapshot):
    shown = [e for e in snapshot["edges"] if e["source"] == "hazard:static_spatial_pattern" and e["type"] == "SHOWN_AS"]
    assert len(shown) == 2 and len({kg_sync.edge_key(e) for e in shown}) == 2   # 엔진만 다른 SHOWN_AS 두 개


# --- K02: json·neo4j 백엔드 비교 ------------------------------------------------------------------------------------

def test_json_and_neo4j_backends_give_the_same_results(snapshot, kg_json, synced):
    kg = Neo4jKnowledgeGraph(synced, "neo4j")
    hazards, engines, items = query_inputs(snapshot)
    assert kg.engines() == kg_json.engines()
    for hazard, engine in itertools.product(hazards, engines):
        assert kg.kg_trace(hazard, engine) == kg_json.kg_trace(hazard, engine), (hazard, engine)
    for hazard in hazards:
        for a, b in itertools.permutations(engines, 2):
            assert kg.kg_compare_versions(hazard, a, b) == kg_json.kg_compare_versions(hazard, a, b), (hazard, a)
    for item in items:
        assert kg.kg_get_sources(item) == kg_json.kg_get_sources(item), item
    for prefixed in ("criterion:O07.area", "claim:ITU-4", "rule:O02"):
        assert kg.kg_get_sources(prefixed) == kg_json.kg_get_sources(prefixed)
    for hazard in hazards:
        assert kg.kg_risk_reasons(hazard) == kg_json.kg_risk_reasons(hazard), hazard
    for engine in engines:
        assert kg.engine_hazard_types(engine) == kg_json.engine_hazard_types(engine)
        commit = next(e["commit"] for e in kg_json.engines() if e["name"] == engine)
        assert kg.resolve_engine(engine) == kg_json.resolve_engine(engine) == engine
        assert kg.resolve_engine("lumi-lab-rockrovks/vdcorefs", commit) == kg_json.resolve_engine(
            "lumi-lab-rockrovks/vdcorefs", commit)
    # 질의는 고정 문장 3개뿐이고 읽기 세션으로만 연다. 엔진 부분은 한 번만 읽는다.
    tags = Counter(re.match(r"// (\S+)", statement).group(1) for statement, _, _ in synced.statements)
    assert set(tags) == {"kg:engines", "kg:hazard", "kg:sources"} and tags["kg:engines"] == 1
    assert {mode for _, _, mode in synced.statements} == {"READ"}
    assert {statement for statement, _, _ in synced.statements} == set(READ_QUERIES[:3])


@pytest.mark.parametrize("call", [
    lambda kg: kg.kg_trace("없는 유형", "lumi-1.1"),
    lambda kg: kg.kg_trace("정적 공간 패턴", "lumi-9.9"),
    lambda kg: kg.kg_compare_versions("정적 공간 패턴", "lumi-1.0", "lumi-9.9"),
    lambda kg: kg.kg_get_sources("O99.none"),
    lambda kg: kg.engine_hazard_types("lumi-9.9"),
    lambda kg: kg.kg_risk_reasons("없는 유형"),
])
def test_unknown_inputs_raise_the_same_error(call, kg_json, synced):
    with pytest.raises(KGQueryError) as from_json:
        call(kg_json)
    with pytest.raises(KGQueryError) as from_neo4j:
        call(Neo4jKnowledgeGraph(synced, "neo4j"))
    assert str(from_json.value) == str(from_neo4j.value)


def test_risk_reasons_are_the_same_in_both_backends():
    # 백로그 18: 위험 이유는 위험 유형에서 따라가는 고정 질의(kg:hazard)로 읽는다. 이유 문장은 구조 확인용이다.
    # 공통 이유(RR-COMMON-번호)는 노드 하나가 모든 위험 유형에 이어지고 유형별 이유보다 먼저 온다.
    mapping = copy.deepcopy(load_mapping())
    mapping["common_risk_reasons"] = [{"id": "RR-COMMON-1", "text": "공통 테스트 문장", "support": ["F05-1"]}]
    mapping["risk_reasons"] = {"O07": [
        {"id": "RR-O07-1", "text": "테스트용 이유 문장", "support": ["W79-1"], "reference": ["W79-2"],
         "caveat": ["F05-1"]},
        {"id": "RR-O07-2", "text": "두 번째 테스트 문장", "support": ["W79-2"]}]}
    reasoned = build_snapshot(mapping=mapping)
    driver = FakeDriver(reverse=True)
    kg_sync.sync(driver, "neo4j", reasoned)
    kg, kg_json = Neo4jKnowledgeGraph(driver, "neo4j"), JsonKnowledgeGraph(reasoned)
    for hazard in query_inputs(reasoned)[0]:
        assert kg.kg_risk_reasons(hazard) == kg_json.kg_risk_reasons(hazard), hazard
        assert [(r["id"], r["common"]) for r in kg.kg_risk_reasons(hazard)][0] == ("RR-COMMON-1", True)
    reasons = kg.kg_risk_reasons("정적 공간 패턴")
    assert [r["id"] for r in reasons] == ["RR-COMMON-1", "RR-O07-1", "RR-O07-2"]
    reasons = reasons[1:]
    assert [(c["id"], c["role"]) for c in reasons[0]["claims"]] == [("W79-1", "support"), ("W79-2", "reference"),
                                                                     ("F05-1", "caveat")]


def test_unchecked_type_is_the_same_in_both_backends(kg_json, synced):
    kg = Neo4jKnowledgeGraph(synced, "neo4j")
    trace = kg.kg_trace("동적 공간 패턴", "lumi-1.0")
    assert trace == kg_json.kg_trace("동적 공간 패턴", "lumi-1.0") and trace["checked"] is False and trace["rules"] == []


def test_read_queries_are_fixed_and_read_only():
    for statement in READ_QUERIES:
        body = "\n".join(line for line in statement.splitlines() if not line.startswith("//"))
        assert not re.search(r"\b(MERGE|CREATE|DELETE|DETACH|SET|REMOVE|CALL|LOAD|FOREACH|DROP)\b", body)
        assert set(re.findall(r"\$(\w+)", body)) <= {"hazard", "ids"}
    # 따라가는 관계가 스냅샷의 가장 깊은 경로보다 넉넉하다
    snapshot = json.loads(snapshot_path().read_text(encoding="utf-8"))
    out: dict[str, list[dict]] = {}
    for edge in snapshot["edges"]:
        out.setdefault(edge["source"], []).append(edge)

    def depth(node, types, seen=()):
        return max([1 + depth(e["target"], types, seen + (node,)) for e in out.get(node, [])
                    if e["type"] in types and e["target"] not in seen] or [0])

    labels = {n["id"]: n["label"] for n in snapshot["nodes"]}
    for types, starts in ((ENGINE_TYPES, {"EngineVersion"}), (TRACE_TYPES, {"HazardType"}),
                          (SOURCE_TYPES, {"Criterion", "Rule", "Claim"})):
        deepest = max(depth(node, set(types)) for node, label in labels.items() if label in starts)
        assert deepest < MAX_DEPTH


def test_results_do_not_depend_on_the_order_neo4j_returns(snapshot, kg_json):
    drivers = [FakeDriver(reverse=False), FakeDriver(reverse=True)]
    for driver in drivers:
        kg_sync.sync(driver, "neo4j", snapshot)
    forward, backward = (Neo4jKnowledgeGraph(driver, "neo4j") for driver in drivers)
    for item in ("O07.area", "O03.area", "ITU-7"):
        assert forward.kg_get_sources(item) == backward.kg_get_sources(item) == kg_json.kg_get_sources(item)
    assert forward.kg_trace("교집합", "lumi-1.1") == backward.kg_trace("교집합", "lumi-1.1")


def test_relation_order_follows_the_snapshot(snapshot):
    # json 백엔드는 스냅샷의 관계 순서대로 따라간다(예: 한 기준의 파라미터 여럿이 같은 문서를 가리키면 마지막 파라미터를
    # 적는다). Neo4j는 돌려주는 순서를 보장하지 않으므로, 동기화 때 넣은 seq로 다시 줄 세워 같은 결과를 낸다.
    edited = copy.deepcopy(snapshot)
    names = {n["id"]: n["props"].get("name") for n in edited["nodes"]}
    sourced = {e["source"] for e in edited["edges"] if e["type"] == "SOURCED_FROM"}
    implemented: dict[str, list[str]] = {}
    for edge in edited["edges"]:
        if edge["type"] == "IMPLEMENTED_AS":
            implemented.setdefault(edge["source"], []).append(edge["target"])
    criterion, params = next((c, ps) for c, ps in implemented.items()
                             if len({names[p] for p in ps}) > 1 and not sourced & set(ps))
    document = next(n["id"] for n in edited["nodes"] if n["label"] == "Document")
    edited["edges"] += [{"source": p, "type": "SOURCED_FROM", "target": document, "props": {}} for p in params]
    expected = JsonKnowledgeGraph(edited).kg_get_sources(criterion)
    assert expected["documents"][0]["parameter"] == names[params[-1]]
    driver = FakeDriver(reverse=True)
    kg_sync.sync(driver, "neo4j", edited)
    assert Neo4jKnowledgeGraph(driver, "neo4j").kg_get_sources(criterion) == expected


def test_relations_without_sync_markers_ask_for_a_new_sync(synced):
    for rel in synced.rels.values():
        rel["props"].pop("seq", None)
    with pytest.raises(KGBackendError, match="kg_sync.py로 다시 동기화"):
        Neo4jKnowledgeGraph(synced, "neo4j").kg_get_sources("ITU-4")


def test_connection_failure_is_a_backend_error_with_the_resume_hint(synced, caplog):
    synced.fail = ConnectionError(f"bolt://user:{PASSWORD}@example.invalid")
    with caplog.at_level(logging.WARNING, logger="lumi.kg"), pytest.raises(KGBackendError) as error:
        Neo4jKnowledgeGraph(synced, "neo4j").kg_trace("휘도 플래시", "lumi-1.1")
    assert "Aura 콘솔" in str(error.value) and "ConnectionError" in str(error.value)
    assert PASSWORD not in str(error.value) and PASSWORD not in caplog.text


# --- 접속 정보 ----------------------------------------------------------------------------------------------------

def test_settings_come_from_the_env_file_only(tmp_path, monkeypatch):
    path = write_env(tmp_path, NEO4J_URI="neo4j+s://example.databases.neo4j.io", NEO4J_USER="neo4j",
                     NEO4J_PASSWORD=PASSWORD)
    settings = neo4j_backend.neo4j_settings(path)
    assert (settings.uri, settings.user, settings.database) == ("neo4j+s://example.databases.neo4j.io", "neo4j", "neo4j")
    assert settings.password == PASSWORD and PASSWORD not in repr(settings)
    path = write_env(tmp_path, NEO4J_URI="neo4j+s://a", NEO4J_USERNAME="kg", NEO4J_USER="old",
                     NEO4J_PASSWORD=PASSWORD, NEO4J_DATABASE="lumi")
    assert (neo4j_backend.neo4j_settings(path).user, neo4j_backend.neo4j_settings(path).database) == ("kg", "lumi")
    # 프로세스 환경 변수는 읽지 않는다(루트 .env에서만)
    for key in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"):
        monkeypatch.setenv(key, "from-process-env")
    with pytest.raises(KGBackendError) as error:
        neo4j_backend.neo4j_settings(write_env(tmp_path, NEO4J_URI="neo4j+s://a"))
    assert "NEO4J_USERNAME(또는 NEO4J_USER), NEO4J_PASSWORD" in str(error.value)
    with pytest.raises(KGBackendError, match="NEO4J_URI"):
        neo4j_backend.neo4j_settings(tmp_path / "없는.env")


def test_service_backend_neo4j_uses_the_env_and_driver(tmp_path, monkeypatch, snapshot, runtime_loader):
    monkeypatch.setenv(BACKEND_ENV, "neo4j")
    load_knowledge_graph.cache_clear()
    monkeypatch.setattr(neo4j_backend, "PROJECT_ROOT", tmp_path)       # 루트 .env가 없을 때
    with pytest.raises(KGBackendError, match="루트 .env에 Neo4j 접속 정보가 없습니다"):
        load_knowledge_graph().engines()
    write_env(tmp_path, NEO4J_URI="neo4j+s://a", NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD)
    monkeypatch.setitem(sys.modules, "neo4j", None)                     # 드라이버가 설치되지 않았을 때
    with pytest.raises(KGBackendError, match="neo4j 드라이버가 설치되어 있지 않습니다"):
        load_knowledge_graph().engines()
    driver = FakeDriver()
    kg_sync.sync(driver, "neo4j", snapshot)
    opened = []
    monkeypatch.setattr(neo4j_backend, "open_driver", lambda settings: opened.append(settings) or driver)
    graph = load_knowledge_graph()
    assert isinstance(graph, Neo4jKnowledgeGraph) and load_knowledge_graph() is graph
    assert not opened
    assert graph.engines() == JsonKnowledgeGraph(snapshot).engines()
    assert opened == [Neo4jSettings("neo4j+s://a", "kg", "neo4j", PASSWORD)]
    assert graph.engine_hazard_types("lumi-1.0") == JsonKnowledgeGraph(snapshot).engine_hazard_types("lumi-1.0")
    load_knowledge_graph.cache_clear()


def test_driver_is_opened_with_server_notifications_off(monkeypatch):
    # 서버 알림 문구에는 데이터베이스 이름(AuraDB Free에서는 사용자 이름)이 들어가므로 받지 않는다
    opened = []
    fake = type(sys)("neo4j")
    fake.NotificationMinimumSeverity = type("Severity", (), {"OFF": "OFF"})
    fake.GraphDatabase = type("GraphDatabase", (), {"driver": staticmethod(
        lambda uri, **kwargs: opened.append((uri, kwargs)) or "driver")})
    monkeypatch.setitem(sys.modules, "neo4j", fake)
    settings = Neo4jSettings("neo4j+s://a", "kg", "neo4j", PASSWORD)
    assert neo4j_backend.open_driver(settings) == "driver"
    assert opened == [("neo4j+s://a", {"auth": ("kg", PASSWORD), "notifications_min_severity": "OFF",
                                       "connection_timeout": 3, "connection_acquisition_timeout": 5,
                                       "max_transaction_retry_time": 0})]


# --- kg_sync.py 실행 ------------------------------------------------------------------------------------------------

def test_kg_sync_command_never_prints_the_password(tmp_path, capsys, caplog, snapshot):
    env = write_env(tmp_path, NEO4J_URI="neo4j+s://secret-host.databases.neo4j.io", NEO4J_USERNAME="kg",
                    NEO4J_PASSWORD=PASSWORD)
    driver = FakeDriver()
    driver.add_node({"Rule"}, {"id": "rule:O01", "preview": True})
    with caplog.at_level(logging.DEBUG):
        assert kg_sync.main(["--dry-run"], connect=lambda s: pytest.fail("접속하면 안 됨"), env_file=env) == 0
        dry = capsys.readouterr().out
        assert kg_sync.main([], connect=lambda s: driver, env_file=env) == 0
        synced_out = capsys.readouterr()
        sync_statements = list(driver.statements)
        assert kg_sync.main(["--check"], connect=lambda s: driver, env_file=env) == 0
        checked = capsys.readouterr()
    assert "접속하지 않았습니다" in dry and f"스냅샷 노드: 모두 {len(snapshot['nodes'])}개" in dry
    assert "지운 미리보기 노드(preview: true): 1개" in synced_out.out and "Neo4j가 스냅샷과 같습니다." in synced_out.out
    assert "Neo4j가 스냅샷과 같습니다." in checked.out and driver.closed
    assert "사전 점검(EXPLAIN): 문장" in synced_out.out
    assert "LUMI 표시가 없는 노드·관계(건드리지 않음): 노드 0개 · 관계 0개" in synced_out.out
    printed = dry + synced_out.out + synced_out.err + checked.out + checked.err + caplog.text
    assert PASSWORD not in printed and "secret-host" not in printed
    assert not any(PASSWORD in json.dumps(params) or PASSWORD in statement for statement, params, _ in driver.statements)
    # 쓰기 전에 문장마다 EXPLAIN으로 점검했다(고유 제약 문장 빼고)
    first_write = next(i for i, (s, _, _) in enumerate(sync_statements) if not s.startswith("EXPLAIN "))
    assert all(not s.startswith("EXPLAIN ") for s, _, _ in sync_statements[first_write:])
    writes = [s for s, _, _ in sync_statements[first_write:] if "kg_sync:constraint" not in s
              and not s.startswith(("// kg_sync:read", "// kg_sync:unmarked"))]
    assert writes and {kg_sync.explain_text(s)[len("EXPLAIN "):] for s in writes} <= set(driver.explained)
    assert {kg_sync.explain_text(q)[len("EXPLAIN "):] for q in READ_QUERIES} <= set(driver.explained)
    # --check는 읽기만 한다
    reads = [re.match(r"// (\S+)", s).group(1) for s, _, _ in driver.statements[len(sync_statements):]]
    assert reads == ["kg_sync:read_nodes", "kg_sync:read_edges", "kg_sync:unmarked_nodes", "kg_sync:unmarked_edges"]


def test_kg_sync_command_reports_a_paused_instance(tmp_path, capsys):
    env = write_env(tmp_path, NEO4J_URI="neo4j+s://a", NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD)
    driver = FakeDriver()
    driver.fail = OSError("Couldn't connect")
    assert kg_sync.main([], connect=lambda s: driver, env_file=env) == 2
    err = capsys.readouterr().err
    assert "Neo4j에 연결하지 못했습니다(OSError)" in err and "Aura 콘솔" in err and PASSWORD not in err
    assert driver.statements == [] and driver.closed
    assert kg_sync.main([], env_file=tmp_path / "없는.env") == 2
    assert "루트 .env에 Neo4j 접속 정보가 없습니다" in capsys.readouterr().err


def test_kg_sync_check_finds_a_graph_edited_in_neo4j(tmp_path, capsys, synced):
    env = write_env(tmp_path, NEO4J_URI="neo4j+s://a", NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD)
    synced.nodes[synced.kg_node("hazard:red_flash")]["props"]["memo"] = "직접 고침"
    assert kg_sync.main(["--check"], connect=lambda s: synced, env_file=env) == 1
    assert "속성이 다른 노드: hazard:red_flash" in capsys.readouterr().err


def test_only_kg_sync_writes_to_neo4j():
    writers = []
    skip = {".venv", "venv", "node_modules", ".git", "data", "data-backup-1210", "tests", "__pycache__"}
    for path in PROJECT_ROOT.rglob("*.py"):
        if skip & set(path.relative_to(PROJECT_ROOT).parts):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"MERGE \(|DETACH DELETE|CREATE CONSTRAINT", text):
            writers.append(path.relative_to(PROJECT_ROOT).as_posix())
    assert sorted(writers) == ["scripts/knowledge/kg_sync.py", "scripts/knowledge/p1_migrate.py"]
    assert not (PROJECT_ROOT / "scripts/kg_preview_upload.py").exists()      # 미리보기 스크립트는 정식 동기화로 바꿨다
    main = (PROJECT_ROOT / "apps/mcp_server/main.py").read_text(encoding="utf-8")
    assert "cypher" not in main.lower() and "neo4j_backend" not in main       # MCP에 원시 Cypher를 열지 않는다


# --- 실제 AuraDB(선택, 읽기만) --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def live():
    if os.getenv(LIVE_ENV) != "1":
        pytest.skip(f"실제 Neo4j 확인은 {LIVE_ENV}=1일 때만 한다(자동 테스트는 가짜 드라이버).")
    try:
        settings = neo4j_backend.neo4j_settings()
        driver = neo4j_backend.open_driver(settings)
    except KGBackendError as error:
        pytest.skip(str(error))
    try:
        driver.verify_connectivity()
    except Exception as exc:   # 정지된 AuraDB Free는 실패가 아니라 건너뜀
        driver.close()
        pytest.skip(f"Neo4j에 연결하지 못했습니다({type(exc).__name__}). {neo4j_backend.PAUSED_HINT}")
    yield driver, settings.database
    driver.close()


@pytest.mark.neo4j
def test_live_neo4j_matches_the_snapshot(live, approved_seed):
    driver, database = live
    assert kg_sync.compare(driver, database, approved_seed) == []
    db = Neo4jKnowledgeGraph(driver, database)
    expected = JsonKnowledgeGraph(approved_seed)
    assert db.definitions() == expected.definitions()
    assert db.research().cards == expected.research().cards
    assert db.research().passage_metadata == expected.research().passage_metadata


@pytest.mark.neo4j
def test_live_neo4j_backend_matches_json(live, snapshot, kg_json):   # K02 실물
    driver, database = live
    kg = Neo4jKnowledgeGraph(driver, database)
    hazards, engines, items = query_inputs(snapshot)
    assert kg.engines() == kg_json.engines()
    for hazard, engine in itertools.product(hazards, engines):
        assert kg.kg_trace(hazard, engine) == kg_json.kg_trace(hazard, engine), (hazard, engine)
    for hazard in hazards:
        assert kg.kg_compare_versions(hazard, *engines) == kg_json.kg_compare_versions(hazard, *engines), hazard
    for item in items:
        assert kg.kg_get_sources(item) == kg_json.kg_get_sources(item), item
