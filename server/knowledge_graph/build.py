"""지식그래프 스냅샷 만들기(명세 13 §2·§3, K-2).

원본(git으로 관리)
  config/kg_mapping.yaml        사람이 정한 연결: 기준·파라미터와 provenance, 근거 역할, 비교 방향, 수식, 가정
  config/hazard_knowledge.json  위험 유형·정의·코드 출처
  config/hazard_research.json   규칙·근거 카드
  config/pdf_evidence.json      PDF 문서·구절(위치만)
  config/hazard_display.json    표시 유형
  엔진 버전별 config.py          LABEL_* 유형 목록, PSEConfig·ViewingConfig 필드 이름(ast로 읽고 실행하지 않는다)
결과
  config/kg_snapshot.json       노드·엣지 목록. json 백엔드와 Neo4j 동기화(kg_sync.py)는 이 파일만 읽는다.

원본끼리 맞지 않으면 KGBuildError로 멈춘다. 규칙 출처에 있지만 기준에 잇지 않은 카드는 실패가 아니라
report.unlinked_claims로만 알린다(규칙 단위 참고로 이은 카드도 기준에는 잇지 않았으므로 함께 적는다).
파라미터 값은 K-3에서 넣는다.
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

import yaml

from server.hazard_subtitles.research_graph import ResearchGraph
from shared.config import PROJECT_ROOT

MAPPING_FILE = "config/kg_mapping.yaml"
SNAPSHOT_FILE = "config/kg_snapshot.json"
JSON_SOURCES = {
    "knowledge": "config/hazard_knowledge.json",
    "research": "config/hazard_research.json",
    "pdf": "config/pdf_evidence.json",
    "display": "config/hazard_display.json",
}
PROVENANCE = ("standard_as_is", "standard_interpreted", "lumi_design")
COMBINE = ("all", "any")
# 사용자 지시: 매핑하지 않고 그래프에도 넣지 않는다(출처 유형이 없고 옛 Notion 카드 필드가 남아 있다).
EXCLUDED_CLAIMS = ("W79-1", "W79-2")
PHRASE_LIMIT = 40  # 구절 시작·끝 문구는 위치를 찾는 짧은 문구만 넣는다(본문을 올리지 않는다)
CRITERION_KEYS = {"id", "text", "parameters", "provenance", "combine", "claims", "reference", "contrast",
                  "formulas", "added_from", "note"}
RULE_KEYS = {"criteria", "reference", "added_sources", "unlinked"}
PARAMETER_KEYS = {"op", "unit", "metrics", "assumes", "sources"}
NO_REASON = "이유를 적지 않음"


class KGBuildError(ValueError):
    """원본끼리 맞지 않는다. problems에 문제를 하나씩 담는다."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("지식그래프 원본 검증 실패:\n" + "\n".join(f"- {p}" for p in self.problems))


def short(text, limit=PHRASE_LIMIT):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def load_mapping(root=PROJECT_ROOT):
    return yaml.safe_load((Path(root) / MAPPING_FILE).read_text(encoding="utf-8"))


def load_sources(root=PROJECT_ROOT):
    return {key: json.loads((Path(root) / path).read_text(encoding="utf-8")) for key, path in JSON_SOURCES.items()}


# ---------------------------------------------------------------------------------------------------------
# 엔진 config.py 읽기(실행하지 않음)

def _class_fields(tree, name):
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return [stmt.target.id for stmt in node.body
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)]
    return None


