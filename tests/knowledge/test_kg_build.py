"""K-2(명세 13 §5): 매핑 YAML과 원본 JSON·엔진 config.py로 만든 지식그래프 스냅샷 검증.

- 커밋된 knowledge/sources/kg_snapshot.json은 원본으로 다시 만든 결과와 같다(원본만 고치고 스냅샷을 안 만들면 실패).
- 매핑 YAML에는 숫자 값이 없다. 버전별 유형 목록은 엔진 config.py의 LABEL_* 상수에서 읽는다.
- 2026-12-09 검토 결정(근거 역할, provenance, WCAG 2.1 구정의 문서, 규칙 단위 참고, O03 시간 기준)이 그래프에 들어 있다.
- 기준에 연결되지 않은 카드는 실패가 아니라 보고 목록에만 나온다.
- W79-1·2는 12-10 제외 해제로 정적 공간 패턴 기준에 참고(reference)로 이어진다.
- W05는 원고본(카드의 원문 위치가 원고 쪽 기준), F05(Fisher 2005)는 F25와 따로 있는 문서다. F05-1은 해석 주의
  카드라 구절·문서까지만 이어지고 어느 기준·규칙에도 잇지 않는다.
- 원본끼리 맞지 않으면 KGBuildError로 멈춘다.
"""

import copy
import json
import shutil
import sys

import pytest

from knowledge.graph.build import (
    PROVENANCE, KGBuildError, build_snapshot, load_mapping, load_snapshot, load_sources, render,
)
from shared.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "scripts" / "knowledge"))
import kg_build  # noqa: E402


@pytest.fixture(scope="module")
def built():
    return build_snapshot()


def nodes(snapshot, label):
    return {n["id"]: n["props"] for n in snapshot["nodes"] if n["label"] == label}


def edges(snapshot, kind):
    return [e for e in snapshot["edges"] if e["type"] == kind]


def short_id(node_id):
    return node_id.split(":", 1)[1]


def test_committed_snapshot_matches_the_sources(built):
    assert load_snapshot() == built, "원본이 바뀌었습니다. python scripts/knowledge/kg_build.py로 스냅샷을 다시 만드세요."
    assert kg_build.main(["--check"]) == 0


def test_build_is_deterministic_and_render_round_trips(built):
    assert build_snapshot() == built
    assert json.loads(render(built)) == built


