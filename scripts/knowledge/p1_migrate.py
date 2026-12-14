"""LUMI V3 P1 전용 Neo4j 안전 이관 CLI.

기존 scripts/knowledge/kg_sync.py의 삭제 포함 쓰기 경로를 사용하지 않는다.
- 기본 실행(--dry-run): Neo4j에 접속하지 않고 승인 원본·p1_seed() 검증과 추가 변경량만 출력한다.
- 읽기 점검(--inspect-db): 지정한 대상 DB를 읽기 전용으로 조회해 충돌 여부, 현재 상태 해시, 비표시 인벤토리를 출력한다.
- 실제 쓰기(--apply): 명시적 승인 옵션(--approve-p1-write)과 대상 URI/DB, 승인 원본 해시, 현재 상태 해시가
  모두 일치할 때만 삭제 없는 단일 트랜잭션으로 P1 추가 노드·속성을 적용한다.

접속 정보는 루트 .env에서만 읽고, 비밀번호와 URI는 출력·오류 문구에 노출하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Collection

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import kg_sync  # noqa: E402
from knowledge.graph.build import SNAPSHOT_FILE, load_sources  # noqa: E402
from knowledge.graph.graph import KGBackendError  # noqa: E402
from knowledge.graph.migration import (  # noqa: E402
    LABEL_NAME,
    DatabaseState,
    MigrationApproval,
    MigrationConflictError,
    MigrationError,
    MigrationPlan,
    MigrationReport,
    P1Delta,
    build_p1_delta,
    compute_state_hash,
    plan_p1_migration,
    verify_approval,
)
from knowledge.graph.neo4j_backend import (  # noqa: E402
    KG_LABEL,
    MARK,
    MARK_KEY,
    MARK_VALUE,
    PAUSED_HINT,
    READ_QUERIES,
    neo4j_settings,
    open_driver,
)

SHOWN_CONFLICTS = 20
IS_LUMI = f"{{v}}.{MARK_KEY} = '{MARK_VALUE}'"

READ_LUMI_NODES = (
    "// p1_migrate:read_nodes\n"
    f"MATCH (n) WHERE {IS_LUMI.format(v='n')}\n"
    f"RETURN n.id AS id, n:{KG_LABEL} AS kg_label, [l IN labels(n) WHERE l <> '{KG_LABEL}'] AS labels,\n"
    "       properties(n) AS props"
)
READ_LUMI_EDGES = (
    "// p1_migrate:read_edges\n"
    f"MATCH (a)-[r]->(b) WHERE {IS_LUMI.format(v='r')}\n"
    "RETURN a.id AS source, type(r) AS type, b.id AS target, properties(r) AS props"
)
READ_UNMARKED_NODES = (
    "// p1_migrate:unmarked_nodes\n"
    f"MATCH (n) WHERE coalesce(n.{MARK_KEY}, '') <> '{MARK_VALUE}' RETURN count(n) AS count"
)
READ_UNMARKED_EDGES = (
    "// p1_migrate:unmarked_edges\n"
    f"MATCH ()-[r]->() WHERE coalesce(r.{MARK_KEY}, '') <> '{MARK_VALUE}' RETURN count(r) AS count"
)
READ_CROSS_EDGES = (
    "// p1_migrate:cross_edges\n"
    "MATCH (a)-[r]->(b)\n"
    f"WHERE (coalesce(a.{MARK_KEY}, '') = '{MARK_VALUE}' AND coalesce(b.{MARK_KEY}, '') <> '{MARK_VALUE}')\n"
    f"   OR (coalesce(a.{MARK_KEY}, '') <> '{MARK_VALUE}' AND coalesce(b.{MARK_KEY}, '') = '{MARK_VALUE}')\n"
    "RETURN count(r) AS count"
)
CREATE_CONSTRAINT_TEMPLATE = (
    "// p1_migrate:constraint\n"
    "CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE"
)
CREATE_NODE_TEMPLATE = (
    "// p1_migrate:create_node\n"
    "UNWIND $rows AS row\n"
    f"MERGE (n:{KG_LABEL}:{{label}} {{{{id: row.id, {MARK}}}}})\n"
    "ON CREATE SET n += row.props\n"
    "RETURN count(n) AS count"
)
PATCH_NODE_PROPS = (
    "// p1_migrate:patch_node_props\n"
    "UNWIND $rows AS row\n"
    f"MATCH (n:{KG_LABEL} {{id: row.id, {MARK}}})\n"
    "WHERE row.label IN labels(n) AND size(labels(n)) = 2\n"
    "  AND all(k IN keys(row.props) WHERE n[k] IS NULL)\n"
    "SET n += row.props\n"
    "RETURN count(n) AS count"
)
P1_READ_STATEMENTS = (
    READ_LUMI_NODES,
    READ_LUMI_EDGES,
    READ_UNMARKED_NODES,
    READ_UNMARKED_EDGES,
    READ_CROSS_EDGES,
)


def _run_read(driver, database: str, statement: str, parameters: dict | None = None) -> list[dict]:
    with driver.session(database=database, default_access_mode="READ") as session:
        return [record.data() for record in session.run(statement, parameters or {})]


def _count(rows: list[dict]) -> int:
    return int(rows[0]["count"]) if rows else 0


def explain_text(statement: str) -> str:
    body = "\n".join(line for line in statement.splitlines() if not line.startswith("//"))
    return "EXPLAIN " + body


def read_database_state(driver, database: str) -> DatabaseState:
    """Read-only inspection of LUMI-marked graph and unmarked/cross-edge inventory."""
    nodes = tuple(_run_read(driver, database, READ_LUMI_NODES))
    edges = tuple(_run_read(driver, database, READ_LUMI_EDGES))
    unmarked_nodes = _count(_run_read(driver, database, READ_UNMARKED_NODES))
    unmarked_edges = _count(_run_read(driver, database, READ_UNMARKED_EDGES))
    cross_edges = _count(_run_read(driver, database, READ_CROSS_EDGES))
    state_hash = compute_state_hash(
        nodes,
        edges,
        unmarked_nodes=unmarked_nodes,
        unmarked_edges=unmarked_edges,
        cross_edges=cross_edges,
    )
    return DatabaseState(
        nodes=nodes,
        edges=edges,
        unmarked_nodes=unmarked_nodes,
        unmarked_edges=unmarked_edges,
        cross_edges=cross_edges,
        state_hash=state_hash,
    )


def preflight_p1(driver, database: str, plan: MigrationPlan) -> int:
    """Validate all read and additive write Cypher statements via EXPLAIN before writing."""
    statements: list[tuple[str, dict]] = [(stmt, {}) for stmt in P1_READ_STATEMENTS]
    statements += [(stmt, {"hazard": "", "ids": []}) for stmt in READ_QUERIES]
    labels = sorted({node["label"] for node in plan.nodes_to_create})
    for label in labels:
        if not LABEL_NAME.match(label) or label == KG_LABEL:
            raise MigrationError(f"허용되지 않은 라벨입니다: {label}")
        rows = [{"id": n["id"], "props": n["props"]} for n in plan.nodes_to_create if n["label"] == label]
        statements.append((CREATE_NODE_TEMPLATE.format(label=label), {"rows": rows}))
    if plan.property_patches:
        statements.append((PATCH_NODE_PROPS, {"rows": list(plan.property_patches)}))
    for stmt, params in statements:
        _run_read(driver, database, explain_text(stmt), params)
    return len(statements)


def ensure_p1_constraints(driver, database: str, constraints: Collection[tuple[str, str]]) -> tuple[str, ...]:
    """Ensure uniqueness constraints in a separate step outside the data transaction."""
    ensured: list[str] = []
    with driver.session(database=database) as session:
        for name, label in constraints:
            if label != KG_LABEL and not LABEL_NAME.match(label):
                raise MigrationError(f"허용되지 않은 제약 라벨입니다: {label}")
            stmt = CREATE_CONSTRAINT_TEMPLATE.format(name=name, label=label)
            list(session.run(stmt, {}))
            ensured.append(name)
    return tuple(ensured)


def _read_state_in_tx(tx) -> DatabaseState:
    """Read full LUMI graph + unmarked inventory inside an open transaction before commit."""
    nodes = tuple(record.data() for record in tx.run(READ_LUMI_NODES, {}))
    edges = tuple(record.data() for record in tx.run(READ_LUMI_EDGES, {}))
    unmarked_nodes = _count([record.data() for record in tx.run(READ_UNMARKED_NODES, {})])
    unmarked_edges = _count([record.data() for record in tx.run(READ_UNMARKED_EDGES, {})])
    cross_edges = _count([record.data() for record in tx.run(READ_CROSS_EDGES, {})])
    state_hash = compute_state_hash(
        nodes,
        edges,
        unmarked_nodes=unmarked_nodes,
        unmarked_edges=unmarked_edges,
        cross_edges=cross_edges,
    )
    return DatabaseState(
        nodes=nodes,
        edges=edges,
        unmarked_nodes=unmarked_nodes,
        unmarked_edges=unmarked_edges,
        cross_edges=cross_edges,
        state_hash=state_hash,
    )


def apply_p1_migration(
    driver,
    database: str,
    delta: P1Delta,
    approval: MigrationApproval,
    *,
    actual_uri: str,
    allowed_extra_node_ids: Collection[str] = (),
    allowed_extra_edge_keys: Collection[str] = (),
) -> MigrationReport:
    """Execute additive-only P1 migration in one data transaction with pre-commit verification."""
    before_state = read_database_state(driver, database)
    verify_approval(
        approval,
        actual_uri=actual_uri,
        actual_database=database,
        delta=delta,
        db_state=before_state,
    )
    plan = plan_p1_migration(
        delta,
        before_state,
        allowed_extra_node_ids=allowed_extra_node_ids,
        allowed_extra_edge_keys=allowed_extra_edge_keys,
    )
    if plan.conflicts:
        raise MigrationConflictError(plan.conflicts)

    if plan.already_migrated:
        return MigrationReport(
            applied=False,
            already_migrated=True,
            source_digest=delta.source_digest,
            before_state_hash=before_state.state_hash,
            after_state_hash=before_state.state_hash,
            explained_statements=0,
            constraints_ensured=(),
            nodes_created=0,
            nodes_patched=0,
            props_added=0,
            unmarked_inventory=before_state.unmarked_inventory,
        )

    explained = preflight_p1(driver, database, plan)
    ensured = ensure_p1_constraints(driver, database, plan.constraints)

    nodes_created = 0
    nodes_patched = 0
    with driver.session(database=database) as session:
        tx = session.begin_transaction()
        try:
            by_label: dict[str, list[dict]] = {}
            for node in plan.nodes_to_create:
                by_label.setdefault(node["label"], []).append({"id": node["id"], "props": node["props"]})
            for label in sorted(by_label):
                rows = by_label[label]
                result = [record.data() for record in tx.run(CREATE_NODE_TEMPLATE.format(label=label), {"rows": rows})]
                count = _count(result)
                if count != len(rows):
                    raise MigrationConflictError([f"신규 노드 생성 수 불일치({label}): {count} != {len(rows)}"])
                nodes_created += count

            if plan.property_patches:
                patch_rows = list(plan.property_patches)
                result = [record.data() for record in tx.run(PATCH_NODE_PROPS, {"rows": patch_rows})]
                count = _count(result)
                if count != len(patch_rows):
                    raise MigrationConflictError(
                        [f"속성 추가 대상 수 불일치(동시 변경 또는 기존 속성 충돌): {count} != {len(patch_rows)}"]
                    )
                nodes_patched = count

            # 커밋 전 트랜잭션 내부 목표 상태 검증: 불일치 시 커밋하지 않고 롤백한다.
            in_tx_state = _read_state_in_tx(tx)
            in_tx_plan = plan_p1_migration(
                delta,
                in_tx_state,
                allowed_extra_node_ids=allowed_extra_node_ids,
                allowed_extra_edge_keys=allowed_extra_edge_keys,
            )
            if in_tx_plan.conflicts or not in_tx_plan.already_migrated:
                raise MigrationConflictError(
                    in_tx_plan.conflicts or ("커밋 전 검증에서 미적용 P1 변경이 남아 있습니다.",)
                )
            if in_tx_state.unmarked_inventory != before_state.unmarked_inventory:
                raise MigrationConflictError(["커밋 전 검증에서 비표시 노드/관계 또는 교차 연결 수가 변했습니다."])
            tx.commit()
        except Exception:
            tx.rollback()
            raise

    after_state = read_database_state(driver, database)
    after_plan = plan_p1_migration(
        delta,
        after_state,
        allowed_extra_node_ids=allowed_extra_node_ids,
        allowed_extra_edge_keys=allowed_extra_edge_keys,
    )
    if after_plan.conflicts or not after_plan.already_migrated:
        raise MigrationConflictError(
            after_plan.conflicts or ("이관 후 검증에서 미적용 변경이 남아 있습니다.",)
        )
    if after_state.unmarked_inventory != before_state.unmarked_inventory:
        raise MigrationConflictError(["이관 전후 비표시 노드/관계 또는 교차 연결 수가 변했습니다."])

    return MigrationReport(
        applied=True,
        already_migrated=False,
        source_digest=delta.source_digest,
        before_state_hash=before_state.state_hash,
        after_state_hash=after_state.state_hash,
        explained_statements=explained,
        constraints_ensured=ensured,
        nodes_created=nodes_created,
        nodes_patched=nodes_patched,
        props_added=plan.pending_property_count,
        unmarked_inventory=after_state.unmarked_inventory,
    )


def _safe(text: str, settings) -> str:
    for secret in (settings.password, settings.uri, settings.uri.split("://")[-1]):
        if secret:
            text = text.replace(secret, "***")
    return text[:300]


def _load_verified_delta():
    snapshot = json.loads((ROOT / SNAPSHOT_FILE).read_text(encoding="utf-8"))
    errors = kg_sync.validate(snapshot) + kg_sync.check_fresh(snapshot)
    if errors:
        return None, errors
    delta = build_p1_delta(snapshot, load_sources(ROOT))
    seed_errors = kg_sync.validate(delta.seed_snapshot)
    if seed_errors:
        return None, seed_errors
    return delta, []


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LUMI V3 P1 전용 Neo4j 안전 이관 도구(기본: dry-run)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="기본값: Neo4j 접속 없이 원본·P1 델타 검증만 수행")
    mode.add_argument("--inspect-db", action="store_true", help="읽기 전용: 대상 DB 상태 해시·충돌·변경 계획 확인")
    mode.add_argument("--apply", action="store_true", help="실제 쓰기: 명시적 승인 옵션과 해시 일치 필요")

    parser.add_argument("--approve-p1-write", action="store_true", help="--apply 시 실제 DB 쓰기 명시 승인")
    parser.add_argument("--target-uri", default="", help="승인 대상 NEO4J_URI (.env 값과 일치해야 함)")
    parser.add_argument("--target-database", default="", help="승인 대상 NEO4J_DATABASE (.env 값과 일치해야 함)")
    parser.add_argument("--expected-digest", default="", help="승인된 P1 source_digest SHA-256")
    parser.add_argument("--expected-state-hash", default="", help="--inspect-db에서 확인한 현재 DB 상태 해시")
    parser.add_argument("--allow-extra-node", action="append", default=[], help="삭제하지 않고 보존할 추가 LUMI 노드 ID")
    parser.add_argument("--allow-extra-edge", action="append", default=[], help="삭제하지 않고 보존할 추가 LUMI 관계 key")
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
                ("--approve-p1-write", args.approve_p1_write),
                ("--target-uri", args.target_uri),
                ("--target-database", args.target_database),
                ("--expected-digest", args.expected_digest),
                ("--expected-state-hash", args.expected_state_hash),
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

    try:
        delta, errors = _load_verified_delta()
    except Exception as exc:
        print(f"P1 원본 검증 실패: {exc}", file=sys.stderr)
        return 1
    if errors or delta is None:
        for error in errors:
            print(error, file=sys.stderr)
        return 1

    print(f"P1 source_digest: {delta.source_digest}")
    print(
        f"P1 델타 요약: 기준 노드 {len(delta.base_nodes)}개 -> 시드 {len(delta.seed_nodes)}개 "
        f"(신규 {len(delta.created_nodes)}개), 속성 추가 대상 {len(delta.property_patches)}노드/"
        f"{delta.added_property_count}속성, 관계 {len(delta.expected_edges)}개 보존(삭제 0건)"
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
            db_state = read_database_state(driver, settings.database)
            plan = plan_p1_migration(
                delta,
                db_state,
                allowed_extra_node_ids=args.allow_extra_node,
                allowed_extra_edge_keys=args.allow_extra_edge,
            )
            inv = plan.unmarked_inventory
            print(f"DB state_hash: {plan.state_hash}")
            print(
                f"비표시 인벤토리(보존 대상): 노드 {inv['unmarked_nodes']}개 · "
                f"관계 {inv['unmarked_edges']}개 · 교차 연결 {inv['cross_edges']}개"
            )
            if plan.preserved_extra_nodes or plan.preserved_extra_edges:
                print(
                    f"허용된 추가 LUMI 보존 항목: 노드 {len(plan.preserved_extra_nodes)}개 · "
                    f"관계 {len(plan.preserved_extra_edges)}개"
                )
            if plan.conflicts:
                print(f"충돌 발견({len(plan.conflicts)}건) — 쓰기 불가:", file=sys.stderr)
                for item in plan.conflicts[:SHOWN_CONFLICTS]:
                    print(f"- {item}", file=sys.stderr)
                return 1
            if plan.already_migrated:
                print("이미 P1 이관이 적용되어 있습니다(예정 변경 0건).")
            else:
                print(
                    f"예정 변경(삭제 0건): 신규 노드 {len(plan.nodes_to_create)}개 · "
                    f"속성 추가 {len(plan.property_patches)}노드/{plan.pending_property_count}속성"
                )
            return 0

        approval = MigrationApproval(
            approve_write=args.approve_p1_write,
            target_uri=args.target_uri,
            target_database=args.target_database,
            expected_digest=args.expected_digest,
            expected_state_hash=args.expected_state_hash,
        )
        try:
            report = apply_p1_migration(
                driver,
                settings.database,
                delta,
                approval,
                actual_uri=settings.uri,
                allowed_extra_node_ids=args.allow_extra_node,
                allowed_extra_edge_keys=args.allow_extra_edge,
            )
        except MigrationConflictError as exc:
            print(f"충돌로 인해 쓰기를 중단했습니다({len(exc.conflicts)}건):", file=sys.stderr)
            for item in exc.conflicts[:SHOWN_CONFLICTS]:
                print(f"- {item}", file=sys.stderr)
            return 1
        except MigrationError as exc:
            print(f"이관 검증 실패: {_safe(str(exc), settings)}", file=sys.stderr)
            return 1
        except Exception as exc:
            code = getattr(exc, "code", None) or "-"
            message = getattr(exc, "message", None) or str(exc)
            print(f"Neo4j 이관 중 오류({type(exc).__name__}, {code}): {_safe(message, settings)}", file=sys.stderr)
            return 1
    finally:
        driver.close()

    inv = report.unmarked_inventory
    if report.already_migrated:
        print("이미 P1 이관이 완료된 상태입니다(쓰기 0건).")
    else:
        print(
            f"P1 이관 완료(EXPLAIN {report.explained_statements}건, 제약 {len(report.constraints_ensured)}건): "
            f"신규 노드 {report.nodes_created}개 · 속성 추가 {report.nodes_patched}노드/{report.props_added}속성"
        )
        print(f"after_state_hash: {report.after_state_hash}")
    print(
        f"비표시 인벤토리(변화 없음): 노드 {inv['unmarked_nodes']}개 · "
        f"관계 {inv['unmarked_edges']}개 · 교차 연결 {inv['cross_edges']}개"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