def defined_symbols(path):
    """모듈의 함수·클래스와 메서드 이름(`Class.method`)."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.add(node.name)
            names.update(f"{node.name}.{item.name}" for item in node.body
                         if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return names


def read_engine(config_path, label_prefix="LABEL_"):
    """엔진 config.py → LABEL_* 문자열 상수(파일 순서), PSEConfig·ViewingConfig 필드 이름."""
    tree = ast.parse(Path(config_path).read_text(encoding="utf-8"))
    labels = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        else:
            continue
        if (isinstance(target, ast.Name) and target.id.startswith(label_prefix)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            labels[target.id] = node.value.value
    return {"labels": labels, "pse_fields": _class_fields(tree, "PSEConfig"),
            "viewing_fields": _class_fields(tree, "ViewingConfig")}


# ---------------------------------------------------------------------------------------------------------

class _Graph:
    def __init__(self, problems):
        self.nodes = {}
        self.edges = {}
        self.problems = problems

    def node(self, node_id, node_label, /, **props):
        # 노드 라벨(Neo4j 라벨)과 HazardType의 label 속성(한글 이름)은 다르다.
        props = {key: value for key, value in props.items() if value not in (None, "", [], {})}
        record = {"id": node_id, "label": node_label, "props": props}
        if node_id in self.nodes and self.nodes[node_id] != record:
            self.problems.append(f"노드 id가 겹칩니다: {node_id}")
        self.nodes[node_id] = record
        return node_id

    def edge(self, kind, source, target, /, **props):
        props = {key: value for key, value in props.items() if value not in (None, "")}
        key = (kind, source, target, json.dumps(props, ensure_ascii=False, sort_keys=True))
        self.edges[key] = {"type": kind, "source": source, "target": target, "props": props}


def build_snapshot(root=PROJECT_ROOT, mapping=None, sources=None):
    """원본을 검증하고 병합한 스냅샷(dict). 같은 원본이면 항상 같은 결과다(시각·경로를 넣지 않는다)."""
    root = Path(root)
    mapping = load_mapping(root) if mapping is None else mapping
    sources = load_sources(root) if sources is None else sources
    knowledge, research, pdf, display = (sources[key] for key in ("knowledge", "research", "pdf", "display"))
    problems = []
    g = _Graph(problems)

    # 1. 위험 유형·정의·코드 출처(hazard_knowledge.json 그대로)
    hazard_ids = {}
    for item in knowledge["nodes"]:
        if item["kind"] == "HazardType":
            hazard_ids[item["name"]] = item["id"]
            g.node(item["id"], "HazardType", label=item["name"])
        else:
            g.node(item["id"], item["kind"], **{k: v for k, v in item.items() if k not in ("id", "kind")})
    for edge in knowledge["edges"]:
        g.edge(edge["relation"], edge["source"], edge["target"])

    # 2. 엔진 버전과 버전별 유형 목록(LABEL_*)
    type_rule = mapping["hazard_types"]
    engines = {}
    for name, info in mapping["engines"].items():
        path = root / info["config"]
        if not path.is_file():
            problems.append(f"엔진 {name}: {info['config']} 파일이 없습니다")
            continue
        engine = read_engine(path, type_rule["label_prefix"])
        if engine["pse_fields"] is None or engine["viewing_fields"] is None:
            problems.append(f"엔진 {name}: PSEConfig 또는 ViewingConfig를 찾지 못했습니다")
            continue
        types = [label for const, label in engine["labels"].items() if const not in type_rule["exclude"]]
        for label in types:
            if label not in hazard_ids:
                problems.append(f"엔진 {name}: '{label}' 유형이 {JSON_SOURCES['knowledge']}에 없습니다")
        engine.update(folder=path.parent, types=[t for t in types if t in hazard_ids])
        engines[name] = engine
        engine_id = g.node(f"engine:{name}", "EngineVersion", name=name, model_id=info.get("model_id"),
                           display_label=info.get("label"), repository=info.get("repository"),
                           commit=info.get("commit"), path=info.get("path"), config=info["config"])
        for label in engine["types"]:
            g.edge("CHECKS", engine_id, hazard_ids[label])
        same = info.get("same_config")
        if same:
            copy = root / same
            if not copy.is_file():
                problems.append(f"엔진 {name}: same_config {same} 파일이 없습니다")
            elif read_engine(copy, type_rule["label_prefix"])["pse_fields"] != engine["pse_fields"]:
                problems.append(f"엔진 {name}: {same}의 PSEConfig 필드가 다릅니다")
    for name, info in mapping["engines"].items():
        base = info.get("changed_from")
        if base and base not in mapping["engines"]:
            problems.append(f"엔진 {name}: changed_from {base}가 engines에 없습니다")

    # 3. 문서와 구절(위치 정보만)
    for doc in pdf["documents"]:
        doc_id = g.node(f"document:{doc['id']}", "Document", code=doc["id"], title=doc["title"],
                        filename=doc["filename"], sha256=doc["sha256"], url=doc.get("url") or doc.get("download"),
                        download=doc.get("download"), source_type="pdf")
        for index, (page, printed, section, _cards, start, end) in enumerate(doc["passages"], start=1):
            subject = pdf.get("passage_metadata", {}).get(f"PDF-{doc['id']}-{index}", {}).get("subject")
            passage_id = g.node(f"passage:{doc['id']}#{index}", "Passage", document=doc["id"], index=index,
                                pdf_page=page, printed_page=str(printed), section=section,
                                start=short(start), end=short(end), subject=subject)
            g.edge("IN", passage_id, doc_id)
    for code, doc in (mapping.get("documents") or {}).items():
        g.node(f"document:{code}", "Document", code=code, **doc)

    # 4. 근거 카드(W79-1·2 제외)
    links = ResearchGraph(research, pdf.get("passage_metadata", {}), pdf["documents"])
    cards = {card["id"]: card for card in research["sources"]}
    documents = {doc["id"]: doc for doc in pdf["documents"]}
    for card_id, card in cards.items():
        if card_id in EXCLUDED_CLAIMS:
            continue
        evidence = card.get("evidence") or {}
        link = links.source_link(card_id)
        claim_id = g.node(f"claim:{card_id}", "Claim", code=card_id, title=card["title"], kind=card.get("kind"),
                          claim=card.get("claim"), value=card.get("value"), condition=card.get("condition"),
                          limit=card.get("limit"), location=card.get("location"),
                          source_type=evidence.get("source_type"), source_title=link["title"],
                          source_url=link["url"], retrieved=evidence.get("retrieved"),
                          repository=evidence.get("repository"), commit=evidence.get("commit"),
                          code_path=evidence.get("path"), code_lines=evidence.get("lines"))
        if evidence.get("source_type") == "pdf":
            doc = documents.get(evidence["document_id"])
            for index in evidence["passage_index"]:
                if doc is None or not 1 <= index <= len(doc["passages"]):
                    problems.append(f"{card_id}: {evidence['document_id']} {index}번 구절이 없습니다")
                    continue
                g.edge("CITES", claim_id, f"passage:{doc['id']}#{index}")

    # 5. 규칙
    rules = {rule["id"]: rule for rule in research["rules"]}
    mapped = mapping["rules"]
    for rule_id in sorted(rules.keys() - mapped.keys()):
        problems.append(f"규칙 {rule_id}가 {MAPPING_FILE}에 없습니다")
    for rule_id in sorted(mapped.keys() - rules.keys()):
        problems.append(f"{MAPPING_FILE}의 규칙 {rule_id}가 {JSON_SOURCES['research']}에 없습니다")
    for rule_id, rule in rules.items():
        node_id = g.node(f"rule:{rule_id}", "Rule", code=rule_id, hazard=rule["label"], kind=rule.get("kind"),
                         method=rule.get("method"), bounds=rule.get("bounds"), limit=rule.get("limit"))
        if rule["label"] not in hazard_ids:
            problems.append(f"규칙 {rule_id}: '{rule['label']}' 유형이 {JSON_SOURCES['knowledge']}에 없습니다")
        else:
            g.edge("DETECTED_BY", hazard_ids[rule["label"]], node_id)
        for component in rule.get("components", []):
            g.edge("COMBINES", node_id, f"rule:{component}")
        for card_id in rule["sources"]:
            if card_id not in cards:
                problems.append(f"규칙 {rule_id}: 출처 카드 {card_id}가 없습니다")

    # 6. 측정값·가정·수식
    for name, text in mapping["metrics"].items():
        g.node(f"metric:{name}", "Metric", name=name, text=text)
    for key, item in mapping["assumptions"].items():
        g.node(f"assumption:{key}", "Assumption", name=key, text=item["text"], viewing_fields=item["viewing_fields"])
        for engine_name, engine in engines.items():
            for field in item["viewing_fields"]:
                if field not in engine["viewing_fields"]:
                    problems.append(f"가정 {key}: {engine_name} ViewingConfig에 {field}가 없습니다")
    formulas = mapping["formulas"]
    for key, item in formulas.items():
        applies = item.get("engines") or list(engines)
        for engine_name in applies:
            if engine_name not in engines:
                problems.append(f"수식 {key}: 엔진 {engine_name}이 없습니다")
                continue
            code_file = engines[engine_name]["folder"] / item["code"]["file"]
            if not code_file.is_file():
                problems.append(f"수식 {key}: {engine_name}에 {item['code']['file']}이 없습니다")
            elif item["code"]["symbol"] not in defined_symbols(code_file):
                problems.append(f"수식 {key}: {engine_name} {item['code']['file']}에 {item['code']['symbol']}이 없습니다")
        g.node(f"formula:{key}", "Formula", name=key, latex=item["latex"], text=item["text"],
               code_file=item["code"]["file"], code_symbol=item["code"]["symbol"], engines=item.get("engines"))

    # 7. 파라미터(엔진 버전별 노드). 값은 K-3에서 PSEConfig 기본값으로 넣는다.
    parameters = mapping["parameters"]
    constants = mapping.get("not_criteria") or {}
    documents_known = {f"document:{doc['id']}" for doc in pdf["documents"]}
    documents_known |= {f"document:{code}" for code in mapping.get("documents") or {}}
    for name in sorted(parameters.keys() & constants.keys()):
        problems.append(f"파라미터 {name}이 parameters와 not_criteria에 함께 있습니다")
    all_fields = set().union(*(engine["pse_fields"] for engine in engines.values())) if engines else set()
    for name in sorted(all_fields - parameters.keys() - constants.keys()):
        problems.append(f"PSEConfig 필드 {name}이 {MAPPING_FILE}에 없습니다(parameters나 not_criteria에 넣으세요)")
    for name in sorted((parameters.keys() | constants.keys()) - all_fields):
        problems.append(f"{MAPPING_FILE}의 파라미터 {name}이 어느 엔진 PSEConfig에도 없습니다")
    for name, spec in parameters.items():
        for key in sorted(spec.keys() - PARAMETER_KEYS):
            problems.append(f"파라미터 {name}: 알 수 없는 항목 {key}")
        if spec.get("op") not in mapping["ops"]:
            problems.append(f"파라미터 {name}: 비교 방향 {spec.get('op')!r}이 ops에 없습니다")
        for metric in spec.get("metrics") or []:
            if metric not in mapping["metrics"]:
                problems.append(f"파라미터 {name}: 측정값 {metric}이 metrics에 없습니다")
        for assumption in spec.get("assumes") or []:
            if assumption not in mapping["assumptions"]:
                problems.append(f"파라미터 {name}: 가정 {assumption}이 assumptions에 없습니다")
        for doc in spec.get("sources") or []:
            if f"document:{doc}" not in documents_known:
                problems.append(f"파라미터 {name}: 출처 문서 {doc}가 없습니다")
    for engine_name, engine in engines.items():
        for field in engine["pse_fields"]:
            node_id = f"parameter:{engine_name}:{field}"
            if field in parameters:
                spec = parameters[field]
                g.node(node_id, "Parameter", name=field, engine=engine_name, op=spec.get("op"),
                       unit=spec.get("unit"), criterion=True)
                for metric in spec.get("metrics") or []:
                    g.edge("CHECKED_BY", node_id, f"metric:{metric}")
                for assumption in spec.get("assumes") or []:
                    g.edge("ASSUMES", node_id, f"assumption:{assumption}")
                for doc in spec.get("sources") or []:
                    g.edge("SOURCED_FROM", node_id, f"document:{doc}")
            elif field in constants:
                g.node(node_id, "Parameter", name=field, engine=engine_name, note=constants[field], criterion=False)
            else:
                continue
            g.edge("IN_ENGINE", node_id, f"engine:{engine_name}")

    # 8. 기준(규칙 → 기준 → 파라미터·근거 카드·수식)
    roles = mapping["claim_roles"]
    unlinked_report, added, added_sources, used = [], [], [], set()
    for rule_id, rule_map in mapped.items():
        rule = rules.get(rule_id)
        if rule is None:
            continue
        for key in sorted(rule_map.keys() - RULE_KEYS):
            problems.append(f"규칙 {rule_id}: 알 수 없는 항목 {key}")
        checking = [name for name, engine in engines.items() if rule["label"] in engine["types"]]
        if engines and not checking:
            problems.append(f"규칙 {rule_id}: '{rule['label']}' 유형을 검사하는 엔진이 없습니다")
        # 규칙 출처 = hazard_research.json의 sources + 사용자 결정으로 더한 카드(원본 JSON은 고치지 않는다)
        extra = rule_map.get("added_sources") or {}
        for card_id, reason in extra.items():
            if card_id not in cards or card_id in EXCLUDED_CLAIMS:
                problems.append(f"규칙 {rule_id}: added_sources의 {card_id}는 쓸 수 있는 카드가 아닙니다")
            elif card_id in rule["sources"]:
                problems.append(f"규칙 {rule_id}: added_sources의 {card_id}는 이미 규칙 출처에 있습니다")
            elif not reason:
                problems.append(f"규칙 {rule_id}: added_sources의 {card_id}에 이유가 없습니다")
            else:
                added_sources.append({"rule": rule_id, "claim": card_id, "reason": reason})
        allowed = [*rule["sources"], *(card_id for card_id in extra if card_id in cards)]
        linked, seen = set(), set()
        for criterion in rule_map["criteria"]:
            cid = criterion["id"]
            if not cid.startswith(f"{rule_id}.") or cid in seen:
                problems.append(f"기준 id {cid}는 '{rule_id}.'로 시작하고 겹치지 않아야 합니다")
            seen.add(cid)
            for key in sorted(criterion.keys() - CRITERION_KEYS):
                problems.append(f"기준 {cid}: 알 수 없는 항목 {key}")
            params = criterion.get("parameters") or {}
            if params and "provenance" in criterion:
                problems.append(f"기준 {cid}: 파라미터가 있으면 provenance는 파라미터마다 적습니다")
            if not params and criterion.get("provenance") not in PROVENANCE:
                problems.append(f"기준 {cid}: 파라미터가 없으면 provenance(세 분류 중 하나)가 필요합니다")
            combine = criterion.get("combine", "all")
            if combine not in COMBINE:
                problems.append(f"기준 {cid}: combine {combine!r}은 all 또는 any여야 합니다")
            node_id = g.node(f"criterion:{cid}", "Criterion", code=cid, rule=rule_id, text=criterion["text"],
                             combine=combine if len(params) > 1 else None, provenance=criterion.get("provenance"),
                             added_from=criterion.get("added_from"), note=criterion.get("note"))
            g.edge("HAS_CRITERION", f"rule:{rule_id}", node_id)
            if criterion.get("added_from"):
                added.append({"criterion": cid, "added_from": criterion["added_from"]})
            for name, provenance in params.items():
                if name not in parameters:
                    problems.append(f"기준 {cid}: 파라미터 {name}이 parameters에 없습니다")
                    continue
                if provenance not in PROVENANCE:
                    problems.append(f"기준 {cid}: {name}의 provenance {provenance!r}가 세 분류 중 하나가 아닙니다")
                used.add(name)
                for engine_name in checking:
                    if name not in engines[engine_name]["pse_fields"]:
                        problems.append(f"기준 {cid}: {engine_name}이 '{rule['label']}'를 검사하는데 {name}이 없습니다")
                    else:
                        g.edge("IMPLEMENTED_AS", node_id, f"parameter:{engine_name}:{name}", provenance=provenance)
            role_of = {}
            for key, role in roles.items():
                for card_id in criterion.get(key) or []:
                    if card_id in role_of:
                        problems.append(f"기준 {cid}: {card_id}가 두 역할에 함께 있습니다")
                    elif card_id in EXCLUDED_CLAIMS:
                        problems.append(f"기준 {cid}: {card_id}는 매핑하지 않는 카드입니다")
                    elif card_id not in allowed:
                        problems.append(f"기준 {cid}: {card_id}가 규칙 {rule_id}의 출처에 없습니다")
                    else:
                        g.edge("SUPPORTED_BY", node_id, f"claim:{card_id}", role=role)
                        linked.add(card_id)
                    role_of[card_id] = role
            for formula in criterion.get("formulas") or []:
                if formula not in formulas:
                    problems.append(f"기준 {cid}: 수식 {formula}이 formulas에 없습니다")
                    continue
                limited = formulas[formula].get("engines")
                if limited and checking and not set(limited) & set(checking):
                    problems.append(f"기준 {cid}: 수식 {formula}의 엔진이 이 유형을 검사하지 않습니다")
                g.edge("EXPRESSED_BY", node_id, f"formula:{formula}")
        # 규칙 단위 참고 근거: (:Rule)-[:SUPPORTED_BY {role: reference, note}]->(:Claim). 기준에는 잇지 않는다.
        rule_refs = rule_map.get("reference") or {}
        for card_id, reason in rule_refs.items():
            if card_id in EXCLUDED_CLAIMS:
                problems.append(f"규칙 {rule_id}: {card_id}는 매핑하지 않는 카드입니다")
            elif card_id not in allowed:
                problems.append(f"규칙 {rule_id}: reference의 {card_id}가 규칙 출처에 없습니다")
            elif card_id in linked:
                problems.append(f"규칙 {rule_id}: {card_id}가 규칙 reference와 기준에 함께 있습니다")
            elif not reason:
                problems.append(f"규칙 {rule_id}: reference의 {card_id}에 이유가 없습니다")
            else:
                g.edge("SUPPORTED_BY", f"rule:{rule_id}", f"claim:{card_id}", role=roles["reference"], note=reason)
        for card_id in extra:
            if card_id in cards and card_id not in linked and card_id not in rule_refs:
                problems.append(f"규칙 {rule_id}: added_sources의 {card_id}를 어느 기준·규칙에도 잇지 않았습니다")
        reasons = rule_map.get("unlinked") or {}
        for card_id in reasons:
            if card_id not in rule["sources"]:
                problems.append(f"규칙 {rule_id}: unlinked의 {card_id}가 규칙 출처에 없습니다")
            elif card_id in linked or card_id in rule_refs:
                problems.append(f"규칙 {rule_id}: {card_id}가 unlinked인데 기준이나 규칙에 연결돼 있습니다")
        for card_id in rule["sources"]:
            if card_id in linked:
                continue
            entry = {"rule": rule_id, "claim": card_id, "in_graph": card_id not in EXCLUDED_CLAIMS}
            if card_id in rule_refs:
                entry.update(rule_role=roles["reference"], reason=rule_refs[card_id])
            else:
                entry["reason"] = reasons.get(card_id, NO_REASON)
            unlinked_report.append(entry)

    # 9. 표시 유형(엔진 버전별로 합친 표, 그 버전이 검사하는 유형만)
    known_types = set(hazard_ids)
    for table_name, table in [("default", display["default"]), *display.get("engines", {}).items()]:
        for engine_type in table:
            if engine_type not in known_types:
                problems.append(f"{JSON_SOURCES['display']} {table_name}: '{engine_type}' 유형이 없습니다")
    for engine_name, engine in engines.items():
        table = dict(display["default"])
        table.update(display.get("engines", {}).get(engine_name, {}))
        for engine_type, entry in table.items():
            if engine_type not in engine["types"]:
                continue
            for shown in entry.get("display", []):
                g.node(f"display:{shown}", "DisplayType", name=shown)
                g.edge("SHOWN_AS", hazard_ids[engine_type], f"display:{shown}", engine=engine_name,
                       detail=entry.get("detail"))

    # 10. 엣지 끝점
    for edge in g.edges.values():
        for end in ("source", "target"):
            if edge[end] not in g.nodes:
                problems.append(f"{edge['type']} 엣지의 {end} {edge[end]} 노드가 없습니다")

    if problems:
        raise KGBuildError(dict.fromkeys(problems))

    nodes = sorted(g.nodes.values(), key=lambda n: (n["label"], n["id"]))
    edges = sorted(g.edges.values(), key=lambda e: (e["type"], e["source"], e["target"],
                                                     json.dumps(e["props"], ensure_ascii=False, sort_keys=True)))
    report = {
        "unlinked_claims": unlinked_report,
        "parameters_without_criteria": sorted(constants) + sorted(set(parameters) - used - set(constants)),
        "added_criteria": added,
        "added_sources": added_sources,
        "engines": {name: {"hazard_types": engine["types"], "parameters": len(engine["pse_fields"])}
                    for name, engine in engines.items()},
        "counts": {"nodes": dict(sorted(Counter(n["label"] for n in nodes).items())),
                   "edges": dict(sorted(Counter(e["type"] for e in edges).items()))},
    }
    return {
        "_comment": "scripts/kg_build.py가 만든 파일이다. 직접 고치지 말고 sources의 원본을 고친 뒤 다시 만든다.",
        "schema_version": 1,
        "mapping_status": mapping.get("status"),
        "sources": [MAPPING_FILE, *JSON_SOURCES.values(), *(info["config"] for info in mapping["engines"].values())],
        "nodes": nodes,
        "edges": edges,
        "report": report,
    }


def render(snapshot):
    """사람이 diff로 읽기 쉽게: 노드·엣지는 한 줄에 하나."""
    parts = []
    for key, value in snapshot.items():
        if key in ("nodes", "edges"):
            rows = ",\n".join("  " + json.dumps(item, ensure_ascii=False, sort_keys=True) for item in value)
            parts.append(f" {json.dumps(key)}: [\n{rows}\n ]")
        else:
            text = json.dumps(value, ensure_ascii=False, indent=1).replace("\n", "\n ")
            parts.append(f" {json.dumps(key)}: {text}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def load_snapshot(root=PROJECT_ROOT):
    return json.loads((Path(root) / SNAPSHOT_FILE).read_text(encoding="utf-8"))


def summary_lines(snapshot):
    report = snapshot["report"]
    lines = [f"노드 {len(snapshot['nodes'])}개, 엣지 {len(snapshot['edges'])}개 (매핑 상태: {snapshot['mapping_status']})"]
    for name, engine in report["engines"].items():
        lines.append(f"  {name}: 유형 {len(engine['hazard_types'])}종, PSEConfig 필드 {engine['parameters']}개")
    lines.append(f"기준에 연결되지 않은 카드 {len(report['unlinked_claims'])}장")
    for item in report["unlinked_claims"]:
        where = "" if item["in_graph"] else " (그래프에 넣지 않음)"
        if item.get("rule_role"):
            where += f" (규칙 단위 {item['rule_role']}로 연결)"
        lines.append(f"  {item['rule']} {item['claim']}{where}: {item['reason']}")
    lines.append(f"규칙 출처 밖에서 더한 카드 {len(report['added_sources'])}장")
    for item in report["added_sources"]:
        lines.append(f"  {item['rule']} {item['claim']}: {item['reason']}")
    lines.append(f"기준이 아닌 파라미터: {', '.join(report['parameters_without_criteria']) or '없음'}")
    lines.append(f"bounds 밖에서 보충한 기준 {len(report['added_criteria'])}개")
    return lines
