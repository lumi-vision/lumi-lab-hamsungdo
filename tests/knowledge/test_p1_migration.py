"""P4.1 P1 전용 Neo4j 안전 이관 도구 오프라인 검증(Fake Repository / Mock 드라이버).

실제 AuraDB·테스트 DB에 접속하지 않는다. 실제 트랜잭션·제약·롤백 동작은 실DB 검증 전까지 미검증 상태다.
"""

from __future__ import annotations

import copy
import json
import re
import sys

import pytest

from knowledge.graph.build import SNAPSHOT_FILE, load_sources
from knowledge.graph.graph import MemoryGraph
from knowledge.graph.migration import (
    MigrationApproval,
    MigrationConflictError,
    MigrationError,
    build_p1_delta,
    edge_key,
    plan_p1_migration,
)
from knowledge.graph.neo4j_backend import Neo4jKnowledgeGraph
from shared.config import PROJECT_ROOT
from tests.knowledge.test_kg_neo4j import ConstraintError, FakeDriver, FakeRecord, FakeSession, PASSWORD, lumi, write_env

sys.path.insert(0, str(PROJECT_ROOT / "scripts" / "knowledge"))
import kg_sync  # noqa: E402
import p1_migrate  # noqa: E402
from p1_migrate import (  # noqa: E402
    CREATE_CONSTRAINT_TEMPLATE,
    CREATE_NODE_TEMPLATE,
    P1_READ_STATEMENTS,
    PATCH_NODE_PROPS,
    apply_p1_migration,
    read_database_state,
)

TEST_URI = "neo4j+s://p1-test-only.example.invalid"
TEST_DB = "lumi_p1_test"
EXPECTED_DIGEST = "45c158688256616548769b63475052b184740a8851eb6ec47c931d17e6c37d60"


class FakeTransaction:
    """In-memory single-transaction mock that reverts staged state on rollback()."""

    def __init__(self, driver: TransactionalFakeDriver) -> None:
        self.driver = driver
        self._snapshot_nodes = copy.deepcopy(driver.nodes)
        self._snapshot_rels = copy.deepcopy(driver.rels)
        self.closed = False
        self.driver.tx_opened += 1

    def run(self, statement: str, parameters=None):
        assert not self.closed
        self.driver.tx_statements.append((statement, copy.deepcopy(parameters or {})))
        self.driver.statements.append((statement, copy.deepcopy(parameters or {}), "TX_WRITE"))
        return [FakeRecord(row) for row in self.driver.execute(statement, parameters or {})]

    def commit(self) -> None:
        assert not self.closed
        self.closed = True
        self.driver.tx_committed += 1

    def rollback(self) -> None:
        if not self.closed:
            self.driver.nodes = self._snapshot_nodes
            self.driver.rels = self._snapshot_rels
            self.closed = True
            self.driver.tx_rolled_back += 1


class TransactionalFakeSession(FakeSession):
    def begin_transaction(self) -> FakeTransaction:
        return FakeTransaction(self.driver)


