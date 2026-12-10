"""백로그 18(2026-12-10): 유형별 위험 이유 구조와 "왜 위험해?" 답변.

- 그래프: (:HazardType)-[:HAS_RISK_REASON {order}]->(:RiskReason)-[:SUPPORTED_BY {role}]->(:Claim).
  config/kg_mapping.yaml의 risk_reasons에 사용자가 PDF 원문으로 확인한 이유만 넣는다(초안은 docs/risk_reason_drafts.md).
  역할은 근거(support)·참고(reference)·대조(contrast)·해석 주의(caveat)이고, 근거 카드가 하나 이상 있어야 한다.
- 챗봇은 유형이 왜 위험한지 물으면 이 노드로만 답한다. 이유가 없으면 "아직 등록된 근거가 없어요"라고 답하고,
  생성 모델·PDF 검색을 부르지 않는다(지어내지 않는다).
- 장면·구간을 고른 질문과 "왜 위험으로 검출됐나요"처럼 검출 이유를 묻는 질문은 지금처럼 기준·측정값으로 답한다.
아래 이유 문장은 구조를 확인하는 테스트용이다(검증된 위험 이유가 아니다). 실제 OpenAI·앱은 쓰지 않는다.
"""

import copy
from types import SimpleNamespace

import pytest

from server.hazard_subtitles import chat as chat_module
from server.hazard_subtitles.chat import (
    NO_RISK_REASON, RISK_REASON_NOTE, answer_question, answer_scene_question, risk_reason_question,
)
from server.knowledge_graph.build import KGBuildError, build_snapshot, load_mapping, load_snapshot
from server.knowledge_graph.graph import JsonKnowledgeGraph, KGBackendError, KGQueryError

FIRST = "테스트용 이유 문장(검증된 위험 이유가 아님)"
SECOND = "두 번째 테스트 문장"
REASONS = {"O07": [
    {"id": "RR-O07-1", "text": FIRST, "support": ["W79-1"], "reference": ["W79-2"], "caveat": ["F05-1"]},
    {"id": "RR-O07-2", "text": SECOND, "support": ["W79-2"]},
]}


@pytest.fixture(scope="module")
def mapping():
    return load_mapping()


@pytest.fixture(scope="module")
def reasoned(mapping):
    edited = copy.deepcopy(mapping)
    edited["risk_reasons"] = copy.deepcopy(REASONS)
    return build_snapshot(mapping=edited)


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


def test_risk_reasons_add_only_their_own_nodes_and_edges(reasoned):
    plain = load_snapshot()
    added_nodes = {n["id"] for n in reasoned["nodes"]} - {n["id"] for n in plain["nodes"]}
    assert added_nodes == {"risk_reason:RR-O07-1", "risk_reason:RR-O07-2"}
    assert [n for n in reasoned["nodes"] if n["id"] not in added_nodes] == plain["nodes"]
    added_edges = [e for e in reasoned["edges"] if e not in plain["edges"]]
    assert len(added_edges) == 2 + 4 and len(reasoned["edges"]) == len(plain["edges"]) + 6


def test_the_mapping_keeps_risk_reasons_as_a_section(mapping):
    # 초안은 문서에만 있고, 매핑에는 사용자가 확인한 이유만 들어간다(구역은 지금부터 있다).
    assert "risk_reasons" in mapping and isinstance(mapping["risk_reasons"], dict)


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
