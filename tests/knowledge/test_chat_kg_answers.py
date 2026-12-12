"""K-4 보완(2026-12-10): 앱 확인에서 나온 챗봇 답변 문제를 가짜 생성기·가짜 OpenAI 응답으로 확인한다.

- 버전 비교 질문은 지식그래프 비교(kg_compare_versions)의 확정 문장으로 먼저 답한다. 추가·변경·빠짐·공통을 모두 쓴다.
- 출처 질문은 그래프의 역할 문장(근거·참고·대조)을 그대로 붙이고, 참고 자료 목록에도 항목마다 역할을 붙인다.
- "이 기준"처럼 대상이 모호하면 어떤 유형인지 되묻는다.
- W79 카드는 12-10 제외 해제로 정적 공간 패턴 출처에 참고로 나온다. 규칙에 잇지 않은 해석 주의 카드(F05-1)는
  기준 근거 답변·참고 자료에 나오지 않는다.
- 답에는 내부 변수·연산 기호·규칙 ID가 나오지 않는다(규칙 ID는 참고 자료 목록에만).
- 조사는 앞말 받침에 맞춰 하나로 쓴다.
- OpenAI 응답이 출력 토큰 한도에 걸려 잘리면(HTTP 200, status incomplete) 그 이유를 오류와 서버 로그 한 줄로 남긴다.
실제 OpenAI·앱은 쓰지 않는다.
"""

import copy
import json
import logging
from types import SimpleNamespace

import httpx2 as httpx
from pathlib import Path

import pytest

from core.explanation.hazard_subtitles import chat as chat_module
from core.explanation.hazard_subtitles.chat import (
    DEICTIC, INTERNAL_REJECTED, ROLE_REJECTED, VERSION_REJECTED, VERSION_SOURCE, answer_scene_question, role_mixed,
    version_pair,
)
from core.explanation.hazard_subtitles.display import shown_answer
from core.explanation.hazard_subtitles.openai_client import (
    EMPTY_ERROR, FORMAT_ERROR, JSON_ERROR, REFUSAL_ERROR, OpenAIError, OpenAIResponses,
)
from core.explanation.hazard_subtitles.rag_generator import CHAT_MAX_OUTPUT_TOKENS, OpenAIChatGenerator, RagGenerationError
from knowledge.graph.research_graph import load_research_graph
from knowledge.graph import wording
from knowledge.graph.graph import (
    INTERNAL_TERMS, JsonKnowledgeGraph, KGBackendError, load_knowledge_graph, snapshot_path,
)
from shared.korean import josa

KEY = "sk-test-NOT-REAL-k4-review-0000"   # 가짜 키. 로그·오류 어디에도 찍히면 안 된다
VERSION_QUESTION = "루미 1.0이랑 1.1은 기준이 뭐가 달라?"
TWO_TYPE_QUESTION = "공간 패턴 기준이 뭐야?"   # 정적·동적 공간 패턴 두 유형의 기준 문장이 모두 붙는 질문
VERSION_LINES = [
    "[루미 1.0 → 루미 1.1 기준 비교 · 지식그래프]",
    "- 추가된 유형: 동적 공간 패턴 · 루미 1.1만 검사",
    "- 추가된 기준값 5개 · 루미 1.1의 동적 공간 패턴 기준: 움직이는 무늬 면적 25% 초과, 무늬 위상 이동 속도 0.5 Hz 이상, "
    "무늬 방향 회전 속도 15 °/s 이상, 무늬 안 휘도 차 중앙값 8 cd/m² 이상, 무늬 영역 겹침(IoU) 0.9 미만",
    "- 값이 바뀐 기준값: 없음",
    "- 빠진 유형·기준값: 없음",
    "- 두 버전 공통(기준값 같음): 휘도 플래시, 교집합, 빠른 장면 전환, 적색 플래시, 휘도 연장, 적색 연장, 정적 공간 패턴",
]


class Scripted:
    """가짜 답변 생성기: 정한 답을 돌려주고 받은 입력을 남긴다."""

    def __init__(self, reply):
        self.reply, self.contexts = reply, []

    async def generate_chat(self, context):
        self.contexts.append(context)
        return self.reply, [next(iter(context["sources"]))]


class Reviewing(Scripted):
    """근거 검색 선택지(review_chat)도 받는 가짜 생성기."""

    options = None

    async def review_chat(self, context, options):
        self.options = dict(options)
        return await self.generate_chat(context)


class Failing(Scripted):
    """답변 생성이 실패하는 가짜 생성기(근거 답변 경로를 본다)."""

    async def generate_chat(self, context):
        self.contexts.append(context)
        raise RagGenerationError("테스트: 생성 실패")


def backend(generator):
    return SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=generator), configuration_message=None,
                           _consume_request=lambda: None)


@pytest.fixture(scope="module")
def kg():
    return load_knowledge_graph()


