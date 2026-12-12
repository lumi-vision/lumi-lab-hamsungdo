"""백로그 18(2026-12-10): 유형별 위험 이유 구조와 "왜 위험해?" 답변.

- 그래프: (:HazardType)-[:HAS_RISK_REASON {order}]->(:RiskReason)-[:SUPPORTED_BY {role}]->(:Claim).
  knowledge/sources/kg_mapping.yaml의 risk_reasons에 사용자가 PDF 원문으로 확인한 이유만 넣는다(초안은 docs/risk_reason_drafts.md).
  역할은 근거(support)·참고(reference)·대조(contrast)·해석 주의(caveat)이고, 근거 카드가 하나 이상 있어야 한다.
- 챗봇은 유형이 왜 위험한지 물으면 이 노드로만 답한다. 이유가 없으면 "아직 등록된 근거가 없어요"라고 답하고,
  생성 모델·PDF 검색을 부르지 않는다(지어내지 않는다).
- 장면·구간을 고른 질문과 "왜 위험으로 검출됐나요"처럼 검출 이유를 묻는 질문은 지금처럼 기준·측정값으로 답한다.
- 2026-12-11: 사용자가 정적 공간 패턴(W79·F25 일부)을 원문으로 검증해 RR-O07-1~6을 확정했다(아래 CONFIRMED).
  모든 유형에 공통인 이유는 노드 하나(RR-COMMON-번호)를 모든 유형에 잇는다. 공통 카드는 검증 전이라 구조만 있다.
FIRST·SECOND·COMMON 문장은 구조를 확인하는 테스트용이다(검증된 위험 이유가 아니다). 실제 OpenAI·앱은 쓰지 않는다.
"""

import copy
import json
from types import SimpleNamespace

import pytest

from core.explanation.hazard_subtitles import chat as chat_module
from core.explanation.hazard_subtitles.chat import (
    NO_RISK_REASON, RISK_REASON_NOTE, answer_question, answer_scene_question, risk_reason_question,
)
from knowledge.graph.build import KGBuildError, build_snapshot, load_mapping
from knowledge.graph.graph import JsonKnowledgeGraph, KGBackendError, KGQueryError
from shared.config import PROJECT_ROOT

FIRST = "테스트용 이유 문장(검증된 위험 이유가 아님)"
SECOND = "두 번째 테스트 문장"
REASONS = {"O07": [
    {"id": "RR-O07-1", "text": FIRST, "support": ["W79-1"], "reference": ["W79-2"], "caveat": ["F05-1"]},
    {"id": "RR-O07-2", "text": SECOND, "support": ["W79-2"]},
]}
COMMON = "공통 테스트 문장(검증된 위험 이유가 아님)"

# 사용자가 확정한 정적 공간 패턴 위험 이유(2026-12-11): 문장과 역할별 카드(적은 순서 그대로)
CONFIRMED = [
    ("RR-O07-1", "줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 "
                 "일어날 확률이 커진다는 연구 가설이 있어요.",
     {"support": ["W79-3", "W79-10"], "caveat": ["F05-1", "F25-4"]}),
    ("RR-O07-2", "사람 눈이 가장 예민하게 보는 줄 간격의 줄무늬가 발작성 뇌파 반응을 가장 잘 일으켰어요.",
     {"support": ["W79-4"], "reference": ["HAR-2"], "caveat": ["F05-1"]}),
    ("RR-O07-3", "밝고 어두운 줄의 대비가 클수록 반응이 늘었어요. 이 연구에서 밝기를 맞춘 빨강·초록 줄무늬는 반응을 "
                 "일으키지 않았어요.",
     {"support": ["W79-9", "W79-5"], "reference": ["W79-2"], "caveat": ["W79-6", "F05-1"]}),
    ("RR-O07-4", "한 방향 줄무늬가 체크무늬나 겹친 줄무늬보다 반응을 더 잘 일으켰어요. 저자들은 여러 방향을 함께 "
                 "자극하는 무늬가 덜 유발한다고 정리했어요.",
     {"support": ["W79-7", "W79-8", "W79-11"]}),
    ("RR-O07-5", "무늬가 시야에서 차지하는 면적이 클수록 반응 확률이 가파르게 커졌어요.",
     {"support": ["W79-10"], "reference": ["W79-2", "F25-5"]}),
    ("RR-O07-6", "무늬 반응은 확률적이라 오래 보일수록 위험이 커진다고 봐요. 2005년 지침 검토 당시에는 이를 직접 다룬 "
                 "정식 연구가 없었어요.",
     {"support": ["W05-1"]}),
]
WORDS = {"support": "근거", "reference": "참고", "contrast": "대조", "caveat": "해석 주의"}


