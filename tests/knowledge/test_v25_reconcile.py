"""단계 A 전용 제한적 V2.5 기준선 반영(v25_reconcile.py) 오프라인 단위 검증(FakeDriver).

실제 AuraDB에 접속하지 않는다. 실제 트랜잭션·롤백 및 복원은 실DB 검증 전까지 미검증 상태다.
"""

from __future__ import annotations

import copy
import json
import sys

import pytest

from knowledge.graph.build import SNAPSHOT_FILE, load_sources
from knowledge.graph.graph import MemoryGraph
from knowledge.graph.migration import (
    MigrationApproval,
    MigrationConflictError,
    MigrationError,
    build_p1_delta,
)
from knowledge.graph.neo4j_backend import Neo4jKnowledgeGraph
from shared.config import PROJECT_ROOT
from tests.knowledge.test_kg_neo4j import ConstraintError, PASSWORD, lumi, write_env
from tests.knowledge.test_p1_migration import TEST_DB, TEST_URI, TransactionalFakeDriver

sys.path.insert(0, str(PROJECT_ROOT / "scripts" / "knowledge"))
import kg_sync  # noqa: E402
import p1_migrate  # noqa: E402
import v25_reconcile  # noqa: E402


class ReconcileFakeDriver(TransactionalFakeDriver):
    """TransactionalFakeDriver extended with v25_reconcile:* Cypher handlers."""

    def __init__(self, reverse: bool = True) -> None:
        super().__init__(reverse=reverse)
        self.override_counts: dict[str, int] = {}
        self.corrupt_before_commit: bool = False

    def q_v25_reconcile_create_passage(self, statement, params):
        count = 0
        for row in params["rows"]:
            if any(n["props"].get("id") == row["id"] and "KG" in n["labels"] for n in self.nodes.values()):
                raise ConstraintError(f"KG.id 고유 제약 위반: {row['id']}")
            props = copy.deepcopy(row["props"])
            props["id"] = row["id"]
            props["kg"] = "lumi"
            self.add_node({"KG", "Passage"}, props)
            count += 1
        return [{"count": self.override_counts.get("create_passage", count)}]

    def _create_edge(self, kind: str, params):
        count = 0
        for row in params["rows"]:
            start = self.kg_node(row["source"])
            end = self.kg_node(row["target"])
            if start is not None and end is not None:
                props = copy.deepcopy(row["props"])
                props["key"] = row["key"]
                props["seq"] = row["seq"]
                props["kg"] = "lumi"
                self.add_rel(kind, start, end, props)
                count += 1
        return [{"count": self.override_counts.get(f"create_edge_{kind.lower()}", count)}]

    def q_v25_reconcile_create_edge_cites(self, statement, params):
        return self._create_edge("CITES", params)

    def q_v25_reconcile_create_edge_in(self, statement, params):
        return self._create_edge("IN", params)

    def q_v25_reconcile_update_prop_cas(self, statement, params):
        matched = 0
        for row in params["rows"]:
            for node in self.nodes.values():
                if (
                    "KG" in node["labels"]
                    and row["label"] in node["labels"]
                    and len(node["labels"]) == 2
                    and lumi(node)
                    and node["props"].get("id") == row["id"]
                    and node["props"].get(row["prop"]) == row["old_value"]
                ):
                    node["props"].update(copy.deepcopy(row["patch"]))
                    matched += 1
        return [{"count": self.override_counts.get("update_prop_cas", matched)}]

    def q_v25_reconcile_update_edge_seq_cas(self, statement, params):
        matched = 0
        for row in params["rows"]:
            for rel in self.rels.values():
                if (
                    lumi(rel)
                    and rel["type"] == row["type"]
                    and rel["props"].get("key") == row["key"]
                    and rel["props"].get("seq") == row["old_seq"]
                    and self.nodes[rel["start"]]["props"].get("id") == row["source"]
                    and self.nodes[rel["end"]]["props"].get("id") == row["target"]
                ):
                    rel["props"]["seq"] = row["new_seq"]
                    matched += 1
        if self.corrupt_before_commit:
            # 커밋 전 내부 검증 실패 시 롤백 동작을 시험하기 위해 의도적 불일치 주입
            self.add_node({"KG", "Unexpected"}, {"id": "unexpected:in-tx", "kg": "lumi"})
        return [{"count": self.override_counts.get("update_edge_seq_cas", matched)}]


