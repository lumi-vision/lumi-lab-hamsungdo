"""데모용 Neo4j 미리보기: config JSON에 이미 있는 연결만 AuraDB에 올린다.

올리는 것(모든 노드에 preview: true)
- (HazardType)-[:HAS_DEFINITION]->(Definition)          config/hazard_knowledge.json
- (HazardType)-[:HAS_RULE]->(Rule)                       config/hazard_research.json rules (label = 유형 이름)
- (Rule)-[:CITES]->(Claim)                               rules[].sources → 근거 카드 sources[]
- (Claim)-[:FROM_PASSAGE]->(Passage)                     카드 evidence.passage_index (PDF 카드만, 1부터)
- (Passage)-[:IN_DOCUMENT]->(Document)                   config/pdf_evidence.json documents
- (HazardType)-[:SHOWN_AS {engine, detail}]->(DisplayType)  config/hazard_display.json

올리지 않는 것
- PDF 본문. Passage에는 쪽·인쇄 쪽 표기·절·짧은 시작 문구만 둔다.
- W79-1, W79-2 카드.
- Criterion 분리, Parameter, provenance(K-2에서 검토 후 결정).

실행할 때마다 preview: true 노드를 모두 지운 뒤 MERGE로 다시 넣으므로 여러 번 돌려도 결과가 같다.
MERGE 키에 preview: true를 넣어 preview가 아닌 노드와는 섞이지 않는다.
접속 정보는 .env의 NEO4J_URI / NEO4J_USER(또는 NEO4J_USERNAME) / NEO4J_PASSWORD
(선택: NEO4J_DATABASE, 기본 neo4j)에서 읽고 출력하지 않는다.
neo4j 드라이버 없이 Aura의 HTTPS Query API(/db/<db>/query/v2)를 표준 라이브러리로 호출한다.

    python scripts/kg_preview_upload.py --dry-run   # 올릴 내용만 세어 보기(접속 안 함)
    python scripts/kg_preview_upload.py             # 지우고 다시 올리기
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
EXCLUDED_CARDS = {"W79-1", "W79-2"}  # 사용자 지시: 미리보기에 올리지 않는다
START_PHRASE_LIMIT = 40  # 구절 시작 문구는 짧게만


def load(name: str):
    return json.loads((CONFIG / name).read_text(encoding="utf-8"))


def short(text: str, limit: int = START_PHRASE_LIMIT) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def build_graph() -> tuple[dict[str, list[dict]], dict[str, list[dict]], list[str]]:
    """config JSON → (라벨별 노드, 관계별 연결, 경고)."""
    knowledge = load("hazard_knowledge.json")
    research = load("hazard_research.json")
    pdf = load("pdf_evidence.json")
    display = load("hazard_display.json")

    nodes: dict[str, list[dict]] = {}
    edges: dict[str, list[dict]] = {}
    warnings: list[str] = []

    def add_node(label: str, props: dict) -> None:
        nodes.setdefault(label, []).append(props)

    def add_edge(relation: str, source: str, target: str, **props) -> None:
        edges.setdefault(relation, []).append({"source": source, "target": target, "props": props})

    # 유형과 정의
    hazard_by_name: dict[str, str] = {}
    known = {item["id"]: item for item in knowledge["nodes"]}
    for item in knowledge["nodes"]:
        if item["kind"] == "HazardType":
            add_node("HazardType", {"id": item["id"], "name": item["name"]})
            hazard_by_name[item["name"]] = item["id"]
        elif item["kind"] == "Definition":
            add_node("Definition", {"id": item["id"], "text": item["text"]})
    for edge in knowledge["edges"]:
        if edge["relation"] == "HAS_DEFINITION" and edge["source"] in known and edge["target"] in known:
            add_edge("HAS_DEFINITION", edge["source"], edge["target"])

    # 문서와 구절(위치만)
    passage_ids: dict[tuple[str, int], str] = {}
    passage_cards: dict[str, list[str]] = {}
    subjects = pdf.get("passage_metadata", {})
    for document in pdf["documents"]:
        doc_id = f"document:{document['id']}"
        add_node("Document", {"id": doc_id, "code": document["id"], "title": document["title"],
                              "url": document.get("url") or document.get("download") or ""})
        for index, passage in enumerate(document["passages"], start=1):
            page, page_label, section, cards, start = passage[0], passage[1], passage[2], passage[3], passage[4]
            passage_id = f"passage:{document['id']}/{index}"  # 문서 안 몇 번째 구절(카드 번호와 다름)
            props = {"id": passage_id, "document": document["id"], "index": index, "page": page,
                     "page_label": str(page_label), "section": section, "start": short(start)}
            subject = subjects.get(f"PDF-{document['id']}-{index}", {}).get("subject")
            if subject:
                props["subject"] = subject
            add_node("Passage", props)
            add_edge("IN_DOCUMENT", passage_id, doc_id)
            passage_ids[(document["id"], index)] = passage_id
            passage_cards[passage_id] = list(cards)

    # 근거 카드
    cards = {card["id"]: card for card in research["sources"] if card["id"] not in EXCLUDED_CARDS}
    for card_id, card in cards.items():
        evidence = card.get("evidence") or {}
        add_node("Claim", {"id": f"claim:{card_id}", "code": card_id, "title": card.get("title", ""),
                           "kind": card.get("kind", ""), "claim": card.get("claim", ""),
                           "value": card.get("value", ""), "condition": card.get("condition", ""),
                           "limit": card.get("limit", ""), "location": card.get("location", ""),
                           "url": card.get("url", ""), "source_type": evidence.get("source_type", "")})
        if evidence.get("source_type") != "pdf":
            continue
        for index in evidence.get("passage_index", []):
            passage_id = passage_ids.get((evidence["document_id"], index))
            if passage_id is None:
                warnings.append(f"{card_id}: {evidence['document_id']} {index}번 구절이 pdf_evidence.json에 없음")
                continue
            if card_id not in passage_cards[passage_id]:
                warnings.append(f"{card_id}: {passage_id} 구절의 카드 목록에 없음(카드 쪽 연결로 올림)")
            add_edge("FROM_PASSAGE", f"claim:{card_id}", passage_id)

    # 규칙
    for rule in research["rules"]:
        rule_id = f"rule:{rule['id']}"
        add_node("Rule", {"id": rule_id, "code": rule["id"], "label": rule["label"], "kind": rule.get("kind", ""),
                          "method": rule.get("method", ""), "bounds": rule.get("bounds", ""),
                          "limit": rule.get("limit", "")})
        hazard_id = hazard_by_name.get(rule["label"])
        if hazard_id is None:
            warnings.append(f"{rule['id']}: '{rule['label']}' 유형이 hazard_knowledge.json에 없음")
        else:
            add_edge("HAS_RULE", hazard_id, rule_id)
        for card_id in rule.get("sources", []):
            if card_id in EXCLUDED_CARDS:
                continue
            if card_id not in cards:
                warnings.append(f"{rule['id']}: {card_id} 카드가 hazard_research.json sources에 없음")
                continue
            add_edge("CITES", rule_id, f"claim:{card_id}")

    # 표시 유형(엔진 유형 → 화면에 보이는 이름)
    tables = [("default", display.get("default", {}))]
    tables += [(engine, table) for engine, table in display.get("engines", {}).items()]
    display_names: set[str] = set()
    for engine, table in tables:
        for engine_type, entry in table.items():
            hazard_id = hazard_by_name.get(engine_type)
            if hazard_id is None:
                warnings.append(f"hazard_display.json {engine}: '{engine_type}' 유형이 없음")
                continue
            for name in entry.get("display", []):
                display_names.add(name)
                add_edge("SHOWN_AS", hazard_id, f"display:{name}", engine=engine, detail=entry.get("detail", ""))
    for name in sorted(display_names):
        add_node("DisplayType", {"id": f"display:{name}", "name": name})

    return nodes, edges, warnings


# 관계 → (출발 라벨, 도착 라벨)
ENDPOINTS = {
    "HAS_DEFINITION": ("HazardType", "Definition"),
    "HAS_RULE": ("HazardType", "Rule"),
    "CITES": ("Rule", "Claim"),
    "FROM_PASSAGE": ("Claim", "Passage"),
    "IN_DOCUMENT": ("Passage", "Document"),
    "SHOWN_AS": ("HazardType", "DisplayType"),
}


class Aura:
    """Neo4j HTTPS Query API. 접속 정보는 객체 밖으로 내보내지 않는다."""

    def __init__(self, env: dict[str, str]):
        uri = env.get("NEO4J_URI", "").strip()
        user = (env.get("NEO4J_USER") or env.get("NEO4J_USERNAME") or "").strip()
        password = env.get("NEO4J_PASSWORD", "")
        missing = [key for key, value in (("NEO4J_URI", uri), ("NEO4J_USER", user), ("NEO4J_PASSWORD", password))
                   if not value]
        if missing:
            raise SystemExit(f".env에 {', '.join(missing)} 값이 없습니다.")
        host = uri.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        database = (env.get("NEO4J_DATABASE") or "neo4j").strip()
        self._url = f"https://{host}/db/{database}/query/v2"
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json",
                         "Accept": "application/json"}

    def run(self, statement: str, **parameters) -> dict:
        body = json.dumps({"statement": statement, "parameters": parameters, "includeCounters": True}).encode()
        request = urllib.request.Request(self._url, data=body, headers=self._headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as error:
            try:
                errors = json.loads(error.read().decode("utf-8")).get("errors", [])
            except (ValueError, OSError):
                errors = []
            detail = "; ".join(f"{item.get('code')}: {item.get('message')}" for item in errors) or error.reason
            raise SystemExit(f"Neo4j 요청 실패(HTTP {error.code}): {detail}") from None
        except urllib.error.URLError as error:
            raise SystemExit(f"Neo4j에 접속하지 못했습니다({type(error.reason).__name__}). "
                             "Aura 콘솔에서 인스턴스가 일시정지됐는지 확인해 주세요.") from None


def upload(aura: Aura, nodes: dict[str, list[dict]], edges: dict[str, list[dict]]) -> dict:
    deleted = aura.run("MATCH (n {preview: true}) DETACH DELETE n RETURN count(n) AS deleted")
    for label, rows in nodes.items():  # 라벨은 코드 안의 고정 이름만 쓴다
        aura.run(f"UNWIND $rows AS row MERGE (n:{label} {{id: row.id, preview: true}}) SET n += row", rows=rows)
    for relation, rows in edges.items():
        start, end = ENDPOINTS[relation]
        key = " {engine: row.props.engine}" if relation == "SHOWN_AS" else ""  # 엔진별 표시는 따로 둔다
        aura.run(f"UNWIND $rows AS row "
                 f"MATCH (a:{start} {{id: row.source, preview: true}}) "
                 f"MATCH (b:{end} {{id: row.target, preview: true}}) "
                 f"MERGE (a)-[r:{relation}{key}]->(b) SET r += row.props", rows=rows)
    counts = aura.run("MATCH (n {preview: true}) RETURN labels(n)[0] AS label, count(*) AS count ORDER BY label")
    links = aura.run("MATCH ({preview: true})-[r]->({preview: true}) "
                     "RETURN type(r) AS relation, count(*) AS count ORDER BY relation")
    return {"deleted": deleted, "nodes": counts, "edges": links}


def rows_of(result: dict) -> list[list]:
    return result.get("data", {}).get("values", [])


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="접속하지 않고 올릴 노드·관계 수만 출력")
    args = parser.parse_args()

    nodes, edges, warnings = build_graph()
    for relation, rows in edges.items():  # 같은 연결이 두 번 들어가지 않게(MERGE라 결과는 같지만 수를 맞춘다)
        unique = {json.dumps(row, sort_keys=True, ensure_ascii=False): row for row in rows}
        edges[relation] = list(unique.values())
    print("올릴 노드:", dict(Counter({label: len(rows) for label, rows in nodes.items()})))
    print("올릴 관계:", dict(Counter({relation: len(rows) for relation, rows in edges.items()})))
    for warning in warnings:
        print("주의:", warning)
    if args.dry_run:
        return 0

    from dotenv import dotenv_values  # requirements.txt의 python-dotenv

    aura = Aura({key: value or "" for key, value in dotenv_values(ROOT / ".env").items()})
    result = upload(aura, nodes, edges)
    deleted = rows_of(result["deleted"])
    print("지운 기존 preview 노드:", deleted[0][0] if deleted else 0)
    print("Neo4j preview 노드:", {label: count for label, count in rows_of(result["nodes"])})
    print("Neo4j preview 관계:", {relation: count for relation, count in rows_of(result["edges"])})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