@pytest.fixture(scope="module")
def mapping():
    return load_mapping()


def edited_snapshot(mapping, reasons, common=()):
    edited = copy.deepcopy(mapping)
    edited["risk_reasons"], edited["common_risk_reasons"] = copy.deepcopy(reasons), copy.deepcopy(list(common))
    return build_snapshot(mapping=edited)


@pytest.fixture(scope="module")
def confirmed(mapping):
    return build_snapshot(mapping=mapping)


@pytest.fixture(scope="module")
def plain(mapping):
    return edited_snapshot(mapping, {})


@pytest.fixture(scope="module")
def reasoned(mapping):
    return edited_snapshot(mapping, REASONS)


@pytest.fixture(scope="module")
def with_common(mapping):
    return edited_snapshot(mapping, REASONS, [{"id": "RR-COMMON-1", "text": COMMON, "support": ["F05-1"]}])


class NoModel:
    """생성 모델을 부르면 실패하는 가짜 생성기: 위험 이유 답에는 모델이 끼지 않는다."""

    async def generate_chat(self, context):
        raise AssertionError("위험 이유 질문에서 생성 모델을 불렀습니다")

    async def choose_video_action(self, *args, **kwargs):
        raise AssertionError("위험 이유 질문에서 영상 에이전트를 불렀습니다")


def no_request():
    raise AssertionError("위험 이유 질문에서 생성 한도를 썼습니다")


def service():
    return SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=NoModel()), configuration_message=None,
                           _consume_request=no_request)


@pytest.fixture
def graph(monkeypatch, reasoned):
    """챗봇이 위험 이유가 든 그래프를 읽게 한다. PDF 검색을 부르면 실패한다."""
    kg = JsonKnowledgeGraph(reasoned)
    monkeypatch.setattr(chat_module, "load_knowledge_graph", lambda: kg)

    def no_retrieve(*args, **kwargs):
        raise AssertionError("위험 이유 질문에서 PDF 검색을 불렀습니다")

    monkeypatch.setattr(chat_module, "retrieve", no_retrieve)
    return kg


def tags(answer):
    return {source["title"].split(" · ", 1)[0]: source["title"].rsplit(" [", 1)[1].rstrip("]")
            for source in answer["sources"]}


# --- 1. 그래프 구조 ------------------------------------------------------------------------------------------------

def test_risk_reasons_become_nodes_under_the_hazard_type(reasoned):
    nodes = {n["id"]: n for n in reasoned["nodes"]}
    hazard = next(n["id"] for n in reasoned["nodes"]
                  if n["label"] == "HazardType" and n["props"]["label"] == "정적 공간 패턴")
    assert nodes["risk_reason:RR-O07-1"] == {"id": "risk_reason:RR-O07-1", "label": "RiskReason",
                                             "props": {"code": "RR-O07-1", "hazard": "정적 공간 패턴", "text": FIRST}}
    has = sorted((e["target"], e["props"]["order"]) for e in reasoned["edges"]
                 if e["type"] == "HAS_RISK_REASON" and e["source"] == hazard)
    assert has == [("risk_reason:RR-O07-1", 1), ("risk_reason:RR-O07-2", 2)]
    roles = sorted((e["source"], e["target"], e["props"]["role"]) for e in reasoned["edges"]
                   if e["type"] == "SUPPORTED_BY" and e["source"].startswith("risk_reason:"))
    assert roles == [("risk_reason:RR-O07-1", "claim:F05-1", "caveat"),
                     ("risk_reason:RR-O07-1", "claim:W79-1", "support"),
                     ("risk_reason:RR-O07-1", "claim:W79-2", "reference"),
                     ("risk_reason:RR-O07-2", "claim:W79-2", "support")]