def titles(answer):
    return [source["title"] for source in answer["sources"]]


def tagged(answer, card_id):
    """참고 자료 목록에서 그 카드 항목의 역할 표시([...])."""
    title = next(t for t in titles(answer) if t.startswith(f"{card_id} · "))
    return title.rsplit(" [", 1)[1].rstrip("]")


# --- 1. 버전 비교 ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question, pair", [
    (VERSION_QUESTION, ("lumi-1.0", "lumi-1.1")),
    ("1.1에서 뭐가 추가됐어?", ("lumi-1.0", "lumi-1.1")),      # 버전 하나면 바로 앞 버전과
    ("버전마다 기준 차이가 있어?", ("lumi-1.0", "lumi-1.1")),
    ("루미 1.1 기준이 뭐야?", None),                            # 비교하는 말이 없다
    ("0.5초 차이는 왜 생겨?", None),                            # 단위가 붙은 수는 버전이 아니다
    ("휘도 플래시 기준이 뭐가 달라?", None),
])
def test_version_questions_are_recognised_by_engine_versions(kg, question, pair):
    assert version_pair(kg, question) == pair


def test_version_comparison_states_added_changed_removed_and_common(kg):
    result = wording.version_lines(kg)
    assert result["lines"] == VERSION_LINES
    assert result["types"] == ["동적 공간 패턴"] and result["differs"]
    added = kg.kg_compare_versions("휘도 플래시", "lumi-1.0", "lumi-1.1")["engine_diff"]["pse_added"]
    assert len(added) == 5                                      # 엔진 config 차이와 개수가 같다


def test_version_comparison_shows_both_values_when_a_value_changes():
    data = json.loads(snapshot_path().read_text(encoding="utf-8"))
    edited = copy.deepcopy(data)
    next(n for n in edited["nodes"] if n["id"] == "parameter:lumi-1.1:pattern_area_min")["props"]["value"] = 0.3
    lines = wording.version_lines(JsonKnowledgeGraph(edited))["lines"]
    assert "- 값이 바뀐 기준값: 정적 공간 패턴 · 무늬 면적 40% → 30%" in lines
    assert "정적 공간 패턴" not in lines[-1]                      # 값이 바뀐 유형은 공통(같음)에 넣지 않는다


async def test_version_question_answers_with_the_comparison_first():
    generator = Scripted("루미 1.1에서는 움직이는 무늬를 따로 검사해요.")
    answer = await answer_scene_question(backend(generator), VERSION_QUESTION)
    assert answer["mode"] == "generated"
    assert answer["text"] == "\n".join(VERSION_LINES) + "\n\n루미 1.1에서는 움직이는 무늬를 따로 검사해요."
    context = generator.contexts[0]
    assert context["fixed_answer"] == VERSION_LINES and VERSION_SOURCE in context["sources"]
    assert "지식그래프 버전 비교 · 루미 1.0 → 루미 1.1 (엔진 기본 설정 차이) [버전 비교]" in titles(answer)
    shown = shown_answer(answer)                                 # 사용자에게는 표시 이름으로
    assert "- 추가된 유형: 공간 패턴(움직이는 무늬) · 루미 1.1만 검사" in shown["text"]


@pytest.mark.parametrize("reply", ["두 버전은 기준 차이가 없어요.", "루미 1.0과 1.1은 달라진 점이 하나도 없습니다."])
async def test_a_generated_answer_that_denies_the_difference_is_not_used(reply):
    answer = await answer_scene_question(backend(Scripted(reply)), VERSION_QUESTION)
    assert answer["mode"] == "fallback" and answer["generation_error"] == VERSION_REJECTED
    assert answer["text"].startswith("\n".join(VERSION_LINES)) and reply not in answer["text"]


# --- 2. 출처 역할 ------------------------------------------------------------------------------------------------

async def test_source_question_attaches_the_graph_role_sentences():
    answer = await answer_scene_question(backend(Scripted("장면 전환 기준은 문헌과 LUMI 설계를 함께 써요.")),
                                         "빠른 장면 전환 기준 출처가 뭐야?")
    assert answer["mode"] == "generated"
    lines = answer["text"].split("\n")
    assert lines[0] == "[빠른 장면 전환 기준의 출처 · 루미 1.0·1.1 공통]"
    support = next(line for line in lines if line.startswith("- 근거: "))
    contrast = next(line for line in lines if line.startswith("- 대조(표준과 다른 점): "))
    reference = next(line for line in lines if line.startswith("- 참고: "))
    assert "ITU-1 " in support and "JOR-4 " in support and "ITU-7" not in support
    assert "→ 1초 안의 장면 전환 교대 전이 수" in support         # JOR-4는 교대 횟수에서만 근거
    assert "ITU-7 " in contrast and "JOR-4 " in contrast and "→ 화면 대부분이 함께 바뀐 면적" in contrast
    assert "JOR-1 " in reference and "JOR-1" not in support
    assert wording.ROLE_NOTE in lines
    # 참고 자료 목록: 항목마다 역할
    assert tagged(answer, "ITU-1") == "근거"
    assert tagged(answer, "ITU-7") == "대조(표준과 다른 점)"
    assert tagged(answer, "JOR-4") == "근거·대조(표준과 다른 점)"
    assert tagged(answer, "JOR-1") == "참고"
    assert tagged(answer, "FLA-2") == "규칙 배경 참고(기준값의 근거 아님)"