class TransactionalFakeDriver(FakeDriver):
    """FakeDriver extended with p1_migrate:* handlers and explicit single-tx rollback tracking."""

    def __init__(self, reverse: bool = True) -> None:
        super().__init__(reverse=reverse)
        self.tx_opened = 0
        self.tx_committed = 0
        self.tx_rolled_back = 0
        self.tx_statements: list[tuple[str, dict]] = []
        self.fail_on_tag: dict[str, Exception] = {}
        self.override_patch_count: int | None = None

    def session(self, database=None, default_access_mode=None):
        assert database
        if self.fail:
            raise self.fail
        return TransactionalFakeSession(self, default_access_mode)

    def execute(self, statement, params):
        if not statement.startswith("EXPLAIN "):
            tag = re.match(r"// (\S+)\n", statement).group(1)
            if tag in self.fail_on_tag:
                raise self.fail_on_tag[tag]
        return super().execute(statement, params)

    def q_p1_migrate_read_nodes(self, statement, params):
        return self.q_kg_sync_read_nodes(statement, params)

    def q_p1_migrate_read_edges(self, statement, params):
        return self.q_kg_sync_read_edges(statement, params)

    def q_p1_migrate_unmarked_nodes(self, statement, params):
        return self.q_kg_sync_unmarked_nodes(statement, params)

    def q_p1_migrate_unmarked_edges(self, statement, params):
        return self.q_kg_sync_unmarked_edges(statement, params)

    def q_p1_migrate_cross_edges(self, statement, params):
        count = sum(
            1
            for rel in self.rels.values()
            if lumi(self.nodes[rel["start"]]) != lumi(self.nodes[rel["end"]])
        )
        return [{"count": count}]

    def q_p1_migrate_constraint(self, statement, params):
        return self.q_kg_sync_constraint(statement, params)

    def q_p1_migrate_create_node(self, statement, params):
        label = re.search(r"MERGE \(n:KG:(\w+) \{id: row\.id, kg: 'lumi'\}\)", statement).group(1)
        count = 0
        for row in params["rows"]:
            found = [
                k
                for k, n in self.nodes.items()
                if {"KG", label} <= n["labels"] and lumi(n) and n["props"].get("id") == row["id"]
            ]
            if not found:
                for constrained in self.constraints.values():
                    if constrained in {"KG", label} and any(
                        constrained in n["labels"] and n["props"].get("id") == row["id"]
                        for n in self.nodes.values()
                    ):
                        raise ConstraintError(f"{constrained}.id 고유 제약 위반: {row['id']}")
                props = copy.deepcopy(row["props"])
                props["id"] = row["id"]
                props["kg"] = "lumi"
                self.add_node({"KG", label}, props)
            count += 1
        return [{"count": count}]

    def q_p1_migrate_patch_node_props(self, statement, params):
        matched = 0
        for row in params["rows"]:
            found = [
                k
                for k, n in self.nodes.items()
                if "KG" in n["labels"]
                and row["label"] in n["labels"]
                and len(n["labels"]) == 2
                and lumi(n)
                and n["props"].get("id") == row["id"]
                and all(key not in n["props"] for key in row["props"])
            ]
            for key in found:
                self.nodes[key]["props"].update(copy.deepcopy(row["props"]))
                matched += 1
        if self.override_patch_count is not None:
            return [{"count": self.override_patch_count}]
        return [{"count": matched}]