def test_risk_reasons_add_only_their_own_nodes_and_edges(reasoned, plain):
    added_nodes = {n["id"] for n in reasoned["nodes"]} - {n["id"] for n in plain["nodes"]}
    assert added_nodes == {"risk_reason:RR-O07-1", "risk_reason:RR-O07-2"}
    assert [n for n in reasoned["nodes"] if n["id"] not in added_nodes] == plain["nodes"]
    added_edges = [e for e in reasoned["edges"] if e not in plain["edges"]]
    assert len(added_edges) == 2 + 4 and len(reasoned["edges"]) == len(plain["edges"]) + 6


def roles(reason):
    grouped = {}
    for claim in reason["claims"]:
        grouped.setdefault(claim["role"], []).append(claim["id"])
    return grouped


def test_the_confirmed_static_pattern_reasons_are_registered_as_decided(mapping, confirmed):
    # 초안은 문서에만 있고, 매핑에는 사용자가 원문으로 확인한 이유만 들어간다(12-11: 정적 공간 패턴만).
    assert list(mapping["risk_reasons"]) == ["O07"] and mapping["common_risk_reasons"] == []
    kg = JsonKnowledgeGraph(confirmed)
    reasons = kg.kg_risk_reasons("정적 공간 패턴")
    assert [(r["id"], r["text"], roles(r)) for r in reasons] == CONFIRMED
    assert not any(r["common"] for r in reasons)
    others = sorted(n["props"]["label"] for n in confirmed["nodes"]
                    if n["label"] == "HazardType" and n["props"]["label"] != "정적 공간 패턴")
    assert len(others) >= 6 and all(kg.kg_risk_reasons(label) == [] for label in others)


def test_f25_10_is_a_static_pattern_reference_and_not_a_reason(confirmed):
    # F25-10은 정적 공간 패턴 규칙의 참고 카드로만 잇는다(어느 위험 이유의 근거로도 쓰지 않는다).
    links = [(e["source"], e["props"].get("role")) for e in confirmed["edges"]
             if e["type"] == "SUPPORTED_BY" and e["target"] == "claim:F25-10"]
    assert links == [("rule:O07", "reference")]