async def test_source_roles_stay_in_the_fallback_answer():
    answer = await answer_scene_question(backend(Failing("x")), "빠른 장면 전환 기준 출처가 뭐야?")
    assert answer["mode"] == "fallback"
    assert answer["text"].startswith("[빠른 장면 전환 기준의 출처 · 루미 1.0·1.1 공통]\n- 근거: ")
    assert tagged(answer, "ITU-7") == "대조(표준과 다른 점)"


@pytest.mark.parametrize("reply, rejected", [
    ("이 기준의 근거는 ITU-7과 JOR-1입니다.", True),             # 대조·참고 카드를 근거라고 함
    ("ITU-7은 근거가 아니라 표준과 다른 점을 보여 주는 대조 자료예요.", False),
    ("근거 ITU-1, 대조 ITU-7로 나눠 봐야 해요.", False),
])
async def test_generated_answer_cannot_call_a_contrast_card_the_basis(reply, rejected):
    answer = await answer_scene_question(backend(Scripted(reply)), "빠른 장면 전환 기준이 어떻게 정해졌어?")
    assert (answer["generation_error"] == ROLE_REJECTED) is rejected
    assert answer["mode"] == ("fallback" if rejected else "generated")


def test_role_check_reads_whole_card_ids():
    tags = {"JOR-1": ["참고"], "JOR-4": ["근거", "대조(표준과 다른 점)"]}
    assert role_mixed("근거는 JOR-1이에요.", tags)
    assert not role_mixed("근거는 JOR-4예요.", tags)            # 근거 역할도 있는 카드
    assert not role_mixed("근거는 JOR-12예요.", tags)           # 다른 카드 ID의 일부가 아니다


# --- 2. 모호한 대상 ------------------------------------------------------------------------------------------------

async def test_ambiguous_this_criterion_asks_which_type():
    generator = Scripted("x")
    answer = await answer_scene_question(backend(generator), "이 기준 출처가 뭐야?", previous_topic="빠른 장면 전환")
    assert answer["mode"] == "clarify" and not generator.contexts and answer["sources"] == []
    assert answer["text"].startswith("어떤 위험 유형의 기준을 말하는지 알려 주세요.")
    assert "(예: '빠른 장면 전환 기준 출처가 뭐야?')" in answer["text"]
    two = {"event_id": "e", "start_ms": 0, "end_ms": 1000, "risk_types": ["적색 플래시", "정적 공간 패턴"]}
    answer = await answer_scene_question(backend(generator), "이 기준 출처가 뭐야?", _event=two)
    assert answer["mode"] == "clarify" and "적색 플래시, 공간 패턴 가운데" in answer["text"]


async def test_this_criterion_is_clear_for_a_segment_of_one_type():
    one = {"event_id": "e", "start_ms": 0, "end_ms": 1000, "risk_types": ["빠른 장면 전환"]}
    answer = await answer_scene_question(backend(Scripted("설명")), "이 기준 출처가 뭐야?", _event=one,
                                         _observations=["판정 · 루미 1.0"])
    assert answer["mode"] == "generated"
    assert "[빠른 장면 전환 기준의 출처 · 루미 1.0·1.1 공통]" in answer["text"]


@pytest.mark.parametrize("question, deictic", [("이 기준 출처가 뭐야?", True), ("그럼 그 조건은 누가 정했어?", True),
                                               ("면적 값이 기준보다 커?", False), ("기준이 뭐야?", False)])
def test_deictic_words_are_not_particles(question, deictic):
    assert bool(DEICTIC.search(question)) is deictic


# --- 4. W79 제외 해제(12-10)·해석 주의 카드 ------------------------------------------------------------------------

def test_w79_cards_are_answer_sources_but_the_interpretation_card_is_not():
    research = load_research_graph()
    assert {"W79-1", "W79-2"} <= set(research.answer_sources(research.rules["정적 공간 패턴"]))
    # 해석 주의 카드는 어느 규칙의 출처도 아니어서 기준 근거 답변과 근거 카드 선택지에 나오지 않는다.
    assert "F05-1" in research.cards and "F05-1" not in research.answer_cards
    link = research.source_link("W79-1")
    assert link["url"] == "https://doi.org/10.1093/brain/102.1.1" and link["title"].endswith("PDF 4쪽 (인쇄 4)")