@pytest.fixture(scope="module")
def base_snapshot():
    return json.loads((PROJECT_ROOT / SNAPSHOT_FILE).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def delta(base_snapshot):
    return build_p1_delta(base_snapshot, load_sources(PROJECT_ROOT))


def _seeded_v25_driver(base_snapshot, *, with_unmarked: bool = True) -> TransactionalFakeDriver:
    driver = TransactionalFakeDriver()
    kg_sync.sync(driver, TEST_DB, base_snapshot)
    if with_unmarked:
        other_a = driver.add_node({"OtherProject"}, {"id": "other:1", "name": "preserved-a"})
        other_b = driver.add_node({"OtherProject"}, {"id": "other:2", "name": "preserved-b"})
        driver.add_rel("LINKS_TO", other_a, other_b, {"note": "internal"})
        lumi_rule = driver.kg_node("rule:O01")
        assert lumi_rule is not None
        driver.add_rel("REFERENCES_LUMI", other_a, lumi_rule, {"note": "cross"})
    driver.statements.clear()
    driver.explained.clear()
    return driver


# --- 1. 오프라인 델타·안전 불변식·기본 dry-run -----------------------------------------------------------------


def test_p1_delta_is_strictly_additive_and_matches_kg_sync_keys(base_snapshot, delta):
    assert delta.source_digest == EXPECTED_DIGEST
    assert len(delta.base_nodes) == 337
    assert len(delta.seed_nodes) == 338
    assert [n["id"] for n in delta.created_nodes] == ["knowledge:approved"]
    assert delta.added_property_count == 204
    assert len(delta.expected_edges) == 583
    for edge in base_snapshot["edges"]:
        assert edge_key(edge) == kg_sync.edge_key(edge)


def test_p1_cypher_contains_no_delete_remove_or_full_overwrite():
    rendered_create = CREATE_NODE_TEMPLATE.format(label="KnowledgeSet")
    rendered_constraint = CREATE_CONSTRAINT_TEMPLATE.format(name="kg_knowledgeset_id", label="KnowledgeSet")
    all_statements = (*P1_READ_STATEMENTS, rendered_constraint, rendered_create, PATCH_NODE_PROPS)
    for stmt in all_statements:
        upper = stmt.upper()
        assert "DELETE" not in upper
        assert "REMOVE" not in upper
        assert "SET N =" not in upper
        assert "SET R =" not in upper
        assert "{{" not in stmt and "}}" not in stmt
    assert "MATCH (n:KG {id: row.id, kg: 'lumi'})" in PATCH_NODE_PROPS
    assert "MERGE (n:KG:KnowledgeSet {id: row.id, kg: 'lumi'})" in rendered_create


def test_kg_sync_p1_remains_blocked_from_write_mode():
    with pytest.raises(SystemExit) as exc:
        kg_sync.main(["--p1"])
    assert exc.value.code == 2


def test_cli_default_and_dry_run_never_connect_to_db(capsys):
    for argv in ([], ["--dry-run"]):
        code = p1_migrate.main(argv, connect=lambda s: pytest.fail("dry-run에서 DB에 접속하면 안 됨"))
        out = capsys.readouterr().out
        assert code == 0
        assert EXPECTED_DIGEST in out
        assert "삭제 0건" in out
        assert "Neo4j에 접속하지 않았습니다" in out


# --- 2. 읽기 전용 점검 및 승인 가드 -----------------------------------------------------------------------------


def test_inspect_db_is_read_only_and_reports_inventory(tmp_path, capsys, base_snapshot):
    env = write_env(tmp_path, NEO4J_URI=TEST_URI, NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD, NEO4J_DATABASE=TEST_DB)
    driver = _seeded_v25_driver(base_snapshot)
    code = p1_migrate.main(
        ["--inspect-db", "--target-uri", TEST_URI, "--target-database", TEST_DB],
        connect=lambda s: driver,
        env_file=env,
    )
    out = capsys.readouterr()
    assert code == 0
    assert "신규 노드 1개" in out.out and "204속성" in out.out
    assert "노드 2개 · 관계 2개 · 교차 연결 1개" in out.out
    assert driver.tx_opened == 0
    assert all(mode == "READ" for _, _, mode in driver.statements)
    assert PASSWORD not in out.out and PASSWORD not in out.err


def test_apply_requires_explicit_approval_and_matching_hashes(tmp_path, capsys, base_snapshot, delta):
    env = write_env(tmp_path, NEO4J_URI=TEST_URI, NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD, NEO4J_DATABASE=TEST_DB)
    driver = _seeded_v25_driver(base_snapshot)
    state = read_database_state(driver, TEST_DB)

    # 필수 승인 인자 누락 시 파서 단계에서 차단
    with pytest.raises(SystemExit) as exc:
        p1_migrate.main(["--apply", "--target-uri", TEST_URI, "--target-database", TEST_DB], env_file=env)
    assert exc.value.code == 2

    # 대상 URI 불일치 → 연결 전 중단
    code = p1_migrate.main(
        [
            "--apply", "--approve-p1-write",
            "--target-uri", "neo4j+s://wrong-host.invalid",
            "--target-database", TEST_DB,
            "--expected-digest", delta.source_digest,
            "--expected-state-hash", state.state_hash,
        ],
        connect=lambda s: pytest.fail("URI 불일치 시 드라이버를 열면 안 됨"),
        env_file=env,
    )
    assert code == 1

    # 원본 digest 불일치 → 쓰기 0건
    with pytest.raises(MigrationError, match="expected-digest"):
        apply_p1_migration(
            driver,
            TEST_DB,
            delta,
            MigrationApproval(True, TEST_URI, TEST_DB, "0" * 64, state.state_hash),
            actual_uri=TEST_URI,
        )
    assert driver.tx_opened == 0

    # 현재 DB state_hash 불일치 → 쓰기 0건
    with pytest.raises(MigrationError, match="expected-state-hash"):
        apply_p1_migration(
            driver,
            TEST_DB,
            delta,
            MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, "f" * 64),
            actual_uri=TEST_URI,
        )
    assert driver.tx_opened == 0