def test_confirmed_cards_keep_the_users_corrections():
    research = json.loads((PROJECT_ROOT / "knowledge/sources/hazard_research.json").read_text(encoding="utf8"))
    evidence = json.loads((PROJECT_ROOT / "knowledge/sources/pdf_evidence.json").read_text(encoding="utf8"))
    cards = {c["id"]: c for c in research["sources"]}
    docs = {d["id"]: d for d in evidence["documents"]}
    used = {card for _, _, by_role in CONFIRMED for ids in by_role.values() for card in ids} | {"F25-10"}
    assert used <= cards.keys()
    # W79-7: 선행연구 요약 구절 + 같은 쪽의 환자 M.T. 재검사 구절(PDF 8쪽 끝까지, 끝 문구 없음)
    # 12-11 사용자 재확인: 맞음, 단 M.T. 문단은 방향을 직접 말하지 않는 재현 결과로 한정한다.
    assert cards["W79-7"]["kind"] == "선행연구 결과 + 환자 1명 재검사(재현)"
    assert cards["W79-7"]["claim"].endswith("같은 환자 1명을 1년 뒤 다시 검사했을 때 같은 모양이 재현됐다.")
    assert "시행 수가 적어 변동이 더 크다(원문 명시)" in cards["W79-7"]["limit"]
    w79_7 = [docs["W79"]["passages"][i - 1] for i in cards["W79-7"]["evidence"]["passage_index"]]
    assert [(p[0], p[4], p[5]) for p in w79_7] == [
        (8, "They found that the probability of the", "In the course of an investigation"),
        (8, "Patient M.T., who was also the subject", "")]
    assert "환자 2명(실험마다 1명)" in cards["W79-8"]["limit"]
    # W79-10: 한계의 "예비 결과"는 같은 쪽 둘째 구절에 근거한다(12-11 사용자 결정으로 카드 구절에 더함).
    w79_10 = [docs["W79"]["passages"][i - 1] for i in cards["W79-10"]["evidence"]["passage_index"]]
    assert [(p[0], p[4], p[5]) for p in w79_10] == [
        (21, "This being the case, the simplest", "If the probability of paroxysmal"),
        (21, "The results of Study 9 are preliminary", "(2) Patients have very different")]
    assert "예비 결과" in cards["W79-10"]["limit"]
    assert "원문이 다루지 않는다" in cards["W79-4"]["limit"]          # 공간 주파수 양쪽 끝 감소의 기전(기전 생략 표시)
    # F25: 전문가 합의 문서의 설명·권고(새 실험 결과처럼 쓰지 않는다)
    assert all(cards[c]["kind"] == "전문가 합의(설명·권고)" for c in ("F25-4", "F25-5", "F25-10"))
    assert "충분히 검사하면 약 90%" in cards["F25-4"]["claim"]
    assert "EEG 검사를 의뢰받은 PPR 양성자 중 VPS가 있던 사람은 약 3분의 2" in cards["F25-4"]["claim"]
    assert "약 25% 초과, 약 0.5초 초과" in cards["F25-5"]["title"]
    assert cards["F25-5"]["location"].endswith("Table 4 내부 마지막 설명")
    assert "시각 유발 발작(VPS)의 특수한 하위 유형" in cards["F25-10"]["claim"]
    # 위험 이유·참고로만 쓰는 새 카드의 구절은 규칙 근거 검색에 쓰지 않는다(rules: []).
    new = [f"W79-{n}" for n in range(3, 12)] + ["F25-4", "F25-5", "F25-10"]
    for cid in new:
        evidence_of = cards[cid]["evidence"]
        for i in evidence_of["passage_index"]:
            assert evidence["passage_metadata"][f"PDF-{evidence_of['document_id']}-{i}"] == {"rules": []}, cid


def test_a_common_reason_is_one_node_linked_from_every_hazard_type(with_common):
    nodes = {n["id"]: n for n in with_common["nodes"]}
    assert nodes["risk_reason:RR-COMMON-1"]["props"] == {"code": "RR-COMMON-1", "scope": "common", "text": COMMON}
    hazards = {n["id"]: n["props"]["label"] for n in with_common["nodes"] if n["label"] == "HazardType"}
    linked = {e["source"]: e["props"]["order"] for e in with_common["edges"]
              if e["type"] == "HAS_RISK_REASON" and e["target"] == "risk_reason:RR-COMMON-1"}
    assert linked == dict.fromkeys(hazards, 1)
    kg = JsonKnowledgeGraph(with_common)
    for label in hazards.values():
        assert [(r["id"], r["common"]) for r in kg.kg_risk_reasons(label)][0] == ("RR-COMMON-1", True)
    assert [(r["id"], r["common"]) for r in kg.kg_risk_reasons("정적 공간 패턴")] == [
        ("RR-COMMON-1", True), ("RR-O07-1", False), ("RR-O07-2", False)]


@pytest.mark.parametrize("common, message", [
    ([{"id": "RR-O07-9", "text": "x", "support": ["F05-1"]}], "'RR-COMMON-'로 시작하고 겹치지 않아야"),
    ([{"id": "RR-COMMON-1", "text": "x", "caveat": ["F05-1"]}], "근거(support) 카드가 없습니다"),
    ({"RR-COMMON-1": "x"}, "common_risk_reasons는 목록이어야 합니다"),
])
def test_broken_common_reasons_stop_the_build(mapping, common, message):
    edited = copy.deepcopy(mapping)
    edited["common_risk_reasons"] = common
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=edited)
    assert any(message in problem for problem in info.value.problems), info.value.problems