async def test_w79_cards_reach_the_static_pattern_sources_as_references():
    answer = await answer_scene_question(backend(Scripted("정적 공간 패턴 기준은 표준 조항과 LUMI 설계를 함께 써요.")),
                                         "정적 공간 패턴 기준 출처가 뭐야?")
    lines = answer["text"].split("\n")
    support = next(line for line in lines if line.startswith("- 근거: "))
    reference = next(line for line in lines if line.startswith("- 참고: "))
    assert "W79-1 " in reference and "W79-2 " in reference and "W79" not in support
    assert tagged(answer, "W79-1") == tagged(answer, "W79-2") == "참고"
    assert "F05-1" not in " ".join([answer["text"], *titles(answer)])


# --- 6. 내부 이름 ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("hazard", ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장",
                                    "정적 공간 패턴", "동적 공간 패턴"])
async def test_answers_and_model_input_have_no_internal_names(hazard):
    generator = Scripted("설명")
    answer = await answer_scene_question(backend(generator), f"{hazard} 기준이 어떻게 돼?")
    assert not INTERNAL_TERMS.search(answer["text"])
    # 모델 입력 전체(키 포함)에 내부 이름이 없다. 규칙 근거의 키는 규칙 ID 대신 "유형 구현 기준"이다.
    assert not INTERNAL_TERMS.search(json.dumps(generator.contexts[0], ensure_ascii=False)), hazard
    rule_facts = {key: fact for key, fact in generator.contexts[0]["sources"].items() if key.endswith(" 구현 기준")}
    assert rule_facts and all(fact["구현"] and fact["한계"] for fact in rule_facts.values())
    fallback = await answer_scene_question(backend(Scripted("I_LF와 I_ST의 AND 연산이에요(출처: O02).")),
                                           f"{hazard} 기준이 어떻게 돼?")
    assert fallback["generation_error"] == INTERNAL_REJECTED and not INTERNAL_TERMS.search(fallback["text"])


async def test_intersection_is_explained_in_plain_words():
    generator = Scripted("설명")
    await answer_scene_question(backend(generator), "교집합은 뭐야?")
    fact = generator.contexts[0]["sources"]["교집합 구현 기준"]
    assert fact["구현"].startswith("밝기 깜박임(휘도 플래시)과 빠른 장면 전환이 같은 순간(같은 프레임)에 겹친 구간")


async def test_rule_ids_stay_in_the_reference_list_only():
    answer = await answer_scene_question(backend(Scripted("설명")), "정적 공간 패턴 기준이 뭐야?")
    assert "O07 · 정적 공간 패턴 구현 기준" in titles(answer)
    assert not INTERNAL_TERMS.search(answer["text"])


async def test_graph_failure_keeps_internal_symbols_out(monkeypatch):
    def broken(*args, **kwargs):
        raise KGBackendError("테스트: 지식그래프 없음")

    monkeypatch.setattr(chat_module, "load_knowledge_graph", broken)
    answer = await answer_scene_question(backend(Failing("x")), "교집합 기준이 뭐야?")
    assert answer["mode"] == "fallback" and not INTERNAL_TERMS.search(answer["text"])
    assert "별도 진폭·면적 수치 없음." in answer["text"]


# --- 5. 조사 -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("word, pair, expected", [
    ("루미 1.0", "은/는", "루미 1.0은"), ("루미 1.1", "은/는", "루미 1.1은"), ("루미 1.2", "은/는", "루미 1.2는"),
    ("공간 패턴(움직이는 무늬)", "을/를", "공간 패턴(움직이는 무늬)을"), ("휘도 플래시", "을/를", "휘도 플래시를"),
    ("휘도 플래시", "으로/로", "휘도 플래시로"), ("정적 공간 패턴", "으로/로", "정적 공간 패턴으로"),
    ("휘도 연장", "으로/로", "휘도 연장으로"), ("레일", "으로/로", "레일로"), ("8클래스 CNN", "이/가", "8클래스 CNN이"),
    ("루미 1.0 규칙 엔진(lumi-1.0@8f70d41)", "이/가", "루미 1.0 규칙 엔진(lumi-1.0@8f70d41)이"),
    ("장면 문장", "이/가", "장면 문장이"), ("자막 줄", "이/가", "자막 줄이"), ("설명", "과/와", "설명과"),
    ("자막", "과/와", "자막과"), ("코드", "과/와", "코드와"),
])
def test_particles_follow_the_final_sound(word, pair, expected):
    assert josa(word, pair) == expected


def test_web_player_uses_the_same_particle_file():
    """웹플레이어는 따로 설치되는 패키지라 같은 파일을 복사해 둔다. 두 파일이 글자까지 같아야 한다."""
    root = Path(__file__).resolve().parents[2]
    assert (root / "apps/web_player/backend/korean.py").read_bytes() == (root / "shared/korean.py").read_bytes()


