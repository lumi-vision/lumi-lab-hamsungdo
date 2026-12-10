"""K-4 보완(2026-12-10): 앱 확인에서 나온 챗봇 답변 문제를 가짜 생성기·가짜 OpenAI 응답으로 확인한다.

- 버전 비교 질문은 지식그래프 비교(kg_compare_versions)의 확정 문장으로 먼저 답한다. 추가·변경·빠짐·공통을 모두 쓴다.
- 출처 질문은 그래프의 역할 문장(근거·참고·대조)을 그대로 붙이고, 참고 자료 목록에도 항목마다 역할을 붙인다.
- "이 기준"처럼 대상이 모호하면 어떤 유형인지 되묻는다.
- 사용자 지시로 빼는 카드(EXCLUDED_CLAIMS)는 원본에는 남고 답변·참고 자료에는 나오지 않는다.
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

from server.hazard_subtitles import chat as chat_module
from server.hazard_subtitles.chat import (
    DEICTIC, INTERNAL_REJECTED, ROLE_REJECTED, VERSION_REJECTED, VERSION_SOURCE, answer_scene_question, role_mixed,
    version_pair,
)
from server.hazard_subtitles.display import shown_answer
from server.hazard_subtitles.openai_client import (
    EMPTY_ERROR, FORMAT_ERROR, JSON_ERROR, REFUSAL_ERROR, OpenAIError, OpenAIResponses,
)
from server.hazard_subtitles.rag_generator import CHAT_MAX_OUTPUT_TOKENS, OpenAIChatGenerator, RagGenerationError
from server.hazard_subtitles.research_graph import load_research_graph
from server.knowledge_graph import wording
from server.knowledge_graph.graph import (
    EXCLUDED_CLAIMS, INTERNAL_TERMS, JsonKnowledgeGraph, KGBackendError, load_knowledge_graph, snapshot_path,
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


# --- 4. 빼는 카드 ------------------------------------------------------------------------------------------------

def test_excluded_cards_stay_in_the_source_file_but_not_in_answer_sources():
    research = load_research_graph()
    rule = research.rules["정적 공간 패턴"]
    assert set(EXCLUDED_CLAIMS) <= set(rule["sources"])          # 원본은 그대로
    assert not set(EXCLUDED_CLAIMS) & set(research.answer_sources(rule))
    assert not set(EXCLUDED_CLAIMS) & set(research.answer_cards)


@pytest.mark.parametrize("question", ["정적 공간 패턴 기준이 뭐야?", "공간 패턴 출처가 뭐야?", "줄무늬는 왜 위험해?"])
async def test_excluded_cards_never_reach_answers_or_reference_lists(question):
    research = load_research_graph()
    questions = [question] + [f"정적 공간 패턴 {research.cards[c]['title']} 근거" for c in EXCLUDED_CLAIMS]
    for asked in questions:
        generator = Reviewing("설명")
        answer = await answer_scene_question(backend(generator), asked)
        context = generator.contexts[0]
        used = " ".join([answer["text"], *titles(answer), *context["sources"], *(generator.options or {})])
        assert not any(card in used for card in EXCLUDED_CLAIMS), asked


# --- 6. 내부 이름 ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("hazard", ["휘도 플래시", "교집합", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장",
                                    "정적 공간 패턴", "동적 공간 패턴"])
async def test_answers_and_model_input_have_no_internal_names(hazard):
    generator = Scripted("설명")
    answer = await answer_scene_question(backend(generator), f"{hazard} 기준이 어떻게 돼?")
    assert not INTERNAL_TERMS.search(answer["text"])
    for key, fact in generator.contexts[0]["sources"].items():
        if key.startswith("O"):                                   # 규칙 설명: 쉬운 말(구현·한계)과 기준 문장
            shown = json.dumps({k: v for k, v in fact.items()}, ensure_ascii=False)
            assert not INTERNAL_TERMS.search(shown), (hazard, key)
            assert fact["구현"] and fact["한계"]
    fallback = await answer_scene_question(backend(Scripted("I_LF와 I_ST의 AND 연산이에요(출처: O02).")),
                                           f"{hazard} 기준이 어떻게 돼?")
    assert fallback["generation_error"] == INTERNAL_REJECTED and not INTERNAL_TERMS.search(fallback["text"])


async def test_intersection_is_explained_in_plain_words():
    generator = Scripted("설명")
    await answer_scene_question(backend(generator), "교집합은 뭐야?")
    fact = generator.contexts[0]["sources"]["O02"]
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
    root = Path(__file__).resolve().parents[1]
    assert (root / "web_player/server/korean.py").read_bytes() == (root / "shared/korean.py").read_bytes()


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
        rule = next(key for key in payload["sources"] if key.startswith("O"))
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
