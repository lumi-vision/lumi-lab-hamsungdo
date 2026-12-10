"""지식그래프 스냅샷 → Neo4j 동기화(명세 13 §3, K-5). Neo4j에 쓰는 코드는 이 파일뿐이다.

원본은 git의 JSON/YAML이고, config/kg_snapshot.json은 거기서 만든 스냅샷이다(scripts/kg_build.py). Neo4j는 이 스냅샷을
그대로 옮긴 조회 저장소다(neo4j 백엔드: server/knowledge_graph/neo4j_backend.py). Neo4j에서 직접 고치지 않는다.

동기화 순서(여러 번 실행해도 결과가 같다)
1. 스냅샷 검사: 원본과 같은지(kg_build --check와 같은 비교), Passage에 위치 정보만 있는지(PDF 본문 없음, 시작·끝 문구
   40자 이하), 제외 카드(W79-1, W79-2)가 없는지, 속성 값이 Neo4j에 넣을 수 있는 형식인지.
2. 미리보기 노드(preview: true, 옛 scripts/kg_preview_upload.py가 올린 것)를 지운다.
3. 스냅샷에 없는 노드와 라벨이 스냅샷과 다른 노드를 지운다(이 Aura 인스턴스는 LUMI 지식그래프 전용).
4. id 고유 제약을 만든다(공통 라벨 KG와 노드 종류별).
5. 노드를 종류별로 MERGE하고 속성을 스냅샷 값으로 바꾼다(SET =). 모든 노드에 공통 라벨 KG를 붙인다.
6. 같은 key가 둘 이상인 관계와 스냅샷에 없는 관계를 지운다.
7. 관계를 종류별로 MERGE한다. 관계는 내용으로 만든 key로 구분하고(같은 두 노드 사이에 속성만 다른 관계가 있다),
   스냅샷 순서(seq)를 같이 둔다(neo4j 백엔드가 json 백엔드와 같은 순서로 따라가게).
8. Neo4j를 다시 읽어 스냅샷과 같은지 확인한다(--check와 같은 비교).

    python scripts/kg_sync.py --dry-run   # 접속하지 않고 스냅샷 검사와 올릴 노드·관계 수만
    python scripts/kg_sync.py --check     # 읽기만: Neo4j가 스냅샷과 같은지(다르면 종료 코드 1)
    python scripts/kg_sync.py             # 동기화

접속 정보는 루트 .env에서만 읽고(NEO4J_URI, NEO4J_USERNAME 또는 NEO4J_USER, NEO4J_PASSWORD, NEO4J_DATABASE),
출력·로그에 넣지 않는다. 연결할 수 없으면 AuraDB Free 일시 정지일 수 있다는 안내를 내고 종료 코드 2로 끝낸다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.knowledge_graph.build import (  # noqa: E402
    PHRASE_LIMIT, SNAPSHOT_FILE, KGBuildError, build_snapshot,
)
from server.knowledge_graph.graph import EXCLUDED_CLAIMS, KGBackendError  # noqa: E402
from server.knowledge_graph.neo4j_backend import (  # noqa: E402
    KG_LABEL, PAUSED_HINT, neo4j_settings, open_driver,
)

LABEL_NAME = re.compile(r"^[A-Z][A-Za-z]*$")
TYPE_NAME = re.compile(r"^[A-Z][A-Z_]*$")
PASSAGE_FIELDS = {"document", "pdf_page", "printed_page", "section", "start", "end", "index", "subject"}
SYNC_KEYS = ("key", "seq")   # 동기화가 관계에 더하는 속성(스냅샷 속성 이름으로 쓰지 않는다)
SHOWN_DIFFERENCES = 20

COUNT_PREVIEW = "// kg_sync:count_preview\nMATCH (n) WHERE n.preview = true RETURN count(n) AS count"
DELETE_PREVIEW = ("// kg_sync:delete_preview\n"
                  "MATCH (n) WHERE n.preview = true DETACH DELETE n RETURN count(n) AS count")
STALE_NODES = ("// kg_sync:stale_nodes\n"
               f"MATCH (n) WHERE NOT (n:{KG_LABEL} AND coalesce(n.id IN $ids, false))\n"
               f"RETURN coalesce(head([l IN labels(n) WHERE l <> '{KG_LABEL}']), '-') AS label, count(*) AS count\n"
               "ORDER BY label")
DELETE_STALE_NODES = ("// kg_sync:delete_stale_nodes\n"
                      f"MATCH (n) WHERE NOT (n:{KG_LABEL} AND coalesce(n.id IN $ids, false))\n"
                      "DETACH DELETE n RETURN count(n) AS count")
DELETE_RELABELED = ("// kg_sync:delete_relabeled\n"
                    "UNWIND $rows AS row\n"
                    f"MATCH (n:{KG_LABEL} {{id: row.id}})\n"
                    "WHERE NOT (row.label IN labels(n) AND size(labels(n)) = 2)\n"
                    "DETACH DELETE n RETURN count(n) AS count")
CONSTRAINT = ("// kg_sync:constraint\n"
              "CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
MERGE_NODES = ("// kg_sync:merge_nodes\n"
               "UNWIND $rows AS row\n"
               f"MERGE (n:{KG_LABEL}:{{label}} {{{{id: row.id}}}})\n"
               "SET n = row.props\n"
               "SET n.id = row.id\n"
               "RETURN count(n) AS count")
DEDUPE_EDGES = ("// kg_sync:dedupe_edges\n"
                "MATCH ()-[r]->() WHERE r.key IS NOT NULL\n"
                "WITH r.key AS key, collect(r) AS rels WHERE size(rels) > 1\n"
                "UNWIND tail(rels) AS extra DELETE extra RETURN count(extra) AS count")
DELETE_STALE_EDGES = ("// kg_sync:delete_stale_edges\n"
                      "MATCH ()-[r]->() WHERE r.key IS NULL OR NOT r.key IN $keys\n"
                      "DELETE r RETURN count(r) AS count")
MERGE_EDGES = ("// kg_sync:merge_edges\n"
               "UNWIND $rows AS row\n"
               f"MATCH (a:{KG_LABEL} {{{{id: row.source}}}})\n"
               f"MATCH (b:{KG_LABEL} {{{{id: row.target}}}})\n"
               "MERGE (a)-[r:`{type}` {{key: row.key}}]->(b)\n"
               "SET r = row.props\n"
               "SET r.key = row.key, r.seq = row.seq\n"
               "RETURN count(r) AS count")
READ_NODES = ("// kg_sync:read_nodes\n"
              f"MATCH (n) RETURN n.id AS id, n:{KG_LABEL} AS kg, [l IN labels(n) WHERE l <> '{KG_LABEL}'] AS labels,\n"
              "       properties(n) AS props")
READ_EDGES = ("// kg_sync:read_edges\n"
              "MATCH (a)-[r]->(b) RETURN a.id AS source, type(r) AS type, b.id AS target, properties(r) AS props")


# --- 스냅샷 검사와 올릴 행 ----------------------------------------------------------------------------------------

def _value_ok(value) -> bool:
    """Neo4j 속성으로 넣을 수 있는 값: 문자열·정수·실수·참거짓, 또는 한 가지 형식으로만 된 목록(빈 목록 포함)."""
    if isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, list):
        return all(isinstance(item, (str, bool, int, float)) for item in value) and len({type(i) for i in value}) <= 1
    return False


def validate(snapshot: dict) -> list[str]:
    errors: list[str] = []
    ids = Counter(node["id"] for node in snapshot["nodes"])
    errors += [f"노드 id가 겹칩니다: {node_id}" for node_id, count in ids.items() if count > 1]
    for node in snapshot["nodes"]:
        label, props = node["label"], node["props"]
        if not LABEL_NAME.match(label) or label == KG_LABEL:
            errors.append(f"노드 라벨 이름을 쓸 수 없습니다: {label} ({node['id']})")
        if "id" in props:
            errors.append(f"노드 속성에 id가 있습니다(노드 id와 겹침): {node['id']}")
        errors += [f"Neo4j에 넣을 수 없는 속성 값: {node['id']}.{key}" for key, value in props.items()
                   if not _value_ok(value)]
        if label == "Passage":
            extra = sorted(set(props) - PASSAGE_FIELDS)
            if extra:
                errors.append(f"Passage에 위치 정보 밖의 필드가 있습니다(PDF 본문은 올리지 않는다): {node['id']} {extra}")
            errors += [f"Passage 문구가 {PHRASE_LIMIT}자보다 깁니다: {node['id']}.{key}" for key in ("start", "end")
                       if len(str(props.get(key) or "")) > PHRASE_LIMIT]
        if label == "Claim" and (props.get("code") in EXCLUDED_CLAIMS
                                 or any(node["id"].endswith(f":{code}") for code in EXCLUDED_CLAIMS)):
            errors.append(f"제외한 근거 카드가 스냅샷에 있습니다: {node['id']}")
    keys: Counter = Counter()
    for edge in snapshot["edges"]:
        if not TYPE_NAME.match(edge["type"]):
            errors.append(f"관계 이름을 쓸 수 없습니다: {edge['type']}")
        errors += [f"관계 끝 노드가 스냅샷에 없습니다: {edge[end]}" for end in ("source", "target")
                   if edge[end] not in ids]
        errors += [f"관계 속성 이름 {key}는 동기화가 쓴다: {edge['source']} -{edge['type']}->" for key in SYNC_KEYS
                   if key in edge["props"]]
        errors += [f"Neo4j에 넣을 수 없는 관계 속성 값: {edge['type']}.{key}" for key, value in edge["props"].items()
                   if not _value_ok(value)]
        keys[edge_key(edge)] += 1
    errors += [f"똑같은 관계가 두 번 있습니다: {key}" for key, count in keys.items() if count > 1]
    return errors


def edge_key(edge: dict) -> str:
    """관계를 구분하는 key: 두 끝·종류·속성으로 만든다(같은 두 노드 사이에 엔진만 다른 SHOWN_AS가 있다)."""
    raw = json.dumps([edge["source"], edge["type"], edge["target"], edge["props"]], ensure_ascii=False,
                     sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def plan(snapshot: dict) -> dict:
    """올릴 행: 라벨별 노드, 종류별 관계(seq = 스냅샷 순서)."""
    nodes: dict[str, list[dict]] = {}
    for node in snapshot["nodes"]:
        nodes.setdefault(node["label"], []).append({"id": node["id"], "props": node["props"]})
    edges: dict[str, list[dict]] = {}
    for seq, edge in enumerate(snapshot["edges"]):
        edges.setdefault(edge["type"], []).append({"source": edge["source"], "target": edge["target"],
                                                   "key": edge_key(edge), "seq": seq, "props": edge["props"]})
    return {"nodes": {label: nodes[label] for label in sorted(nodes)},
            "edges": {kind: edges[kind] for kind in sorted(edges)}}


def check_fresh(snapshot: dict) -> list[str]:
    """커밋된 스냅샷이 원본(JSON/YAML·엔진 config)에서 다시 만든 것과 같은지."""
    try:
        built = build_snapshot(ROOT)
    except KGBuildError as error:
        return [str(error)]
    return [] if built == snapshot else [f"{SNAPSHOT_FILE}이 원본과 다릅니다. python scripts/kg_build.py로 "
                                         "다시 만든 뒤 동기화하세요."]


# --- Neo4j ----------------------------------------------------------------------------------------------------

def run(driver, database: str, statement: str, **parameters) -> list[dict]:
    with driver.session(database=database) as session:
        return [record.data() for record in session.run(statement, parameters)]


def _count(rows: list[dict]) -> int:
    return int(rows[0]["count"]) if rows else 0


def sync(driver, database: str, snapshot: dict) -> dict:
    """스냅샷을 Neo4j에 옮긴다. 지운 것·넣은 것의 수를 돌려준다(값·접속 정보는 담지 않는다)."""
    rows = plan(snapshot)
    ids = [node["id"] for node in snapshot["nodes"]]
    report: dict = {"preview_deleted": _count(run(driver, database, COUNT_PREVIEW))}
    run(driver, database, DELETE_PREVIEW)
    report["stale_nodes"] = {row["label"]: int(row["count"]) for row in run(driver, database, STALE_NODES, ids=ids)}
    run(driver, database, DELETE_STALE_NODES, ids=ids)
    labelled = [{"id": node["id"], "label": node["label"]} for node in snapshot["nodes"]]
    report["relabeled_deleted"] = _count(run(driver, database, DELETE_RELABELED, rows=labelled))
    for label in (KG_LABEL, *rows["nodes"]):
        name = "kg_id" if label == KG_LABEL else f"kg_{label.lower()}_id"
        run(driver, database, CONSTRAINT.format(name=name, label=label))
    report["nodes"] = {label: _count(run(driver, database, MERGE_NODES.format(label=label), rows=items))
                       for label, items in rows["nodes"].items()}
    report["duplicate_edges_deleted"] = _count(run(driver, database, DEDUPE_EDGES))
    keys = [edge["key"] for items in rows["edges"].values() for edge in items]
    report["stale_edges_deleted"] = _count(run(driver, database, DELETE_STALE_EDGES, keys=keys))
    report["edges"] = {kind: _count(run(driver, database, MERGE_EDGES.format(type=kind), rows=items))
                       for kind, items in rows["edges"].items()}
    return report


def compare(driver, database: str, snapshot: dict) -> list[str]:
    """Neo4j 전체를 읽어 스냅샷과 비교한다. 다른 점을 짧게(노드 id·관계 종류만, 속성 값 없이) 돌려준다."""
    differences: list[str] = []
    expected = {node["id"]: node for node in snapshot["nodes"]}
    found: set[str] = set()
    for row in run(driver, database, READ_NODES):
        node_id, labels = row["id"], list(row["labels"])
        node = expected.get(node_id) if row["kg"] else None
        if node is None:
            differences.append(f"스냅샷에 없는 노드: {labels[0] if labels else '-'} {node_id}")
            continue
        if node_id in found:
            differences.append(f"같은 id의 노드가 둘 이상: {node_id}")
        found.add(node_id)
        props = dict(row["props"])
        props.pop("id", None)
        if labels != [node["label"]]:
            differences.append(f"라벨이 다른 노드: {node_id}")
        elif props != node["props"]:
            differences.append(f"속성이 다른 노드: {node_id}")
        if node["label"] == "Passage" and set(props) - PASSAGE_FIELDS:
            differences.append(f"Passage에 위치 정보 밖의 필드: {node_id}")
    differences += [f"Neo4j에 없는 노드: {node_id}" for node_id in expected if node_id not in found]
    wanted = {edge["key"]: edge for items in plan(snapshot)["edges"].values() for edge in items}
    kinds = {edge["key"]: kind for kind, items in plan(snapshot)["edges"].items() for edge in items}
    seen: set[str] = set()
    for row in run(driver, database, READ_EDGES):
        props = dict(row["props"])
        key, seq = props.pop("key", None), props.pop("seq", None)
        edge = wanted.get(key)
        if edge is None:
            differences.append(f"스냅샷에 없는 관계: {row['source']} -{row['type']}-> {row['target']}")
            continue
        if key in seen:
            differences.append(f"같은 key의 관계가 둘 이상: {row['type']} {row['source']}")
        seen.add(key)
        if (row["source"], row["type"], row["target"], props, seq) != (edge["source"], kinds[key], edge["target"],
                                                                       edge["props"], edge["seq"]):
            differences.append(f"내용이 다른 관계: {row['source']} -{row['type']}-> {row['target']}")
    differences += [f"Neo4j에 없는 관계: {edge['source']} -{kinds[key]}-> {edge['target']}"
                    for key, edge in wanted.items() if key not in seen]
    return differences


# --- 실행 ------------------------------------------------------------------------------------------------------

def _print_counts(title: str, counts: dict) -> None:
    print(f"{title}: 모두 {sum(counts.values())}개 · " + ", ".join(f"{name} {count}" for name, count in counts.items()))


def main(argv=None, *, connect=None, env_file=None) -> int:
    """connect(settings) → 드라이버(테스트에서 가짜 드라이버를 넣는다). 기본은 공식 neo4j 드라이버."""
    parser = argparse.ArgumentParser(description="지식그래프 스냅샷을 Neo4j에 동기화")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="접속하지 않고 스냅샷 검사와 올릴 수만 보기")
    mode.add_argument("--check", action="store_true", help="읽기만: Neo4j가 스냅샷과 같은지 확인")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    snapshot = json.loads((ROOT / SNAPSHOT_FILE).read_text(encoding="utf-8"))
    errors = validate(snapshot) + check_fresh(snapshot)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    rows = plan(snapshot)
    _print_counts("스냅샷 노드", {label: len(items) for label, items in rows["nodes"].items()})
    _print_counts("스냅샷 관계", {kind: len(items) for kind, items in rows["edges"].items()})
    if args.dry_run:
        print("--dry-run: Neo4j에 접속하지 않았습니다.")
        return 0

    try:
        settings = neo4j_settings(env_file)
        driver = (connect or open_driver)(settings)
    except KGBackendError as error:
        print(error, file=sys.stderr)
        return 2
    try:
        try:
            driver.verify_connectivity()
        except Exception as exc:   # 연결·인증 오류: 종류만 알린다(주소·비밀번호는 출력하지 않는다)
            print(f"Neo4j에 연결하지 못했습니다({type(exc).__name__}). {PAUSED_HINT}", file=sys.stderr)
            return 2
        if not args.check:
            report = sync(driver, settings.database, snapshot)
            print(f"지운 미리보기 노드(preview: true): {report['preview_deleted']}개")
            _print_counts("지운 스냅샷 밖 노드(미리보기 제외)", report["stale_nodes"])
            print(f"지운 라벨이 다른 노드: {report['relabeled_deleted']}개 · 지운 겹친 관계: "
                  f"{report['duplicate_edges_deleted']}개 · 지운 스냅샷 밖 관계: {report['stale_edges_deleted']}개")
            _print_counts("MERGE한 노드", report["nodes"])
            _print_counts("MERGE한 관계", report["edges"])
        differences = compare(driver, settings.database, snapshot)
    finally:
        driver.close()
    if differences:
        print(f"Neo4j가 스냅샷과 다릅니다({len(differences)}곳):", file=sys.stderr)
        for line in differences[:SHOWN_DIFFERENCES]:
            print(f"- {line}", file=sys.stderr)
        return 1
    print("Neo4j가 스냅샷과 같습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