# --- 3. OpenAI 응답이 잘림 → 원인·로그 ----------------------------------------------------------------------------

def openai_reply(text, *, status="completed", reason=None, usage=(5120, 812)):
    body = {"id": "resp_test", "object": "response", "status": status,
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1]},
            "output": [{"type": "message", "role": "assistant",
                        "content": [{"type": "output_text", "text": text, "annotations": []}]}]}
    if reason is not None:
        body["incomplete_details"] = {"reason": reason}
    return body


def chat_generator(handler):
    return OpenAIChatGenerator(OpenAIResponses(KEY, "gpt-4.1-mini", timeout=60, transport=httpx.MockTransport(handler)))


async def test_two_type_criteria_answer_cut_by_the_token_limit_is_explained_and_logged(caplog):
    """앱에서 본 실패의 재현: HTTP 200인데 출력 토큰 한도에 걸려 status incomplete(답 JSON이 중간에 잘림)."""
    requests = []
    cut = '{"answer": "공간 패턴 기준은 다음과 같습니다. 잘린답변본문'

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=openai_reply(cut, status="incomplete", reason="max_output_tokens",
                                                     usage=(5120, CHAT_MAX_OUTPUT_TOKENS)))

    with caplog.at_level(logging.WARNING):
        answer = await answer_scene_question(backend(chat_generator(handler)), TWO_TYPE_QUESTION)
    assert len(requests) == 1 and requests[0]["max_output_tokens"] == CHAT_MAX_OUTPUT_TOKENS > 800
    payload = json.loads(requests[0]["input"][0]["content"][0]["text"])
    assert "정적 공간 패턴 구현 기준 (혼합)" in payload["fixed_answer"]
    assert "동적 공간 패턴 구현 기준 (혼합)" in payload["fixed_answer"]
    assert answer["mode"] == "fallback"
    assert answer["generation_error"] == f"OpenAI 답변이 출력 토큰 한도({CHAT_MAX_OUTPUT_TOKENS}토큰)에 걸려 중간에 잘렸습니다."
    assert "무늬 면적 40% 초과" in answer["text"] and "무늬 위상 이동 속도 0.5 Hz 이상" in answer["text"]
    lines = [r.getMessage() for r in caplog.records if r.name == "lumi.openai"]
    assert lines == [f"OpenAI 응답을 쓰지 못함: 종류=incomplete 모델=gpt-4.1-mini 상태=incomplete 이유=max_output_tokens "
                     f"입력토큰=5120 출력토큰={CHAT_MAX_OUTPUT_TOKENS} 출력한도={CHAT_MAX_OUTPUT_TOKENS}"]
    assert any(r.name == "lumi.chat" and "근거로만 답함" in r.getMessage() for r in caplog.records)
    assert KEY not in caplog.text and "잘린답변본문" not in caplog.text


async def test_two_type_criteria_answer_now_fits_and_keeps_the_criteria_first():
    reply = "정지한 무늬와 움직이는 무늬는 면적 기준이 달라요. " * 30   # 약 900자 한국어 답
    seen = []

    def handler(request):
        payload = json.loads(json.loads(request.content)["input"][0]["content"][0]["text"])
        seen.append(payload)
        rule = next(key for key in payload["sources"] if key.endswith(" 구현 기준"))   # 규칙 ID 대신 유형 이름 키
        answer = {"answer": reply.strip(), "source_ids": [rule], "search_card_id": ""}
        return httpx.Response(200, json=openai_reply(json.dumps(answer, ensure_ascii=False)))

    answer = await answer_scene_question(backend(chat_generator(handler)), TWO_TYPE_QUESTION)
    assert answer["mode"] == "generated"
    fixed = "\n".join(seen[0]["fixed_answer"])
    assert answer["text"] == fixed + "\n\n" + reply.strip()
    assert fixed.startswith("정적 공간 패턴 구현 기준 (혼합)\n[루미 1.0·1.1 공통 값]")


