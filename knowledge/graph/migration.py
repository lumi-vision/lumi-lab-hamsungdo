"""Offline P1 seed. Extend a verified V2.5 snapshot without changing the approved files."""

from copy import deepcopy
from hashlib import sha256
import json

from .graph import MemoryGraph


def p1_seed(snapshot, sources):
    """Deterministic input for kg_sync.plan. Validate the round trip before any driver is opened."""
    seed = deepcopy(snapshot)
    data = sources["knowledge"]
    research, pdf = sources["research"], sources["pdf"]
    props = {node["id"]: node["props"] for node in seed["nodes"]}
    metadata = {k: data[k] for k in ("schema_version", "knowledge_version", "scope")}
    metadata.update(
        revision=1, source_digest=sha256(json.dumps(
            [snapshot, data, research, pdf], ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
        definition_ids=[n["id"] for n in data["nodes"]],
        rule_ids=[r["id"] for r in research["rules"]],
        claim_ids=[c["id"] for c in research["sources"]],
        document_ids=[d["id"] for d in pdf["documents"]],
    )
    seed["nodes"].append({"id": "knowledge:approved", "label": "KnowledgeSet", "props": metadata})
    for rule in research["rules"]:
        target = props["rule:" + rule["id"]]
        # SUPPORTED_BY also includes mapping-only references. Keep the original search list separate.
        target["answer_sources"] = list(rule["sources"])
        if "components" in rule:
            target["components"] = list(rule["components"])
    for card in research["sources"]:
        target = props["claim:" + card["id"]]
        target["original_url"] = card["url"]
        evidence = card["evidence"]
        if evidence["source_type"] == "web_snapshot":
            target["web_section"] = evidence["section"]
            for key in ("snapshot", "sha256"):
                if evidence[key] is not None:
                    target[key] = evidence[key]
    for doc in pdf["documents"]:
        code = doc["id"]
        props["document:" + code]["passage_count"] = len(doc["passages"])
        for i, row in enumerate(doc["passages"], 1):
            target = props[f"passage:{code}#{i}"]
            prefix = f"PDF-{code}-{i}"
            scope = pdf["passage_metadata"].get(prefix, {})
            target["index_prefix"] = prefix
            target["card_ids"] = list(row[3])
            target["scope_mode"] = "restricted" if "rules" in scope else "inherited"
            if "rules" in scope:
                target["allowed_rules"] = list(scope["rules"])
            if not row[5]:
                target["end"] = ""
    memory = MemoryGraph(seed)
    definitions = memory.definitions().model_dump()
    if definitions["nodes"] != data["nodes"] or definitions["edges"] != data["edges"]:
        raise ValueError("정의 또는 출처 순서가 원본과 다릅니다.")
    graph = memory.research()
    if (list(graph.rules.values()) != research["rules"] or list(graph.cards.values()) != research["sources"]
            or graph.passage_metadata != pdf["passage_metadata"]):
        raise ValueError("규칙·카드·구절 검색 범위가 원본과 다릅니다.")
    for doc in pdf["documents"]:
        actual = graph.documents[doc["id"]]
        if any(actual[k] != v for k, v in doc.items() if k != "passages"):
            raise ValueError(f"문서 출처가 원본과 다릅니다: {doc['id']}")
        for a, b in zip(actual["passages"], doc["passages"], strict=True):
            # Long extraction anchors stay in the offline manifest. The KG stores short locations only.
            if a[:4] != b[:4]:
                raise ValueError(f"페이지·절·카드 연결이 원본과 다릅니다: {doc['id']}")
    return seed