# --- 3. 충돌 감지 시 쓰기 중단 ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario,expected_fragment",
    [
        ("duplicate_id", "중복 노드 ID"),
        ("label_conflict", "라벨 충돌"),
        ("base_prop_drift", "원본과 다른 승인 속성"),
        ("p1_prop_conflict", "기존 P1 속성 충돌"),
        ("unapproved_extra_prop", "승인되지 않은 기존 속성"),
        ("unexpected_lumi_node", "예상 밖 LUMI 노드"),
        ("missing_base_node", "기준 노드 누락"),
        ("edge_drift", "기준 관계 내용 불일치"),
    ],
)
def test_conflicts_abort_before_any_write_or_constraint(base_snapshot, delta, scenario, expected_fragment):
    driver = _seeded_v25_driver(base_snapshot, with_unmarked=False)
    rule_key = driver.kg_node("rule:O01")
    assert rule_key is not None

    if scenario == "duplicate_id":
        driver.add_node({"KG", "Rule"}, copy.deepcopy(driver.nodes[rule_key]["props"]))
    elif scenario == "label_conflict":
        driver.nodes[rule_key]["labels"] = {"KG", "Claim"}
    elif scenario == "base_prop_drift":
        base_prop_key = next(iter(delta.base_nodes["rule:O01"]["props"]))
        driver.nodes[rule_key]["props"][base_prop_key] = "tampered"
    elif scenario == "p1_prop_conflict":
        driver.nodes[rule_key]["props"]["answer_sources"] = ["WRONG-CARD"]
    elif scenario == "unapproved_extra_prop":
        driver.nodes[rule_key]["props"]["manual_note"] = "do-not-overwrite"
    elif scenario == "unexpected_lumi_node":
        driver.add_node({"KG", "Note"}, {"id": "note:unexpected", "kg": "lumi"})
    elif scenario == "missing_base_node":
        driver.detach_delete([rule_key])
    elif scenario == "edge_drift":
        first_lumi_rel = next(k for k, rel in driver.rels.items() if lumi(rel))
        driver.rels[first_lumi_rel]["props"]["seq"] = 999999

    before_state = read_database_state(driver, TEST_DB)
    plan = plan_p1_migration(delta, before_state)
    assert any(expected_fragment in item for item in plan.conflicts)

    driver.statements.clear()
    approval = MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, before_state.state_hash)
    with pytest.raises(MigrationConflictError) as exc:
        apply_p1_migration(driver, TEST_DB, delta, approval, actual_uri=TEST_URI)
    assert any(expected_fragment in item for item in exc.value.conflicts)
    assert driver.tx_opened == 0
    assert not any(mode != "READ" for _, _, mode in driver.statements)


def test_allowed_extra_lumi_node_is_preserved_without_deletion(base_snapshot, delta):
    driver = _seeded_v25_driver(base_snapshot)
    extra_key = driver.add_node({"KG", "CustomNote"}, {"id": "custom:keep", "kg": "lumi", "note": "keep"})
    before = read_database_state(driver, TEST_DB)
    approval = MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, before.state_hash)
    report = apply_p1_migration(
        driver,
        TEST_DB,
        delta,
        approval,
        actual_uri=TEST_URI,
        allowed_extra_node_ids=("custom:keep",),
    )
    assert report.applied is True
    assert extra_key in driver.nodes
    assert driver.nodes[extra_key]["props"]["note"] == "keep"


# --- 4. 단일 트랜잭션 적용·멱등성·조회 호환성 -------------------------------------------------------------------