@pytest.mark.parametrize("body, kind, message", [
    (openai_reply("x", status="incomplete", reason="content_filter"), "incomplete",
     "OpenAI 답변이 끝까지 만들어지지 않았습니다(이유: content_filter)."),
    ({"status": "completed", "usage": {"input_tokens": 9, "output_tokens": 3}, "output": [
        {"type": "message", "content": [{"type": "refusal", "refusal": "비밀거절문장"}]}]}, "refusal", REFUSAL_ERROR),
    ({"status": "completed", "output": []}, "empty", EMPTY_ERROR),
    ({"status": "failed", "output": []}, "shape", FORMAT_ERROR),
    (openai_reply("{비밀본문 JSON 아님"), "json", JSON_ERROR),
])
async def test_unusable_responses_say_why_and_log_one_line_without_the_body(caplog, body, kind, message):
    client = OpenAIResponses(KEY, "gpt-4.1-mini", timeout=60,
                             transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    with caplog.at_level(logging.WARNING), pytest.raises(OpenAIError) as caught:
        await client.complete_json("지시", {"q": 1}, schema={"type": "object"}, schema_name="t",
                                   max_output_tokens=50, temperature=0)
    assert str(caught.value) == message and caught.value.kind == kind
    lines = [r.getMessage() for r in caplog.records if r.name == "lumi.openai"]
    assert len(lines) == 1 and f"종류={kind} " in lines[0] and "출력한도=50" in lines[0]
    assert KEY not in caplog.text and "비밀" not in caplog.text


async def test_answer_check_failures_are_logged_with_the_reason_only(caplog):
    def handler(request):   # 형식은 맞지만 근거 ID가 비었다 → 우리 쪽 답변 검사에서 떨어진다
        answer = {"answer": "비밀답변", "source_ids": [], "search_card_id": ""}
        return httpx.Response(200, json=openai_reply(json.dumps(answer, ensure_ascii=False)))

    with caplog.at_level(logging.WARNING):
        answer = await answer_scene_question(backend(chat_generator(handler)), "휘도 플래시 기준이 뭐야?")
    assert answer["mode"] == "fallback" and answer["generation_error"] == "채팅 응답 또는 근거 ID 오류"
    assert any(r.name == "lumi.chat" and r.getMessage() == "챗봇 답변 형식 검사 실패: 이유=채팅 응답 또는 근거 ID 오류 답변길이=4"
               for r in caplog.records)
    assert not [r for r in caplog.records if r.name == "lumi.openai"]   # OpenAI 응답 자체는 정상
    assert "비밀답변" not in caplog.text and KEY not in caplog.text



# --- K-4 앱 재확인(2026-12-10 두 번째) -----------------------------------------------------------------------------
# 1. "휘도 플래시 + 빠른 장면 전환은 뭐야?"의 생성 답이 "내부 변수나 규칙 ID가 있어" 버려졌다. 원인: 모델 입력에 규칙 ID가
#    근거 키(O02…)와 PDF 검색 경로(rule_ids)로 들어갔다. 입력 단계에서 유형 이름으로 바꾸고, 거부할 때는 종류만 로그에 남긴다.
# 2. 근거 답변의 카드 연결 표시가 같은 기준·역할을 되풀이했다. 같은 조합은 한 번, 유형별로 묶는다.
# 3. 확정 문장이 있는 답에서 보충 설명이 기준값을 다시 풀어 쓰며 조건 관계를 틀렸다. 기준값이 든 문장은 뺀다.
# 4. 참고 자료 목록에서 PDF 구절은 그 근거 카드 항목으로 합치고, 역할은 카드 항목에만 붙인다.
# 5. 정적 공간 패턴의 한계 문구를 쉬운 말로 다시 썼다.

INTERSECTION_QUESTION = "휘도 플래시 + 빠른 장면 전환은 뭐야?"
FAKE_PASSAGES = [   # (색인 구절 ID, 근거 카드, 절, PDF 쪽). 본문은 테스트용 짧은 문장
    ("PDF-ITU-1-1", ["ITU-1"], "Annex 1 · Guideline 1", 5),
    ("PDF-ITU-4-1", ["ITU-7"], "Annex 1 · Guideline 1", 5),
    ("PDF-JOR-6-1", ["JOR-4"], "Table 1", 7),
]


def fake_pdf_search(monkeypatch):
    """PDF 색인 검색을 흉내 낸다: 실제 연구 그래프로 검색 경로(규칙 ID가 든 rule_ids)를 만든 구절을 돌려준다."""
    def retrieve(directory, question, labels, graph=None, *, card_id=None, exclude_ids=()):
        passages = [{"id": pid, "title": f"테스트 문서 {pid}", "page": page, "printed": str(page), "section": section,
                     "url": "https://example.org/doc", "body": "Test passage body.", "cards": cards}
                    for pid, cards, section, page in FAKE_PASSAGES if pid not in exclude_ids]
        paths = graph.passage_paths(list(graph.walk_rules(labels)), passages)
        if card_id is not None:
            paths = {pid: [link for link in links if link["card_id"] == card_id] for pid, links in paths.items()}
        return {"topic": None, "hits": [{**p, "paths": paths[p["id"]]} for p in passages if paths.get(p["id"])]}

    monkeypatch.setattr(chat_module, "retrieve", retrieve)
    monkeypatch.setattr(chat_module, "index_directory", lambda directory: directory)


def pdf_backend(generator, tmp_path):
    return SimpleNamespace(data_dir=tmp_path, rag=SimpleNamespace(generator=generator), configuration_message=None,
                           _consume_request=lambda: None)


class Echoing(Scripted):
    """받은 근거 키를 모두 답에 쓰고 모두 인용하는 가짜 생성기(모델이 키를 그대로 옮겨 쓰는 경우)."""

    async def generate_chat(self, context):
        self.contexts.append(context)
        return "이 설명은 " + ", ".join(context["sources"]) + " 자료로 정리했어요.", list(context["sources"])


async def test_intersection_question_model_input_has_no_rule_ids(monkeypatch, tmp_path):
    fake_pdf_search(monkeypatch)
    generator = Echoing("")
    answer = await answer_scene_question(pdf_backend(generator, tmp_path), INTERSECTION_QUESTION)
    context = generator.contexts[0]
    assert not INTERNAL_TERMS.search(json.dumps(context, ensure_ascii=False))
    assert {"교집합 구현 기준", "휘도 플래시 구현 기준", "빠른 장면 전환 구현 기준"} <= set(context["sources"])
    path = context["sources"]["PDF-ITU-1-1"]["검색 경로"][0]
    assert path == {"유형": "교집합", "규칙": "교집합 → 휘도 플래시", "근거 카드": "ITU-1"}
    # 키를 그대로 옮겨 쓴 답도 내부 이름 검사에 걸리지 않고, 인용은 원래 규칙 ID로 돌아가 참고 자료 목록에만 보인다.
    assert answer["mode"] == "generated" and answer["generation_error"] is None
    assert "O02 · 교집합 구현 기준" in titles(answer)
    assert not INTERNAL_TERMS.search(answer["text"])
    # 답에 돌려주는 검색 경로(evidence_paths)는 그대로 규칙 ID를 갖는다(화면·기록용, 모델 입력 아님)
    assert any(link["rule_ids"] == ["O02", "O01"] for link in answer["evidence_paths"])


async def test_internal_name_rejection_logs_only_the_kinds(caplog):
    reply = "교집합은 O02 규칙의 I_LF ∩ I_ST 구간이라 따로 표시해요."
    with caplog.at_level(logging.WARNING, logger="lumi.chat"):
        answer = await answer_scene_question(backend(Scripted(reply)), INTERSECTION_QUESTION)
    assert answer["mode"] == "fallback" and answer["generation_error"] == INTERNAL_REJECTED
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "챗봇 생성 답변의 내부 이름: 종류=내부 변수(I_…), 집합 기호(∩·∪), 규칙 ID(O00)" in logged
    assert "따로 표시해요" not in logged and "I_LF" not in logged      # 답 본문은 남기지 않는다


def test_model_input_cleanup_replaces_rule_ids_and_drops_leftover_internal_sentences(caplog):
    context = {"question": "q", "sources": {
        "O02": {"한계": "겹친 프레임만 이 유형으로 표시합니다. I_LF ∩ I_ST로 계산합니다.", "구현": "O01과 O03 조건을 함께 봅니다."},
        "ITU-1": {"claim": "플래시는 변화 쌍으로 정의한다."}}, "fixed_answer": ["O03의 면적 조건"]}
    with caplog.at_level(logging.WARNING, logger="lumi.chat"):
        view, back = chat_module.model_context(context, {"O01": "휘도 플래시", "O02": "교집합", "O03": "빠른 장면 전환"})
    assert back == {"교집합 구현 기준": "O02", "ITU-1": "ITU-1"}
    assert view["sources"]["교집합 구현 기준"] == {"한계": "겹친 프레임만 이 유형으로 표시합니다.",
                                               "구현": "휘도 플래시 규칙과 빠른 장면 전환 규칙 조건을 함께 봅니다."}
    assert view["fixed_answer"] == ["빠른 장면 전환 규칙의 면적 조건"]
    assert context["sources"]["O02"]["한계"].endswith("I_LF ∩ I_ST로 계산합니다.")   # 원래 근거는 그대로
    logged = [record.getMessage() for record in caplog.records]
    assert "생성 모델 입력에서 내부 이름이 든 문장을 뺌: 종류=내부 변수(I_…) 항목=교집합 구현 기준.한계" in logged
    assert "생성 모델 입력에서 내부 이름이 든 문장을 뺌: 종류=집합 기호(∩·∪) 항목=교집합 구현 기준.한계" in logged


def test_card_links_are_grouped_once_per_criterion_and_role():
    entries = [("휘도 플래시", "유효한 휘도 전이의 진폭 조건", "근거"), ("빠른 장면 전환", "유효한 휘도 전이의 진폭 조건", "근거"),
               ("휘도 플래시", "유효한 휘도 전이의 진폭 조건", "근거"), ("휘도 플래시", "1초 안의 교대 전이 수", "근거"),
               ("빠른 장면 전환", "화면 대부분이 함께 바뀐 면적", "대조(표준과 다른 점)"),
               ("정적 공간 패턴", None, "규칙 배경 참고(기준값의 근거 아님)")]
    assert wording.link_parts(entries) == [
        "휘도 플래시·빠른 장면 전환: 유효한 휘도 전이의 진폭 조건 근거",
        "휘도 플래시: 1초 안의 교대 전이 수 근거",
        "빠른 장면 전환: 화면 대부분이 함께 바뀐 면적 대조(표준과 다른 점)",
        "정적 공간 패턴: 규칙 배경 참고(기준값의 근거 아님)"]
    assert wording.link_parts(entries[:2], with_types=False) == ["유효한 휘도 전이의 진폭 조건 근거"]


async def test_fallback_card_links_name_each_criterion_and_role_once():
    answer = await answer_scene_question(backend(Failing("x")), INTERSECTION_QUESTION)
    assert answer["mode"] == "fallback"
    assert "(ITU-1 · 휘도 플래시·빠른 장면 전환: 유효한 휘도 전이의 진폭 조건 근거)" in answer["text"]
    assert "(ITU-7 · 빠른 장면 전환: 화면 대부분이 함께 바뀐 면적 대조(표준과 다른 점))" in answer["text"]


async def test_supplement_sentences_with_criterion_values_are_dropped(caplog):
    reply = ("공간 패턴은 줄무늬처럼 반복되는 무늬가 넓게 보이는지를 봅니다. "
             "면적 25% 초과이고 움직임 넷 중 하나라도 해당하면 움직이는 무늬예요. "
             "루미 1.1만 무늬의 움직임을 따로 확인하고, 근거 ITU-4는 무늬 면적 조항이에요.")
    with caplog.at_level(logging.WARNING, logger="lumi.chat"):
        answer = await answer_scene_question(backend(Scripted(reply)), TWO_TYPE_QUESTION)
    assert answer["mode"] == "generated"
    fixed, supplement = answer["text"].split("\n\n", 1)
    assert "움직이는 무늬 면적 25% 초과" in fixed                       # 기준값은 확정 문장에만
    assert supplement == ("공간 패턴은 줄무늬처럼 반복되는 무늬가 넓게 보이는지를 봅니다. "
                          "루미 1.1만 무늬의 움직임을 따로 확인하고, 근거 ITU-4는 무늬 면적 조항이에요.")
    assert "챗봇 보충 설명에서 기준값이 든 문장 1개를 뺌" in [record.getMessage() for record in caplog.records]


async def test_supplement_made_only_of_values_falls_back():
    answer = await answer_scene_question(backend(Scripted("무늬 면적 40% 초과, 명암 쌍 6쌍 이상이에요.")), TWO_TYPE_QUESTION)
    assert answer["mode"] == "fallback" and answer["generation_error"] == chat_module.VALUE_REJECTED


@pytest.mark.parametrize("sentence, has_value", [
    ("무늬 위상 이동 속도 0.5 Hz 이상", True), ("겹침 0.9 미만", True), ("밝은 화면의 대비 1/17", True),
    ("면적 25%", True), ("6쌍", True), ("15 °/s", True), ("지속 0.5초", True), ("3회 넘게", True),
    ("루미 1.1에서 추가된 유형", False), ("근거 ITU-4와 W05-1", False), ("LUMI11-1 코드", False), ("두 유형이 겹친 구간", False),
])
def test_criterion_values_are_recognised(sentence, has_value):
    assert bool(chat_module.CRITERION_VALUE.search(sentence)) is has_value


async def test_pdf_passages_are_merged_into_their_card_items(monkeypatch, tmp_path):
    fake_pdf_search(monkeypatch)
    research = load_research_graph()
    answer = await answer_scene_question(pdf_backend(Echoing(""), tmp_path), INTERSECTION_QUESTION)
    shown = titles(answer)
    assert not any(title.startswith("테스트 문서") for title in shown)   # 구절 항목은 따로 나오지 않는다
    assert research.source_link("ITU-1")["title"] + " · 구절: Annex 1 · Guideline 1(5쪽) [근거]" in shown
    assert research.source_link("ITU-7")["title"] + " · 구절: Annex 1 · Guideline 1(5쪽) [대조(표준과 다른 점)]" in shown
    assert research.source_link("JOR-4")["title"] + " · 구절: Table 1(7쪽) [근거·대조(표준과 다른 점)]" in shown
    assert all(title.count(" [") <= 1 for title in shown)                 # 역할 표시는 항목마다 하나
    assert len(shown) == len(set(shown))


def test_static_pattern_caveat_is_plain(kg):
    caveat = wording.rule_plain(kg, "정적 공간 패턴", None, "O07")["caveat"]
    assert "루미 1.0은 무늬가 일정 시간 이어지는지만 보고 움직이는지는 따로 확인하지 않아서" in caveat
    assert "보장" not in caveat and not INTERNAL_TERMS.search(caveat)