@pytest.mark.parametrize("reasons, message", [
    ({"O07": [{"id": "RR-O07-1", "text": "x", "support": ["NOPE-1"]}]}, "근거 카드 NOPE-1가 없습니다"),
    ({"O07": [{"id": "RR-O07-1", "text": "x", "reference": ["W79-1"]}]}, "근거(support) 카드가 없습니다"),
    ({"O07": [{"id": "RR-O01-1", "text": "x", "support": ["W79-1"]}]}, "'RR-O07-'로 시작하고 겹치지 않아야"),
    ({"O07": [{"id": "RR-O07-1", "text": "x", "support": ["W79-1"]},
              {"id": "RR-O07-1", "text": "y", "support": ["W79-2"]}]}, "'RR-O07-'로 시작하고 겹치지 않아야"),
    ({"O07": [{"id": "RR-O07-1", "text": "x", "support": ["W79-1"], "note": "?"}]}, "알 수 없는 항목 note"),
    ({"O07": [{"id": "RR-O07-1", "text": " ", "support": ["W79-1"]}]}, "답에 보일 문장(text)이 없습니다"),
    ({"O07": [{"id": "RR-O07-1", "text": "O07 규칙 때문", "support": ["W79-1"]}]}, "text에 내부 이름이 있습니다"),
    ({"O07": [{"id": "RR-O07-1", "text": "x", "support": ["W79-1"], "caveat": ["W79-1"]}]}, "두 역할에 함께"),
    ({"O99": [{"id": "RR-O99-1", "text": "x", "support": ["W79-1"]}]}, "없는 규칙입니다"),
])
def test_broken_risk_reasons_stop_the_build(mapping, reasons, message):
    edited = copy.deepcopy(mapping)
    edited["risk_reasons"] = reasons
    with pytest.raises(KGBuildError) as info:
        build_snapshot(mapping=edited)
    assert any(message in problem for problem in info.value.problems), info.value.problems


def test_risk_reason_query_gives_reasons_in_order_with_roles(reasoned):
    kg = JsonKnowledgeGraph(reasoned)
    reasons = kg.kg_risk_reasons("정적 공간 패턴")
    assert [(r["id"], r["text"]) for r in reasons] == [("RR-O07-1", FIRST), ("RR-O07-2", SECOND)]
    first = reasons[0]["claims"]
    assert [(c["id"], c["role"]) for c in first] == [("W79-1", "support"), ("W79-2", "reference"),
                                                     ("F05-1", "caveat")]
    assert [(p["document"], p["pdf_page"], p["printed_page"]) for p in first[0]["passages"]] == [("W79", 4, "4")]
    assert kg.kg_risk_reasons("적색 플래시") == []
    with pytest.raises(KGQueryError):
        kg.kg_risk_reasons("없는 유형")


# --- 2. 질문 구분 --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", [
    "공간 패턴은 왜 위험해?", "적색 플래시가 위험한 이유가 뭐야?", "왜 위험한 거야", "어째서 위험해?",
    "이 장면은 왜 위험해?", "휘도 플래시는 왜 발작을 일으켜?", "무늬가 뭐 때문에 위험해?",
])
def test_questions_about_why_a_type_is_dangerous(question):
    assert risk_reason_question(question)


@pytest.mark.parametrize("question", [
    "이 장면은 왜 위험으로 검출됐나요?", "왜 이 구간이 위험으로 표시됐어?", "왜 위험으로 판정했어?",
    "휘도 플래시 기준이 뭐야?", "위험 구간 몇 개야?", "정적 공간 패턴 기준 출처가 뭐야?",
])
def test_detection_and_other_questions_are_not_risk_reason_questions(question):
    assert not risk_reason_question(question)


# --- 3. 챗봇 답 ----------------------------------------------------------------------------------------------------

async def test_why_dangerous_answers_only_from_the_registered_reasons(graph):
    answer = await answer_scene_question(service(), "정적 공간 패턴은 왜 위험해?")
    assert answer["text"].split("\n") == [
        "[정적 공간 패턴 · 왜 위험한가요]",
        f"- {FIRST} (근거 W79-1 · 참고 W79-2 · 해석 주의 F05-1)",
        f"- {SECOND} (근거 W79-2)",
        RISK_REASON_NOTE,
    ]
    assert (answer["mode"], answer["topic"], answer["generation_error"]) == ("retrieved", "정적 공간 패턴", None)
    assert tags(answer) == {"W79-1": "근거", "W79-2": "근거·참고", "F05-1": "해석 주의"}
    assert all("PDF" in source["title"] for source in answer["sources"])
    assert answer["unavailable"] == [] and answer["agent_steps"] == [] and answer["evidence_paths"] == []