@pytest.fixture(scope="module")
def base_snapshot():
    return json.loads((PROJECT_ROOT / SNAPSHOT_FILE).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def delta(base_snapshot):
    return build_p1_delta(base_snapshot, load_sources(PROJECT_ROOT))


def _seeded_older_aura_driver(base_snapshot) -> ReconcileFakeDriver:
    """Seed a FakeDriver reproducing the exact pre-V2.5 AuraDB state (336 nodes, 581 edges)."""
    driver = ReconcileFakeDriver()
    kg_sync.sync(driver, TEST_DB, base_snapshot)

    # 1. Remove passage:W79#14 and its 2 edges (seq 89 and seq 418)
    p14 = driver.kg_node("passage:W79#14")
    assert p14 is not None
    driver.detach_delete([p14])

    # 2. Shift remaining seqs back by -1 (90..417) and -2 (419..582)
    for rel in driver.rels.values():
        if not lumi(rel):
            continue
        seq = rel["props"]["seq"]
        if 90 <= seq <= 417:
            rel["props"]["seq"] = seq - 1
        elif seq >= 419:
            rel["props"]["seq"] = seq - 2

    # 3. Revert 75 CodeSymbol.file + 2 EngineVersion.config prefixes and 4 claim:W79-7 fields
    for node in driver.nodes.values():
        if not lumi(node):
            continue
        if "CodeSymbol" in node["labels"] and str(node["props"].get("file", "")).startswith("core/engine/runner/"):
            node["props"]["file"] = "web_player/colab/" + node["props"]["file"][len("core/engine/runner/"):]
        if "EngineVersion" in node["labels"] and str(node["props"].get("config", "")).startswith("core/engine/runner/"):
            node["props"]["config"] = "web_player/colab/" + node["props"]["config"][len("core/engine/runner/"):]
        if node["props"].get("id") == "claim:W79-7":
            for field in ("claim", "condition", "kind", "limit"):
                node["props"][field] = f"old-{field}-text"

    driver.statements.clear()
    driver.explained.clear()
    return driver


# --- 1. Cypher 안전성 & 기본 dry-run ---------------------------------------------------------------------------


def test_v25_reconcile_cypher_has_no_delete_remove_overwrite_or_double_braces():
    for stmt in v25_reconcile.V25_WRITE_STATEMENTS:
        upper = stmt.upper()
        assert "DELETE" not in upper
        assert "REMOVE" not in upper
        assert "SET N =" not in upper
        assert "SET R =" not in upper
        assert "{{" not in stmt and "}}" not in stmt


def test_v25_reconcile_default_dry_run_never_connects(capsys):
    for argv in ([], ["--dry-run"]):
        code = v25_reconcile.main(argv, connect=lambda s: pytest.fail("dry-run에서 접속 금지"))
        out = capsys.readouterr().out
        assert code == 0
        assert "Neo4j에 접속하지 않았습니다" in out


# --- 2. 읽기 점검 & 예상 밖 데이터 차단 -------------------------------------------------------------------------


def test_inspect_db_matches_exact_four_approved_deltas(tmp_path, capsys, base_snapshot):
    env = write_env(tmp_path, NEO4J_URI=TEST_URI, NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD, NEO4J_DATABASE=TEST_DB)
    driver = _seeded_older_aura_driver(base_snapshot)
    code = v25_reconcile.main(
        ["--inspect-db", "--target-uri", TEST_URI, "--target-database", TEST_DB],
        connect=lambda s: driver,
        env_file=env,
    )
    out = capsys.readouterr()
    assert code == 0
    assert "구절 노드 +1, 관계 +2, 승인 속성 81건, 관계 seq 492건" in out.out
    assert driver.tx_opened == 0
    assert all(mode == "READ" for _, _, mode in driver.statements)
    assert PASSWORD not in out.out and PASSWORD not in out.err


@pytest.mark.parametrize(
    "scenario,expected_fragment",
    [
        ("unmarked_node", "예상 밖 비표시/교차 데이터"),
        ("extra_lumi_node", "예상 밖 LUMI 노드"),
        ("unapproved_missing_node", "승인 범위 밖 누락 노드"),
        ("unapproved_prop_change", "승인 범위 밖 속성 차이"),
        ("bad_path_prefix", "승인 범위 밖 속성 차이"),
        ("partial_already_applied_prop", "예정 변경 건수가 승인된 전체 V2.5 차이와 다릅니다"),
        ("bad_seq_shift", "승인 범위 밖 관계 seq 차이"),
    ],
)
def test_unexpected_drift_aborts_before_write(base_snapshot, scenario, expected_fragment):
    driver = _seeded_older_aura_driver(base_snapshot)

    if scenario == "unmarked_node":
        driver.add_node({"Other"}, {"id": "other:1"})
    elif scenario == "extra_lumi_node":
        driver.add_node({"KG", "Note"}, {"id": "note:extra", "kg": "lumi"})
    elif scenario == "unapproved_missing_node":
        driver.detach_delete([driver.kg_node("rule:O01")])
    elif scenario == "unapproved_prop_change":
        driver.nodes[driver.kg_node("claim:W79-1")]["props"]["claim"] = "tampered"
    elif scenario == "bad_path_prefix":
        code_key = next(k for k, n in driver.nodes.items() if "CodeSymbol" in n["labels"] and lumi(n))
        driver.nodes[code_key]["props"]["file"] = "unexpected/prefix/config.py"
    elif scenario == "partial_already_applied_prop":
        code_key = next(k for k, n in driver.nodes.items() if "CodeSymbol" in n["labels"] and lumi(n))
        driver.nodes[code_key]["props"]["file"] = "core/engine/runner/" + driver.nodes[code_key]["props"]["file"][len("web_player/colab/"):]
    elif scenario == "bad_seq_shift":
        rel = next(r for r in driver.rels.values() if lumi(r) and r["props"]["seq"] == 100)
        rel["props"]["seq"] = 999

    before = p1_migrate.read_database_state(driver, TEST_DB)
    plan = v25_reconcile.plan_v25_reconcile(base_snapshot, before)
    assert any(expected_fragment in item for item in plan.conflicts)

    approval = v25_reconcile.ReconcileApproval(True, TEST_URI, TEST_DB, before.state_hash, plan.target_state_hash)
    with pytest.raises(MigrationConflictError):
        v25_reconcile.apply_v25_reconcile(driver, TEST_DB, base_snapshot, approval, actual_uri=TEST_URI)
    assert driver.tx_opened == 0


# --- 3. 단계 A → 단계 B 단일 트랜잭션·멱등성·조회 동등성 ---------------------------------------------------------


def test_stage_a_then_stage_b_end_to_end_and_idempotent(tmp_path, capsys, base_snapshot, delta):
    env = write_env(tmp_path, NEO4J_URI=TEST_URI, NEO4J_USERNAME="kg", NEO4J_PASSWORD=PASSWORD, NEO4J_DATABASE=TEST_DB)
    driver = _seeded_older_aura_driver(base_snapshot)
    before = p1_migrate.read_database_state(driver, TEST_DB)
    target_v25 = v25_reconcile.compute_v25_target_state_hash(base_snapshot)

    # 단계 A 실행 (1회차)
    code_a = v25_reconcile.main(
        [
            "--apply", "--approve-v25-reconcile",
            "--target-uri", TEST_URI, "--target-database", TEST_DB,
            "--expected-before-hash", before.state_hash,
            "--expected-target-hash", target_v25,
            "--env-file", str(env),
        ],
        connect=lambda s: driver,
    )
    out_a = capsys.readouterr()
    assert code_a == 0
    assert "구절 노드 +1, 관계 +2, 승인 속성 81건, 관계 seq 492건" in out_a.out
    assert driver.tx_opened == 1 and driver.tx_committed == 1 and driver.tx_rolled_back == 0
    assert kg_sync.compare(driver, TEST_DB, base_snapshot) == []

    # 단계 A 반복 실행: 쓰기 0건
    after_a = p1_migrate.read_database_state(driver, TEST_DB)
    assert after_a.state_hash == target_v25
    code_a2 = v25_reconcile.main(
        [
            "--apply", "--approve-v25-reconcile",
            "--target-uri", TEST_URI, "--target-database", TEST_DB,
            "--expected-before-hash", after_a.state_hash,
            "--expected-target-hash", target_v25,
            "--env-file", str(env),
        ],
        connect=lambda s: driver,
    )
    assert code_a2 == 0 and "쓰기 0건" in capsys.readouterr().out
    assert driver.tx_opened == 1

    # 단계 B 실행 (P1 이관)
    code_b = p1_migrate.main(
        [
            "--apply", "--approve-p1-write",
            "--target-uri", TEST_URI, "--target-database", TEST_DB,
            "--expected-digest", delta.source_digest,
            "--expected-state-hash", after_a.state_hash,
            "--env-file", str(env),
        ],
        connect=lambda s: driver,
    )
    assert code_b == 0 and "신규 노드 1개" in capsys.readouterr().out
    assert driver.tx_opened == 2 and driver.tx_committed == 2 and driver.tx_rolled_back == 0
    assert kg_sync.compare(driver, TEST_DB, delta.seed_snapshot) == []

    # 단계 B 반복 실행: 쓰기 0건
    after_b = p1_migrate.read_database_state(driver, TEST_DB)
    code_b2 = p1_migrate.main(
        [
            "--apply", "--approve-p1-write",
            "--target-uri", TEST_URI, "--target-database", TEST_DB,
            "--expected-digest", delta.source_digest,
            "--expected-state-hash", after_b.state_hash,
            "--env-file", str(env),
        ],
        connect=lambda s: driver,
    )
    assert code_b2 == 0 and "쓰기 0건" in capsys.readouterr().out
    assert driver.tx_opened == 2

    # 실제 조회 동등성 확인
    neo_graph = Neo4jKnowledgeGraph(driver, TEST_DB)
    mem_graph = MemoryGraph(delta.seed_snapshot)
    assert neo_graph.definitions().model_dump() == mem_graph.definitions().model_dump()
    assert neo_graph.research().rules == mem_graph.research().rules
    assert neo_graph.research().cards == mem_graph.research().cards
    assert neo_graph.research().passage_metadata == mem_graph.research().passage_metadata


# --- 4. 트랜잭션 실패 및 커밋 전 검증 실패 롤백 ----------------------------------------------------------------


def test_stage_a_rolls_back_on_mid_tx_error_and_pre_commit_mismatch(base_snapshot):
    # (1) 속성 갱신 건수 불일치 시 롤백
    driver = _seeded_older_aura_driver(base_snapshot)
    before = p1_migrate.read_database_state(driver, TEST_DB)
    target_v25 = v25_reconcile.compute_v25_target_state_hash(base_snapshot)
    driver.override_counts["update_prop_cas"] = 80
    approval = v25_reconcile.ReconcileApproval(True, TEST_URI, TEST_DB, before.state_hash, target_v25)

    with pytest.raises(MigrationConflictError, match="승인 속성 갱신 건수 불일치"):
        v25_reconcile.apply_v25_reconcile(driver, TEST_DB, base_snapshot, approval, actual_uri=TEST_URI)
    assert driver.tx_opened == 1 and driver.tx_committed == 0 and driver.tx_rolled_back == 1
    assert driver.kg_node("passage:W79#14") is None
    assert p1_migrate.read_database_state(driver, TEST_DB).state_hash == before.state_hash

    # (2) 커밋 전 내부 목표 상태 불일치 시 커밋하지 않고 롤백
    driver2 = _seeded_older_aura_driver(base_snapshot)
    before2 = p1_migrate.read_database_state(driver2, TEST_DB)
    driver2.corrupt_before_commit = True
    approval2 = v25_reconcile.ReconcileApproval(True, TEST_URI, TEST_DB, before2.state_hash, target_v25)

    with pytest.raises(MigrationConflictError):
        v25_reconcile.apply_v25_reconcile(driver2, TEST_DB, base_snapshot, approval2, actual_uri=TEST_URI)
    assert driver2.tx_opened == 1 and driver2.tx_committed == 0 and driver2.tx_rolled_back == 1
    assert p1_migrate.read_database_state(driver2, TEST_DB).state_hash == before2.state_hash


def test_stage_b_rolls_back_before_commit_on_in_tx_target_mismatch(base_snapshot, delta):
    driver = ReconcileFakeDriver()
    kg_sync.sync(driver, TEST_DB, base_snapshot)
    before = p1_migrate.read_database_state(driver, TEST_DB)
    approval = MigrationApproval(True, TEST_URI, TEST_DB, delta.source_digest, before.state_hash)

    # knowledge:approved 생성 직후 예상 밖 노드를 삽입해 커밋 전 검증을 실패시킴
    orig_patch = driver.q_p1_migrate_patch_node_props

    def _tamper_after_patch(stmt, params):
        res = orig_patch(stmt, params)
        driver.add_node({"KG", "Unexpected"}, {"id": "unexpected:p1-tx", "kg": "lumi"})
        return res

    driver.q_p1_migrate_patch_node_props = _tamper_after_patch
    with pytest.raises(MigrationConflictError):
        p1_migrate.apply_p1_migration(driver, TEST_DB, delta, approval, actual_uri=TEST_URI)
    assert driver.tx_opened == 1 and driver.tx_committed == 0 and driver.tx_rolled_back == 1
    assert driver.kg_node("knowledge:approved") is None
    assert p1_migrate.read_database_state(driver, TEST_DB).state_hash == before.state_hash