def test_mapping_has_no_numeric_values():
    def numbers(value, path):
        if isinstance(value, bool):
            return
        if isinstance(value, (int, float)):
            yield path
        elif isinstance(value, dict):
            for key, item in value.items():
                yield from numbers(item, f"{path}.{key}" if path else str(key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from numbers(item, f"{path}[{index}]")

    assert [path for path in numbers(load_mapping(), "") if path != "schema_version"] == []


def test_engine_hazard_types_come_from_engine_labels(built):
    engines = built["report"]["engines"]
    old, new = engines["lumi-1.0"]["hazard_types"], engines["lumi-1.1"]["hazard_types"]
    assert len(old) == 7 and len(new) == 8 and set(new) - set(old) == {"동적 공간 패턴"}
    assert "안전" not in old + new
    names = {node_id: props["label"] for node_id, props in nodes(built, "HazardType").items()}
    for engine, info in engines.items():
        checked = {names[e["target"]] for e in edges(built, "CHECKS") if e["source"] == f"engine:{engine}"}
        assert checked == set(info["hazard_types"]), engine
    # 1.0은 동적 공간 패턴을 검사하지 않으므로 O08 기준은 1.1 파라미터에만 연결된다.
    targets = {e["target"] for e in edges(built, "IMPLEMENTED_AS") if e["source"].startswith("criterion:O08.")}
    assert targets and all(t.startswith("parameter:lumi-1.1:") for t in targets)
    assert engines["lumi-1.0"]["parameters"] == 30 and engines["lumi-1.1"]["parameters"] == 35


def test_every_criterion_has_parameters_or_its_own_provenance(built):
    implemented = edges(built, "IMPLEMENTED_AS")
    assert {e["props"]["provenance"] for e in implemented} == set(PROVENANCE)
    with_parameters = {e["source"] for e in implemented}
    for node_id, props in nodes(built, "Criterion").items():
        assert (node_id in with_parameters) != ("provenance" in props), node_id
        assert props.get("provenance", PROVENANCE[0]) in PROVENANCE
    assert built["mapping_status"] == "reviewed"


def test_review_decisions_are_in_the_graph(built):
    # SUPPORTED_BY에는 hazard_knowledge.json의 (HazardType)→(Source) 연결도 있다. 기준→카드만 본다.
    role = {(short_id(e["source"]), short_id(e["target"])): e["props"]["role"] for e in edges(built, "SUPPORTED_BY")
            if e["source"].startswith("criterion:")}
    assert all(e["target"].startswith("source:") for e in edges(built, "SUPPORTED_BY")
               if not e["source"].startswith(("criterion:", "rule:", "risk_reason:")))
    assert role[("O04.saturated_red", "W3C-1")] == "reference"          # 현행 정의(WCAG 2.2)
    assert role[("O04.saturated_red", "JOR-5")] == "contrast"           # 구정의와 현행 정의 사이의 공백
    assert role[("O04.chromaticity", "W3C-1")] == "support"
    assert role[("O03.area", "ITU-7")] == role[("O03.area", "JOR-4")] == "contrast"
    assert role[("O03.count", "JOR-4")] == "support"
    for criterion in ("O05.window", "O06.window"):
        assert role[(criterion, "ITU-5")] == role[(criterion, "JOR-6")] == "reference"
    assert role[("O07.cpd", "HAR-2")] == role[("O07.cpd", "F25-1")] == "reference"
    # O03 시간 기준: 휘도 플래시용 JOR 시간 규칙을 장면 전환에 확대 적용(JOR 카드는 참고)
    for criterion, card in (("O03.transition_duration", "JOR-1"), ("O03.sync_window", "JOR-2"),
                            ("O03.ultrafast_merge", "JOR-3")):
        assert role[(criterion, card)] == "reference"
    # R6·R10: 규칙 단위 참고 근거(기준에는 잇지 않는다). F25-10은 12-11 사용자 검증으로 더한 정적 공간 패턴 참고다.
    rule_refs = {(short_id(e["source"]), short_id(e["target"])): e["props"] for e in edges(built, "SUPPORTED_BY")
                 if e["source"].startswith("rule:")}
    assert set(rule_refs) == {("O03", "FLA-2"), ("O07", "W05-2"), ("O07", "F25-10")}
    assert all(props["role"] == "reference" and props["note"] for props in rule_refs.values())
    assert "다른 기준 체계 비교용" in rule_refs[("O07", "W05-2")]["note"]
    assert not any(card in ("FLA-2", "W05-2", "F25-10") for _, card in role)

    provenance = {(short_id(e["source"]), e["target"].rsplit(":", 1)[1]): e["props"]["provenance"]
                  for e in edges(built, "IMPLEMENTED_AS")}
    for criterion in ("O04.saturated_red", "O06.saturated_red"):
        for name in ("sat_red_ratio_min", "sat_red_excess_min"):
            assert provenance[(criterion, name)] == "standard_interpreted"
    for criterion in ("O01.ultrafast_merge", "O04.ultrafast_merge", "O03.ultrafast_merge"):   # R4
        assert provenance[(criterion, "ultrafast_merge_ms")] == "standard_interpreted"
    for criterion, name in (("O03.transition_duration", "max_transition_ms"), ("O03.sync_window", "sync_window_ms")):
        assert provenance[(criterion, name)] == "standard_interpreted"
    for criterion in ("O05.band", "O06.window"):
        assert {v for (c, _), v in provenance.items() if c == criterion} == {"lumi_design"}
    assert provenance[("O08.duration", "pattern_min_duration_sec")] == "lumi_design"
    assert provenance[("O07.duration", "pattern_min_duration_sec")] == "standard_interpreted"

    # C02 = WCAG 2.0/2.1 구정의. 문서는 링크만 두고 어두운 적색 하한 파라미터의 출처로 잇는다.
    document = nodes(built, "Document")["document:WCAG21-2018"]
    assert document["url"].startswith("https://www.w3.org/TR/2018/REC-WCAG21-20180605/#")
    assert document["source_type"] == "web_link" and not {"sha256", "filename"} & document.keys()
    assert {e["source"] for e in edges(built, "SOURCED_FROM")} == {
        "parameter:lumi-1.0:sat_red_excess_min", "parameter:lumi-1.1:sat_red_excess_min"}
    assert nodes(built, "Parameter")["parameter:lumi-1.1:sat_red_excess_min"]["op"] == ">="


def test_unlinked_cards_are_reported_not_fatal(built):
    unlinked = {(item["rule"], item["claim"]): item for item in built["report"]["unlinked_claims"]}
    assert set(unlinked) == {("O03", "FLA-2"), ("O07", "W05-2")}
    assert unlinked[("O03", "FLA-2")]["rule_role"] == unlinked[("O07", "W05-2")]["rule_role"] == "reference"
    # 규칙 출처 밖에서 사용자 결정으로 더한 카드도 이유와 함께 보고한다.
    assert {(item["rule"], item["claim"]) for item in built["report"]["added_sources"]} == {
        ("O03", "JOR-1"), ("O03", "JOR-2"), ("O03", "JOR-3"), ("O07", "F25-10")}
    # 이유를 지워도 빌드는 실패하지 않고 '이유를 적지 않음'으로 알린다.
    mapping = copy.deepcopy(load_mapping())
    _criterion(mapping, "O07.cpd")["reference"].remove("W79-1")
    report = build_snapshot(mapping=mapping)["report"]["unlinked_claims"]
    assert {"rule": "O07", "claim": "W79-1", "reason": "이유를 적지 않음"} in report
    assert built["report"]["parameters_without_criteria"] == ["d65_u_prime", "d65_v_prime", "uv_denom_floor"]


def test_passages_hold_location_only_and_no_notion_links(built):
    allowed = {"document", "index", "pdf_page", "printed_page", "section", "start", "end", "subject"}
    passages = nodes(built, "Passage")
    assert passages
    for props in passages.values():
        assert set(props) <= allowed and len(props["start"]) <= 40 and len(props.get("end", "")) <= 40
    # 끝 문구가 없는 구절은 그 쪽 끝까지 읽는 W79-7의 환자 M.T. 재검사 구절뿐이다(12-11).
    assert [pid for pid, props in passages.items() if "end" not in props] == ["passage:W79#8"]
    assert "notion" not in json.dumps(built).lower()
    cited = {e["target"] for e in edges(built, "CITES")}
    assert cited <= set(passages)


def test_wilkins_manuscript_and_fisher_2005_documents(built):
    documents = nodes(built, "Document")
    wilkins, fisher = documents["document:W05"], documents["document:F05"]
    assert wilkins["filename"] == "Wilkins2005.pdf" and "원고본" in wilkins["title"]
    assert wilkins["url"] == "https://doi.org/10.1111/j.1528-1167.2005.01405.x"   # DOI는 출판본 그대로
    passages = {node_id: props for node_id, props in nodes(built, "Passage").items() if props["document"] == "W05"}
    assert [(p["pdf_page"], p["printed_page"]) for _, p in sorted(passages.items())] == [(9, "9"), (9, "9"), (10, "10")]
    cites = {(e["source"], e["target"]) for e in edges(built, "CITES") if e["target"].startswith("passage:W05")}
    assert cites == {("claim:W05-1", "passage:W05#1"), ("claim:W05-2", "passage:W05#2"),
                     ("claim:W05-2", "passage:W05#3")}
    # Fisher 2005(F05)는 2025 consensus(F25)와 id가 다르다. 12-10부터 해석 주의 카드 F05-1의 구절 셋이 있고,
    # 이 카드는 어느 기준·규칙에도 잇지 않는다(구절·문서까지만).
    assert fisher["url"] == "https://doi.org/10.1111/j.1528-1167.2005.31405.x"
    assert fisher["filename"] == "Fisher2005.pdf"
    assert documents["document:F25"]["url"] == "https://doi.org/10.1111/epi.18702"
    assert {e["source"] for e in edges(built, "IN") if e["target"] == "document:F05"} == {
        "passage:F05#1", "passage:F05#2", "passage:F05#3"}
    assert {e["target"] for e in edges(built, "CITES") if e["source"] == "claim:F05-1"} == {
        "passage:F05#1", "passage:F05#2", "passage:F05#3"}
    # 기준·규칙에는 잇지 않고, 위험 이유의 해석 주의로만 쓴다(12-11 정적 공간 패턴 확정).
    assert {(e["source"], e["type"], e["props"].get("role")) for e in built["edges"] if e["target"] == "claim:F05-1"} == {
        ("risk_reason:RR-O07-1", "SUPPORTED_BY", "caveat"), ("risk_reason:RR-O07-2", "SUPPORTED_BY", "caveat"),
        ("risk_reason:RR-O07-3", "SUPPORTED_BY", "caveat")}


def test_display_types_follow_each_engine_version(built):
    shown = {(e["source"], e["target"], e["props"]["engine"]) for e in edges(built, "SHOWN_AS")}
    assert ("hazard:dynamic_spatial_pattern", "display:공간 패턴", "lumi-1.1") in shown
    assert not any(s == "hazard:dynamic_spatial_pattern" and engine == "lumi-1.0" for s, _, engine in shown)
    for engine in ("lumi-1.0", "lumi-1.1"):
        assert {t for s, t, e in shown if s == "hazard:intersection" and e == engine} == {
            "display:휘도 플래시", "display:빠른 장면 전환"}
    # 연장 유형은 표시 정책이 정해지지 않아 표시 유형이 없다.
    assert not {s for s, _, _ in shown} & {"hazard:luminance_extended", "hazard:red_extended"}


def _mapping(change):
    mapping = copy.deepcopy(load_mapping())
    change(mapping)
    return mapping


def _criterion(mapping, criterion_id):
    rule = mapping["rules"][criterion_id.split(".")[0]]
    return next(c for c in rule["criteria"] if c["id"] == criterion_id)


BROKEN = {
    "unknown card": (lambda m: _criterion(m, "O01.area")["claims"].append("XYZ-1"), "규칙 O01의 출처에 없습니다"),
    "card outside the rule": (lambda m: _criterion(m, "O01.area")["claims"].append("W3C-1"), "규칙 O01의 출처에 없습니다"),
    "interpretation card mapped": (lambda m: _criterion(m, "O07.cpd")["reference"].append("F05-1"),
                                   "규칙 O07의 출처에 없습니다"),
    "undecided provenance": (lambda m: _criterion(m, "O01.area")["parameters"].update(flash_area_min="검토 필요"),
                             "세 분류 중 하나가 아닙니다"),
    "unknown op": (lambda m: m["parameters"]["flash_area_min"].update(op="=>"), "ops에 없습니다"),
    "engine field not mapped": (lambda m: m["parameters"].pop("pattern_fft_energy_ratio_min"),
                                "PSEConfig 필드 pattern_fft_energy_ratio_min"),
    "typo key": (lambda m: _criterion(m, "O03.area").update(review_claims=["ITU-7"]), "알 수 없는 항목 review_claims"),
    "parameter missing in an engine that checks the type": (
        lambda m: _criterion(m, "O07.area")["parameters"].update(dynamic_pattern_area_min="lumi_design"),
        "lumi-1.0이 '정적 공간 패턴'를 검사하는데 dynamic_pattern_area_min이 없습니다"),
    "unlinked but linked": (lambda m: m["rules"]["O07"].setdefault("unlinked", {}).update({"ITU-4": "x"}),
                            "ITU-4가 unlinked인데 기준이나 규칙에 연결돼 있습니다"),
    "rule reference outside the rule": (lambda m: m["rules"]["O07"]["reference"].update({"JOR-1": "x"}),
                                        "reference의 JOR-1가 규칙 출처에 없습니다"),
    "rule reference and criterion": (lambda m: m["rules"]["O07"]["reference"].update({"ITU-4": "x"}),
                                     "ITU-4가 규칙 reference와 기준에 함께 있습니다"),
    "rule reference without reason": (lambda m: m["rules"]["O03"]["reference"].update({"FLA-2": ""}),
                                      "reference의 FLA-2에 이유가 없습니다"),
    "added source already listed": (lambda m: m["rules"]["O03"]["added_sources"].update({"ITU-7": "x"}),
                                    "added_sources의 ITU-7는 이미 규칙 출처에 있습니다"),
    "added source never used": (lambda m: m["rules"]["O05"].update(added_sources={"JOR-3": "x"}),
                                "added_sources의 JOR-3를 어느 기준·규칙에도 잇지 않았습니다"),
    "added source removed": (lambda m: m["rules"]["O03"].pop("added_sources"), "JOR-1가 규칙 O03의 출처에 없습니다"),
    # K-4 보완: 규칙마다 사용자에게 보이는 쉬운 말 설명이 있어야 하고, 내부 변수·연산 기호·규칙 ID를 쓰지 않는다.
    "plain summary missing": (lambda m: m["rules"]["O02"].pop("summary"), "규칙 O02: summary(쉬운 말 설명)가 없습니다"),
    "internal name in summary": (lambda m: m["rules"]["O02"].update(summary="I_LF ∩ I_ST의 프레임별 AND"),
                                 "규칙 O02: summary에 내부 이름이 있습니다"),
    "rule id in caveat": (lambda m: m["rules"]["O05"].update(caveat="O01 프레임을 뺀다"),
                          "규칙 O05: caveat에 내부 이름이 있습니다(O01)"),
}


@pytest.mark.parametrize("case", BROKEN)
def test_inconsistent_sources_stop_the_build(case):
    change, message = BROKEN[case]
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=_mapping(change))
    assert any(message in problem for problem in info.value.problems), info.value.problems


def _engine_copy(tmp_path, edit):
    folder = tmp_path / "vdcoreps"
    shutil.copytree(PROJECT_ROOT / "core/engine/runner/lumi11/vdcoreps", folder,
                    ignore=shutil.ignore_patterns("__pycache__"))
    config = folder / "config.py"
    config.write_text(edit(config.read_text(encoding="utf-8")), encoding="utf-8")
    mapping = copy.deepcopy(load_mapping())
    mapping["engines"]["lumi-1.1"]["config"] = str(config)  # 절대 경로는 저장소 경로를 대신한다
    return mapping


def test_type_list_follows_the_engine_labels(tmp_path):
    # 유형이 빠진 엔진 버전: 그 유형의 규칙을 검사하는 엔진이 없으면 멈춘다(목록을 코드에 두지 않는다).
    mapping = _engine_copy(tmp_path, lambda text: text.replace('LABEL_DYNAMIC_PATTERN: str = "동적 공간 패턴"\n', ""))
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=mapping)
    assert any("O08" in p and "검사하는 엔진이 없습니다" in p for p in info.value.problems), info.value.problems


def test_new_engine_label_needs_a_hazard_node(tmp_path):
    mapping = _engine_copy(tmp_path, lambda text: text.replace(
        'LABEL_SAFE: str = "안전"', 'LABEL_NEW_KIND: str = "새 유형"\nLABEL_SAFE: str = "안전"'))
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=mapping)
    assert any("'새 유형' 유형이" in p for p in info.value.problems), info.value.problems


def test_hazard_type_missing_from_knowledge_stops_the_build():
    sources = load_sources()
    sources["knowledge"]["nodes"] = [n for n in sources["knowledge"]["nodes"] if n.get("name") != "동적 공간 패턴"]
    sources["knowledge"]["edges"] = [e for e in sources["knowledge"]["edges"]
                                     if "dynamic_spatial_pattern" not in e["source"]]
    with pytest.raises(KGBuildError) as info:
        build_snapshot(sources=sources)
    assert any("'동적 공간 패턴' 유형이" in p for p in info.value.problems)