async def test_the_confirmed_graph_answers_why_static_patterns_are_dangerous(monkeypatch, confirmed):
    monkeypatch.setattr(chat_module, "load_knowledge_graph", lambda: JsonKnowledgeGraph(confirmed))
    monkeypatch.setattr(chat_module, "retrieve", lambda *a, **k: pytest.fail("PDF 검색을 불렀습니다"))
    answer = await answer_scene_question(service(), "정적 공간 패턴은 왜 위험해?")
    cited = [" · ".join(f"{WORDS[role]} {'·'.join(ids)}" for role, ids in by_role.items())
             for _, _, by_role in CONFIRMED]
    assert answer["text"].split("\n") == [
        "[정적 공간 패턴 · 왜 위험한가요]",
        *(f"- {text} ({c})" for (_, text, _), c in zip(CONFIRMED, cited, strict=True)),
        RISK_REASON_NOTE,
    ]
    assert tags(answer) == {
        "W79-3": "근거", "W79-10": "근거", "F05-1": "해석 주의", "F25-4": "해석 주의", "W79-4": "근거",
        "HAR-2": "참고", "W79-9": "근거", "W79-5": "근거", "W79-2": "참고", "W79-6": "해석 주의",
        "W79-7": "근거", "W79-8": "근거", "W79-11": "근거", "F25-5": "참고", "W05-1": "근거"}
    assert answer["unavailable"] == [] and answer["generation_error"] is None


async def test_a_common_reason_is_marked_and_comes_first(monkeypatch, with_common):
    monkeypatch.setattr(chat_module, "load_knowledge_graph", lambda: JsonKnowledgeGraph(with_common))
    answer = await answer_scene_question(service(), "적색 플래시가 왜 위험한가요?")
    assert answer["text"].split("\n") == [
        "[적색 플래시 · 왜 위험한가요]", f"- (모든 유형 공통) {COMMON} (근거 F05-1)", RISK_REASON_NOTE]
    assert answer["unavailable"] == []


def without_cards(snapshot, reason_id):
    """이유 노드는 있지만 확정 카드(SUPPORTED_BY)가 0장인 그래프."""
    edited = copy.deepcopy(snapshot)
    edited["edges"] = [e for e in edited["edges"]
                       if not (e["type"] == "SUPPORTED_BY" and e["source"] == f"risk_reason:{reason_id}")]
    return edited


async def test_a_common_reason_without_confirmed_cards_is_not_shown(monkeypatch, with_common, confirmed):
    # 지금 매핑에는 공통 이유가 없다: 어느 유형의 답에도 "(모든 유형 공통)" 줄이 없다.
    monkeypatch.setattr(chat_module, "load_knowledge_graph", lambda: JsonKnowledgeGraph(confirmed))
    for question in ("정적 공간 패턴은 왜 위험해?", "적색 플래시가 왜 위험한가요?"):
        answer = await answer_scene_question(service(), question)
        assert "모든 유형 공통" not in answer["text"]
    # 공통 이유 노드가 있어도 확정 카드가 0장이면 답에 내지 않는다.
    monkeypatch.setattr(chat_module, "load_knowledge_graph",
                        lambda: JsonKnowledgeGraph(without_cards(with_common, "RR-COMMON-1")))
    answer = await answer_scene_question(service(), "적색 플래시가 왜 위험한가요?")
    assert answer["text"] == f"[적색 플래시 · 왜 위험한가요]\n- {NO_RISK_REASON}\n{RISK_REASON_NOTE}"
    answer = await answer_scene_question(service(), "정적 공간 패턴은 왜 위험해?")
    assert "모든 유형 공통" not in answer["text"] and f"- {FIRST} (" in answer["text"]


