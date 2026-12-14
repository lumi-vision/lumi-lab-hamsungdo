"""LUMI V3 단계 A 전용 — 제한적 V2.5 기준선 반영 CLI.

기존 scripts/knowledge/kg_sync.py의 삭제 포함 쓰기 경로를 사용하지 않는다.
승인된 4가지 V2.5 차이만 단일 트랜잭션으로 반영하며, 예상 밖 데이터나 값 불일치가 있으면 즉시 중단한다.

승인 범위(고정):
- 구절 노드 1개 추가: passage:W79#14
- 관계 2개 추가: claim:W79-10 -CITES-> passage:W79#14 (seq 89), passage:W79#14 -IN-> document:W79 (seq 418)
- 승인 속성 81개 CAS 갱신: CodeSymbol.file 75건, EngineVersion.config 2건, claim:W79-7 4건
- 관계 seq 492개 CAS 갱신: seq +1/+2 이동

기존 노드·관계 삭제(DELETE/REMOVE) 및 전체 속성 덮어쓰기(SET n = / SET r =)를 금지한다.
트랜잭션 커밋 전 내부 목표 상태 해시를 대조하고 불일치 시 롤백한다.
"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import kg_sync  # noqa: E402
import p1_migrate  # noqa: E402
from knowledge.graph.build import SNAPSHOT_FILE  # noqa: E402
from knowledge.graph.graph import KGBackendError  # noqa: E402
from knowledge.graph.migration import (  # noqa: E402
    EDGE_SYNC_KEYS,
    NODE_SYNC_KEYS,
    DatabaseState,
    MigrationConflictError,
    MigrationError,
    compute_state_hash,
    edge_key,
)
from knowledge.graph.neo4j_backend import (  # noqa: E402
    KG_LABEL,
    MARK,
    PAUSED_HINT,
    neo4j_settings,
    open_driver,
)

SHOWN_CONFLICTS = 20

APPROVED_NEW_NODE_IDS = frozenset({"passage:W79#14"})
APPROVED_NEW_EDGE_KEYS = frozenset({
    "091a5cb723f79e135b0e02160ff8f7ad9692c417",  # claim:W79-10 -CITES-> passage:W79#14
    "6fcd557adc8fd36492c86fcb68783b5ad1313aca",  # passage:W79#14 -IN-> document:W79
})
APPROVED_CLAIM_W79_7_PROPS = frozenset({"claim", "condition", "kind", "limit"})
APPROVED_OLD_PATH_PREFIX = "web_player/colab/"
APPROVED_NEW_PATH_PREFIX = "core/engine/runner/"
APPROVED_PROP_UPDATE_COUNT = 81
APPROVED_SEQ_UPDATE_COUNT = 492
APPROVED_SEQ_SHIFTS = frozenset({1, 2})

V25_CREATE_PASSAGE = (
    "// v25_reconcile:create_passage\n"
    "UNWIND $rows AS row\n"
    f"CREATE (n:{KG_LABEL}:Passage {{id: row.id, {MARK}}})\n"
    "SET n += row.props\n"
    "RETURN count(n) AS count"
)
V25_CREATE_EDGE_CITES = (
    "// v25_reconcile:create_edge_cites\n"
    "UNWIND $rows AS row\n"
    f"MATCH (a:{KG_LABEL} {{id: row.source, {MARK}}})\n"
    f"MATCH (b:{KG_LABEL} {{id: row.target, {MARK}}})\n"
    f"CREATE (a)-[r:`CITES` {{key: row.key, seq: row.seq, {MARK}}}]->(b)\n"
    "SET r += row.props\n"
    "RETURN count(r) AS count"
)
V25_CREATE_EDGE_IN = (
    "// v25_reconcile:create_edge_in\n"
    "UNWIND $rows AS row\n"
    f"MATCH (a:{KG_LABEL} {{id: row.source, {MARK}}})\n"
    f"MATCH (b:{KG_LABEL} {{id: row.target, {MARK}}})\n"
    f"CREATE (a)-[r:`IN` {{key: row.key, seq: row.seq, {MARK}}}]->(b)\n"
    "SET r += row.props\n"
    "RETURN count(r) AS count"
)
V25_UPDATE_PROP_CAS = (
    "// v25_reconcile:update_prop_cas\n"
    "UNWIND $rows AS row\n"
    f"MATCH (n:{KG_LABEL} {{id: row.id, {MARK}}})\n"
    "WHERE row.label IN labels(n) AND size(labels(n)) = 2\n"
    "  AND n[row.prop] = row.old_value\n"
    "SET n += row.patch\n"
    "RETURN count(n) AS count"
)
V25_UPDATE_EDGE_SEQ_CAS = (
    "// v25_reconcile:update_edge_seq_cas\n"
    "UNWIND $rows AS row\n"
    f"MATCH (a:{KG_LABEL} {{id: row.source, {MARK}}})-[r {{key: row.key, {MARK}}}]->(b:{KG_LABEL} {{id: row.target, {MARK}}})\n"
    "WHERE type(r) = row.type AND r.seq = row.old_seq\n"
    "SET r.seq = row.new_seq\n"
    "RETURN count(r) AS count"
)
V25_WRITE_STATEMENTS = (
    V25_CREATE_PASSAGE,
    V25_CREATE_EDGE_CITES,
    V25_CREATE_EDGE_IN,
    V25_UPDATE_PROP_CAS,
    V25_UPDATE_EDGE_SEQ_CAS,
)


@dataclass(frozen=True)
class ReconcilePlan:
    before_state_hash: str
    target_state_hash: str
    nodes_to_create: tuple[dict, ...]
    edges_to_create: tuple[dict, ...]
    prop_updates: tuple[dict, ...]
    seq_updates: tuple[dict, ...]
    conflicts: tuple[str, ...]
    unmarked_inventory: dict[str, int]

    @property
    def already_reconciled(self) -> bool:
        return (
            not self.conflicts
            and not self.nodes_to_create
            and not self.edges_to_create
            and not self.prop_updates
            and not self.seq_updates
        )


@dataclass(frozen=True)
class ReconcileApproval:
    approve_write: bool
    target_uri: str
    target_database: str
    expected_before_hash: str
    expected_target_hash: str


@dataclass(frozen=True)
class ReconcileReport:
    applied: bool
    already_reconciled: bool
    before_state_hash: str
    after_state_hash: str
    explained_statements: int
    nodes_created: int
    edges_created: int
    props_updated: int
    seqs_updated: int
    unmarked_inventory: dict[str, int]


def compute_v25_target_state_hash(base_snapshot: dict, *, unmarked_inventory: dict[str, int] | None = None) -> str:
    inv = unmarked_inventory or {"unmarked_nodes": 0, "unmarked_edges": 0, "cross_edges": 0}
    nodes = [
        {
            "id": n["id"],
            "kg_label": True,
            "labels": [n["label"]],
            "props": {**n["props"], "id": n["id"], "kg": "lumi"},
        }
        for n in base_snapshot["nodes"]
    ]
    edges = [
        {
            "source": e["source"],
            "type": e["type"],
            "target": e["target"],
            "props": {**e["props"], "key": edge_key(e), "seq": seq, "kg": "lumi"},
        }
        for seq, e in enumerate(base_snapshot["edges"])
    ]
    return compute_state_hash(
        nodes,
        edges,
        unmarked_nodes=inv["unmarked_nodes"],
        unmarked_edges=inv["unmarked_edges"],
        cross_edges=inv["cross_edges"],
    )


def _prop_update_is_approved(node_id: str, label: str, prop: str, old_val: Any, new_val: Any) -> bool:
    if (
        ((label == "CodeSymbol" and prop == "file") or (label == "EngineVersion" and prop == "config"))
        and isinstance(old_val, str)
        and isinstance(new_val, str)
        and old_val.startswith(APPROVED_OLD_PATH_PREFIX)
        and new_val.startswith(APPROVED_NEW_PATH_PREFIX)
        and old_val[len(APPROVED_OLD_PATH_PREFIX):] == new_val[len(APPROVED_NEW_PATH_PREFIX):]
    ):
        return True
    if node_id == "claim:W79-7" and label == "Claim" and prop in APPROVED_CLAIM_W79_7_PROPS and isinstance(old_val, str):
        return True
    return False


def plan_v25_reconcile(base_snapshot: dict, db_state: DatabaseState) -> ReconcilePlan:
    """Compute strictly scoped V2.5 baseline reconciliation plan and abort on any unexpected drift."""
    conflicts: list[str] = []
    if any(db_state.unmarked_inventory.values()):
        conflicts.append(f"예상 밖 비표시/교차 데이터 존재: {db_state.unmarked_inventory}")

    expected_nodes = {node["id"]: deepcopy(node) for node in base_snapshot["nodes"]}
    expected_edges: dict[str, dict] = {}
    for seq, edge in enumerate(base_snapshot["edges"]):
        key = edge_key(edge)
        expected_edges[key] = {
            "source": edge["source"],
            "type": edge["type"],
            "target": edge["target"],
            "key": key,
            "seq": seq,
            "props": deepcopy(edge["props"]),
        }

    id_counts = Counter(row.get("id") for row in db_state.nodes)
    for node_id, count in sorted(id_counts.items(), key=lambda pair: str(pair[0])):
        if node_id is None:
            conflicts.append("id 속성이 없는 LUMI 노드가 있습니다.")
        elif count > 1:
            conflicts.append(f"중복 노드 ID: {node_id} ({count}개)")

    by_id = {
        row["id"]: row
        for row in db_state.nodes
        if row.get("id") is not None and id_counts[row["id"]] == 1
    }

    for node_id in sorted(by_id):
        if node_id not in expected_nodes:
            conflicts.append(f"예상 밖 LUMI 노드(쓰기 중단): {node_id}")

    nodes_to_create: list[dict] = []
    prop_updates: list[dict] = []

    for node_id in sorted(expected_nodes):
        target_node = expected_nodes[node_id]
        existing = by_id.get(node_id)
        if existing is None:
            if node_id in APPROVED_NEW_NODE_IDS:
                nodes_to_create.append({"id": node_id, "label": target_node["label"], "props": deepcopy(target_node["props"])})
            else:
                conflicts.append(f"승인 범위 밖 누락 노드: {node_id}")
            continue

        labels = list(existing.get("labels") or ())
        if not existing.get("kg_label") or labels != [target_node["label"]]:
            conflicts.append(f"라벨 충돌: {node_id} (현재={labels}, 기대={[target_node['label']]})")
            continue

        actual_props = {k: v for k, v in (existing.get("props") or {}).items() if k not in NODE_SYNC_KEYS}
        target_props = target_node["props"]

        extra_keys = sorted(set(actual_props) - set(target_props))
        if extra_keys:
            conflicts.append(f"승인되지 않은 기존 속성 존재: {node_id} {extra_keys}")

        for prop, new_val in sorted(target_props.items()):
            if prop not in actual_props:
                conflicts.append(f"승인 범위 밖 누락 속성: {node_id}.{prop}")
                continue
            old_val = actual_props[prop]
            if old_val == new_val:
                continue
            if _prop_update_is_approved(node_id, target_node["label"], prop, old_val, new_val):
                prop_updates.append({
                    "id": node_id,
                    "label": target_node["label"],
                    "prop": prop,
                    "old_value": deepcopy(old_val),
                    "patch": {prop: deepcopy(new_val)},
                })
            else:
                conflicts.append(f"승인 범위 밖 속성 차이: {node_id}.{prop}")

    seen_keys: Counter = Counter()
    seq_updates: list[dict] = []
    for row in db_state.edges:
        props = dict(row.get("props") or {})
        key = props.get("key")
        old_seq = props.get("seq")
        if not key:
            conflicts.append(f"key가 없는 LUMI 관계: {row.get('source')} -{row.get('type')}-> {row.get('target')}")
            continue
        seen_keys[key] += 1
        if seen_keys[key] > 1:
            conflicts.append(f"중복 관계 key: {key}")
            continue
        target_edge = expected_edges.get(key)
        if target_edge is None:
            conflicts.append(f"예상 밖 LUMI 관계(쓰기 중단): {row.get('source')} -{row.get('type')}-> {row.get('target')}")
            continue
        actual_edge_props = {k: v for k, v in props.items() if k not in EDGE_SYNC_KEYS}
        if (row.get("source"), row.get("type"), row.get("target"), actual_edge_props) != (
            target_edge["source"],
            target_edge["type"],
            target_edge["target"],
            target_edge["props"],
        ):
            conflicts.append(f"승인 범위 밖 관계 내용 차이: {row.get('source')} -{row.get('type')}-> {row.get('target')}")
            continue
        if old_seq != target_edge["seq"]:
            if isinstance(old_seq, int) and (target_edge["seq"] - old_seq) in APPROVED_SEQ_SHIFTS:
                seq_updates.append({
                    "key": key,
                    "source": target_edge["source"],
                    "type": target_edge["type"],
                    "target": target_edge["target"],
                    "old_seq": old_seq,
                    "new_seq": target_edge["seq"],
                })
            else:
                conflicts.append(
                    f"승인 범위 밖 관계 seq 차이: {target_edge['source']} -{target_edge['type']}-> "
                    f"{target_edge['target']} ({old_seq} -> {target_edge['seq']})"
                )

    edges_to_create: list[dict] = []
    for key in sorted(expected_edges, key=lambda k: expected_edges[k]["seq"]):
        if key not in seen_keys:
            if key in APPROVED_NEW_EDGE_KEYS:
                edges_to_create.append(deepcopy(expected_edges[key]))
            else:
                edge = expected_edges[key]
                conflicts.append(f"승인 범위 밖 누락 관계: {edge['source']} -{edge['type']}-> {edge['target']}")

    # 부분 적용된 불완전 상태 차단: 완전히 미적용(1/2/81/492) 또는 완전히 적용 완료(0/0/0/0)만 허용
    counts = (len(nodes_to_create), len(edges_to_create), len(prop_updates), len(seq_updates))
    if not conflicts and counts not in ((0, 0, 0, 0), (1, 2, APPROVED_PROP_UPDATE_COUNT, APPROVED_SEQ_UPDATE_COUNT)):
        conflicts.append(
            f"예정 변경 건수가 승인된 전체 V2.5 차이와 다릅니다: "
            f"nodes={counts[0]}, edges={counts[1]}, props={counts[2]}, seqs={counts[3]}"
        )

    target_hash = compute_v25_target_state_hash(base_snapshot, unmarked_inventory=db_state.unmarked_inventory)
    return ReconcilePlan(
        before_state_hash=db_state.state_hash,
        target_state_hash=target_hash,
        nodes_to_create=tuple(nodes_to_create),
        edges_to_create=tuple(edges_to_create),
        prop_updates=tuple(prop_updates),
        seq_updates=tuple(seq_updates),
        conflicts=tuple(conflicts),
        unmarked_inventory=db_state.unmarked_inventory,
    )


def preflight_v25(driver, database: str, plan: ReconcilePlan) -> int:
    """Validate all read + V2.5 write Cypher statements via EXPLAIN in READ mode."""
    stmts: list[tuple[str, dict]] = [(stmt, {}) for stmt in p1_migrate.P1_READ_STATEMENTS]
    stmts += [(stmt, {"rows": []}) for stmt in V25_WRITE_STATEMENTS]
    for stmt, params in stmts:
        p1_migrate._run_read(driver, database, p1_migrate.explain_text(stmt), params)
    return len(stmts)


def verify_reconcile_approval(
    approval: ReconcileApproval,
    *,
    actual_uri: str,
    actual_database: str,
    plan: ReconcilePlan,
) -> None:
    if not approval.approve_write:
        raise MigrationError("실제 쓰기 승인 옵션(--approve-v25-reconcile)이 없어 중단했습니다.")
    if not approval.target_uri or approval.target_uri.strip() != actual_uri.strip():
        raise MigrationError("지정한 --target-uri가 .env의 대상 URI와 일치하지 않아 중단했습니다.")
    if not approval.target_database or approval.target_database.strip() != actual_database.strip():
        raise MigrationError("지정한 --target-database가 .env의 대상 DB와 일치하지 않아 중단했습니다.")
    if not approval.expected_before_hash or approval.expected_before_hash.strip().lower() != plan.before_state_hash.lower():
        raise MigrationError("지정한 --expected-before-hash가 현재 DB 상태 해시와 일치하지 않아 중단했습니다.")
    if not approval.expected_target_hash or approval.expected_target_hash.strip().lower() != plan.target_state_hash.lower():
        raise MigrationError("지정한 --expected-target-hash가 V2.5 목표 상태 해시와 일치하지 않아 중단했습니다.")


def apply_v25_reconcile(
    driver,
    database: str,
    base_snapshot: dict,
    approval: ReconcileApproval,
    *,
    actual_uri: str,
) -> ReconcileReport:
    """Apply the 4 approved V2.5 deltas in one transaction with pre-commit target verification."""
    before_state = p1_migrate.read_database_state(driver, database)
    plan = plan_v25_reconcile(base_snapshot, before_state)
    verify_reconcile_approval(approval, actual_uri=actual_uri, actual_database=database, plan=plan)
    if plan.conflicts:
        raise MigrationConflictError(plan.conflicts)

    if plan.already_reconciled:
        return ReconcileReport(
            applied=False,
            already_reconciled=True,
            before_state_hash=before_state.state_hash,
            after_state_hash=before_state.state_hash,
            explained_statements=0,
            nodes_created=0,
            edges_created=0,
            props_updated=0,
            seqs_updated=0,
            unmarked_inventory=before_state.unmarked_inventory,
        )

    explained = preflight_v25(driver, database, plan)

    cites_rows = [e for e in plan.edges_to_create if e["type"] == "CITES"]
    in_rows = [e for e in plan.edges_to_create if e["type"] == "IN"]
    if len(cites_rows) != 1 or len(in_rows) != 1:
        raise MigrationConflictError(["승인된 신규 관계(CITES 1건, IN 1건) 구성이 일치하지 않습니다."])

    with driver.session(database=database) as session:
        tx = session.begin_transaction()
        try:
            node_rows = [{"id": n["id"], "props": n["props"]} for n in plan.nodes_to_create]
            nodes_created = p1_migrate._count(
                [record.data() for record in tx.run(V25_CREATE_PASSAGE, {"rows": node_rows})]
            )
            if nodes_created != len(node_rows):
                raise MigrationConflictError([f"구절 노드 생성 건수 불일치: {nodes_created} != {len(node_rows)}"])

            cites_created = p1_migrate._count(
                [record.data() for record in tx.run(V25_CREATE_EDGE_CITES, {"rows": cites_rows})]
            )
            if cites_created != len(cites_rows):
                raise MigrationConflictError([f"CITES 관계 생성 건수 불일치: {cites_created} != {len(cites_rows)}"])

            in_created = p1_migrate._count(
                [record.data() for record in tx.run(V25_CREATE_EDGE_IN, {"rows": in_rows})]
            )
            if in_created != len(in_rows):
                raise MigrationConflictError([f"IN 관계 생성 건수 불일치: {in_created} != {len(in_rows)}"])

            props_updated = p1_migrate._count(
                [record.data() for record in tx.run(V25_UPDATE_PROP_CAS, {"rows": list(plan.prop_updates)})]
            )
            if props_updated != len(plan.prop_updates):
                raise MigrationConflictError(
                    [f"승인 속성 갱신 건수 불일치(현재값 변동): {props_updated} != {len(plan.prop_updates)}"]
                )

            seqs_updated = p1_migrate._count(
                [record.data() for record in tx.run(V25_UPDATE_EDGE_SEQ_CAS, {"rows": list(plan.seq_updates)})]
            )
            if seqs_updated != len(plan.seq_updates):
                raise MigrationConflictError(
                    [f"관계 seq 갱신 건수 불일치(현재값 변동): {seqs_updated} != {len(plan.seq_updates)}"]
                )

            # 커밋 전 트랜잭션 내부 목표 상태 검증: 목표 해시·정합성 불일치 시 롤백한다.
            in_tx_state = p1_migrate._read_state_in_tx(tx)
            in_tx_plan = plan_v25_reconcile(base_snapshot, in_tx_state)
            if in_tx_plan.conflicts or not in_tx_plan.already_reconciled:
                raise MigrationConflictError(
                    in_tx_plan.conflicts or ("커밋 전 검증에서 미반영 V2.5 차이가 남아 있습니다.",)
                )
            if in_tx_state.state_hash != plan.target_state_hash:
                raise MigrationConflictError([
                    f"커밋 전 목표 상태 해시 불일치: {in_tx_state.state_hash} != {plan.target_state_hash}"
                ])
            tx.commit()
        except Exception:
            tx.rollback()
            raise

    after_state = p1_migrate.read_database_state(driver, database)
    after_plan = plan_v25_reconcile(base_snapshot, after_state)
    if after_plan.conflicts or not after_plan.already_reconciled or after_state.state_hash != plan.target_state_hash:
        raise MigrationConflictError(
            after_plan.conflicts or (f"커밋 후 상태 해시 불일치: {after_state.state_hash} != {plan.target_state_hash}",)
        )

    return ReconcileReport(
        applied=True,
        already_reconciled=False,
        before_state_hash=before_state.state_hash,
        after_state_hash=after_state.state_hash,
        explained_statements=explained,
        nodes_created=nodes_created,
        edges_created=cites_created + in_created,
        props_updated=props_updated,
        seqs_updated=seqs_updated,
        unmarked_inventory=after_state.unmarked_inventory,
    )


def _load_verified_base_snapshot():
    snapshot = json.loads((ROOT / SNAPSHOT_FILE).read_text(encoding="utf-8"))
    errors = kg_sync.validate(snapshot) + kg_sync.check_fresh(snapshot)
    return (None, errors) if errors else (snapshot, [])


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LUMI V3 단계 A 전용 — 제한적 V2.5 기준선 반영 도구(기본: dry-run)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="기본값: DB 접속 없이 기준 스냅샷·목표 해시만 확인")
    mode.add_argument("--inspect-db", action="store_true", help="읽기 전용: 현재 DB 해시·4종 차이·충돌·EXPLAIN 점검")
    mode.add_argument("--apply", action="store_true", help="실제 쓰기: 명시 승인 옵션과 전후 해시 일치 필요")

    parser.add_argument("--approve-v25-reconcile", action="store_true", help="--apply 시 제한적 V2.5 반영 명시 승인")
    parser.add_argument("--target-uri", default="", help="승인 대상 NEO4J_URI (.env 값과 일치해야 함)")
    parser.add_argument("--target-database", default="", help="승인 대상 NEO4J_DATABASE (.env 값과 일치해야 함)")
    parser.add_argument("--expected-before-hash", default="", help="쓰기 전 현재 DB 상태 해시")
    parser.add_argument("--expected-target-hash", default="", help="반영 후 목표 V2.5 상태 해시")
    parser.add_argument("--env-file", default="", help="접속 정보를 읽을 .env 파일 경로(미지정 시 루트 .env)")
    return parser


def main(argv=None, *, connect=None, env_file=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    if args.apply:
        missing = [
            flag
            for flag, value in (
                ("--approve-v25-reconcile", args.approve_v25_reconcile),
                ("--target-uri", args.target_uri),
                ("--target-database", args.target_database),
                ("--expected-before-hash", args.expected_before_hash),
                ("--expected-target-hash", args.expected_target_hash),
            )
            if not value
        ]
        if missing:
            parser.error(f"--apply에는 명시적 승인 인자가 필요합니다: {', '.join(missing)}")
    elif args.inspect_db:
        missing = [
            flag
            for flag, value in (("--target-uri", args.target_uri), ("--target-database", args.target_database))
            if not value
        ]
        if missing:
            parser.error(f"--inspect-db에는 대상 확인 인자가 필요합니다: {', '.join(missing)}")

    base_snapshot, errors = _load_verified_base_snapshot()
    if errors or base_snapshot is None:
        for error in errors:
            print(error, file=sys.stderr)
        return 1

    target_hash = compute_v25_target_state_hash(base_snapshot)
    print(
        f"V2.5 기준선: 노드 {len(base_snapshot['nodes'])}개 · 관계 {len(base_snapshot['edges'])}개 · "
        f"목표 해시 {target_hash}"
    )

    if not args.inspect_db and not args.apply:
        print("--dry-run: Neo4j에 접속하지 않았습니다.")
        return 0

    effective_env = env_file if env_file is not None else (Path(args.env_file) if args.env_file else None)
    try:
        settings = neo4j_settings(effective_env)
    except KGBackendError as exc:
        print(exc, file=sys.stderr)
        return 2

    if args.target_uri.strip() != settings.uri.strip() or args.target_database.strip() != settings.database.strip():
        print("지정한 --target-uri 또는 --target-database가 .env 설정과 일치하지 않아 접속을 중단했습니다.", file=sys.stderr)
        return 1

    try:
        driver = (connect or open_driver)(settings)
    except KGBackendError as exc:
        print(exc, file=sys.stderr)
        return 2

    try:
        try:
            driver.verify_connectivity()
        except Exception as exc:
            print(f"Neo4j에 연결하지 못했습니다({type(exc).__name__}). {PAUSED_HINT}", file=sys.stderr)
            return 2

        if args.inspect_db:
            db_state = p1_migrate.read_database_state(driver, settings.database)
            plan = plan_v25_reconcile(base_snapshot, db_state)
            print(f"현재 DB state_hash: {plan.before_state_hash}")
            print(f"목표 V2.5 state_hash: {plan.target_state_hash}")
            if plan.conflicts:
                print(f"충돌 발견({len(plan.conflicts)}건) — 쓰기 불가:", file=sys.stderr)
                for item in plan.conflicts[:SHOWN_CONFLICTS]:
                    print(f"- {item}", file=sys.stderr)
                return 1
            explained = preflight_v25(driver, settings.database, plan)
            if plan.already_reconciled:
                print(f"이미 V2.5 기준선과 일치합니다(예정 변경 0건, EXPLAIN {explained}건 통과).")
            else:
                print(
                    f"승인 범위 일치(삭제 0건, EXPLAIN {explained}건 통과): "
                    f"구절 노드 +{len(plan.nodes_to_create)}, 관계 +{len(plan.edges_to_create)}, "
                    f"승인 속성 {len(plan.prop_updates)}건, 관계 seq {len(plan.seq_updates)}건"
                )
            return 0

        approval = ReconcileApproval(
            approve_write=args.approve_v25_reconcile,
            target_uri=args.target_uri,
            target_database=args.target_database,
            expected_before_hash=args.expected_before_hash,
            expected_target_hash=args.expected_target_hash,
        )
        try:
            report = apply_v25_reconcile(driver, settings.database, base_snapshot, approval, actual_uri=settings.uri)
        except MigrationConflictError as exc:
            print(f"충돌로 인해 쓰기를 중단했습니다({len(exc.conflicts)}건):", file=sys.stderr)
            for item in exc.conflicts[:SHOWN_CONFLICTS]:
                print(f"- {item}", file=sys.stderr)
            return 1
        except MigrationError as exc:
            print(f"단계 A 검증 실패: {p1_migrate._safe(str(exc), settings)}", file=sys.stderr)
            return 1
        except Exception as exc:
            code = getattr(exc, "code", None) or "-"
            message = getattr(exc, "message", None) or str(exc)
            print(f"단계 A 실행 오류({type(exc).__name__}, {code}): {p1_migrate._safe(message, settings)}", file=sys.stderr)
            return 1
    finally:
        driver.close()

    if report.already_reconciled:
        print("이미 V2.5 기준선과 일치합니다(쓰기 0건).")
    else:
        print(
            f"단계 A 완료(EXPLAIN {report.explained_statements}건): "
            f"구절 노드 +{report.nodes_created}, 관계 +{report.edges_created}, "
            f"승인 속성 {report.props_updated}건, 관계 seq {report.seqs_updated}건"
        )
        print(f"after_state_hash: {report.after_state_hash}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