def test_apply_single_transaction_is_idempotent_and_preserves_unmarked(tmp_path, capsys, base_snapshot, delta):
    env = write_env(tmp_path, NEO4J_URI=TEST_URI, NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD, NEO4J_DATABASE=TEST_DB)
    driver = _seeded_v25_driver(base_snapshot)
    before = read_database_state(driver, TEST_DB)
    assert before.unmarked_inventory == {"unmarked_nodes": 2, "unmarked_edges": 2, "cross_edges": 1}

    # 1차 적용
    code1 = p1_migrate.main(
        [
            "--apply", "--approve-p1-write",
            "--target-uri", TEST_URI,
            "--target-database", TEST_DB,
            "--expected-digest", delta.source_digest,
            "--expected-state-hash", before.state_hash,
        ],
        connect=lambda s: driver,
        env_file=env,
    )
    out1 = capsys.readouterr()
    assert code1 == 0
    assert "신규 노드 1개" in out1.out and "204속성" in out1.out
    assert PASSWORD not in out1.out and TEST_URI not in out1.out
    assert driver.tx_opened == 1 and driver.tx_committed == 1 and driver.tx_rolled_back == 0
    assert "kg_knowledgeset_id" in driver.constraints
    assert len(driver.explained) >= 10
    assert kg_sync.compare(driver, TEST_DB, delta.seed_snapshot) == []

    # 비표시 노드·관계·교차 연결 100% 보존
    after = read_database_state(driver, TEST_DB)
    assert after.unmarked_inventory == before.unmarked_inventory

    # Neo4jKnowledgeGraph 읽기 호환성 확인
    neo_graph = Neo4jKnowledgeGraph(driver, TEST_DB)
    mem_graph = MemoryGraph(delta.seed_snapshot)
    assert neo_graph.definitions().model_dump() == mem_graph.definitions().model_dump()
    assert neo_graph.research().rules == mem_graph.research().rules
    assert neo_graph.research().cards == mem_graph.research().cards
    assert neo_graph.research().passage_metadata == mem_graph.research().passage_metadata

    # 2차 반복 실행: 쓰기 트랜잭션 0회, 변경 0건
    code2 = p1_migrate.main(
        [
            "--apply", "--approve-p1-write",
            "--target-uri", TEST_URI,
            "--target-database", TEST_DB,
            "--expected-digest", delta.source_digest,
            "--expected-state-hash", after.state_hash,
        ],
        connect=lambda s: driver,
        env_file=env,
    )
    out2 = capsys.readouterr()
    assert code2 == 0
    assert "쓰기 0건" in out2.out
    assert driver.tx_opened == 1 and driver.tx_committed == 1 and driver.tx_rolled_back == 0


# --- 5. 실패 처리 및 롤백 요청 검증 -----------------------------------------------------------------------------


def test_mid_transaction_error_rolls_back_all_writes(base_snapshot, delta):
    driver = _seeded_v25_driver(base_snapshot)
    before = read_database_state(driver, TEST_DB)
    driver.fail_on_tag["p1_migrate:patch_node_props"] = RuntimeError("simulated connection drop")
    approval = MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, before.state_hash)

    with pytest.raises(RuntimeError, match="simulated connection drop"):
        apply_p1_migration(driver, TEST_DB, delta, approval, actual_uri=TEST_URI)

    assert driver.tx_opened == 1
    assert driver.tx_committed == 0
    assert driver.tx_rolled_back == 1
    # 롤백 후 knowledge:approved가 남지 않고 state_hash가 원복되어야 한다
    assert driver.kg_node("knowledge:approved") is None
    assert read_database_state(driver, TEST_DB).state_hash == before.state_hash


def test_patch_count_mismatch_inside_tx_rolls_back(base_snapshot, delta):
    driver = _seeded_v25_driver(base_snapshot)
    before = read_database_state(driver, TEST_DB)
    driver.override_patch_count = 1
    approval = MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, before.state_hash)

    with pytest.raises(MigrationConflictError, match="속성 추가 대상 수 불일치"):
        apply_p1_migration(driver, TEST_DB, delta, approval, actual_uri=TEST_URI)

    assert driver.tx_opened == 1
    assert driver.tx_committed == 0
    assert driver.tx_rolled_back == 1
    assert read_database_state(driver, TEST_DB).state_hash == before.state_hash


def test_preflight_explain_failure_aborts_before_constraints_and_tx(base_snapshot, delta):
    driver = _seeded_v25_driver(base_snapshot)
    before = read_database_state(driver, TEST_DB)
    driver.explain_error = RuntimeError("syntax error in EXPLAIN")
    approval = MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, before.state_hash)

    with pytest.raises(RuntimeError, match="syntax error in EXPLAIN"):
        apply_p1_migration(driver, TEST_DB, delta, approval, actual_uri=TEST_URI)

    assert driver.tx_opened == 0
    assert "kg_knowledgeset_id" not in driver.constraints
    assert read_database_state(driver, TEST_DB).state_hash == before.state_hash