async def test_a_type_without_reasons_says_there_is_no_registered_basis(graph):
    answer = await answer_scene_question(service(), "적색 플래시가 왜 위험한가요?")
    assert answer["text"] == f"[적색 플래시 · 왜 위험한가요]\n- {NO_RISK_REASON}\n{RISK_REASON_NOTE}"
    assert NO_RISK_REASON == "아직 등록된 근거가 없어요."
    assert answer["sources"] == [] and answer["mode"] == "retrieved"
    assert answer["unavailable"] == [{"item": "적색 플래시 위험 이유",
                                      "reason": "원문을 확인해 등록한 위험 이유 카드가 아직 없어요."}]


async def test_the_web_type_scope_uses_the_types_at_the_playback_position(graph):
    # 웹은 구간 기록이 없는 위치의 유형을 hazard_types로 넘긴다(장면을 고르지 않은 유형 설명).
    answer = await answer_question(service(), "이 장면은 왜 위험해?", hazard_types=["적색 플래시", "정적 공간 패턴"])
    lines = answer["text"].split("\n")
    assert lines[:2] == ["[적색 플래시 · 왜 위험한가요]", f"- {NO_RISK_REASON}"]
    assert lines[2] == "[정적 공간 패턴 · 왜 위험한가요]" and lines[-1] == RISK_REASON_NOTE
    assert [u["item"] for u in answer["unavailable"]] == ["적색 플래시 위험 이유"]


async def test_follow_up_uses_the_previous_topic_and_asks_when_there_is_none(graph):
    answer = await answer_scene_question(service(), "그럼 그건 왜 위험해?", previous_topic="정적 공간 패턴")
    assert answer["text"].startswith("[정적 공간 패턴 · 왜 위험한가요]\n")
    asked = await answer_scene_question(service(), "왜 위험해?")
    assert asked["mode"] == "clarify" and "어떤 위험 유형이 왜 위험한지" in asked["text"]


async def test_safety_question_keeps_the_safety_note(graph):
    answer = await answer_scene_question(service(), "정적 공간 패턴은 왜 위험해? 봐도 돼?")
    assert answer["text"].startswith(chat_module.SAFETY_NOTE + "\n\n[정적 공간 패턴 · 왜 위험한가요]")


async def test_a_named_type_with_a_loaded_video_still_uses_the_reasons(graph):
    # 장면을 고르지 않고 유형 이름으로 물으면 영상 에이전트·영상 기록이 아니라 위험 이유로 답한다.
    answer = await answer_question(service(), "정적 공간 패턴은 왜 위험해?", job_id="job-1")
    assert answer["text"].startswith("[정적 공간 패턴 · 왜 위험한가요]\n")


async def test_unreadable_graph_is_reported_without_a_reason(monkeypatch):
    def broken():
        raise KGBackendError("테스트: 연결 안 됨")

    monkeypatch.setattr(chat_module, "load_knowledge_graph", broken)
    answer = await answer_scene_question(service(), "정적 공간 패턴은 왜 위험해?")
    assert answer["text"].split("\n")[:2] == ["[정적 공간 패턴 · 왜 위험한가요]", "- 지식그래프를 읽지 못해 확인하기 어려워요."]
    assert answer["sources"] == [] and "테스트: 연결 안 됨" in answer["unavailable"][0]["reason"]


async def test_a_selected_segment_still_explains_the_detection(graph):
    # 구간을 고른 질문은 위험 이유가 아니라 검출 기준·측정값으로 답한다(기존 경로).
    event = {"event_id": "seg-1", "start_ms": 1000, "end_ms": 2000, "risk_types": ["정적 공간 패턴"],
             "measurements": {}}
    plain = SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=SimpleNamespace()),
                            configuration_message=None, _consume_request=no_request)
    answer = await answer_scene_question(plain, "이 구간은 왜 위험해?", _event=event)
    assert "왜 위험한가요" not in answer["text"] and NO_RISK_REASON not in answer["text"]
    assert answer["text"].startswith("1–2초 · 정적 공간 패턴")
