"""V2.5 M8 챗봇(명세 05 §1·§4, 03 §0, 테스트 A01): ask_hazard_question의 파이프라인 구간·영상 전체 답변.

실제 OpenAI는 부르지 않는다(가짜 Responses API, tests/conftest.py가 그 밖의 요청을 막는다). 확인하는 것:
- 답변은 그 구간을 판정한 엔진 버전(루미 1.0/1.1) 기준이고, 다른 버전을 섞지 않는다.
- 영상 전체 질문(A01)은 실제 구간 기록으로만 센다. 구간이 없어도 "안전하다"고 하지 않는다.
- 생성 답변이 안전을 단정하면 쓰지 않고 근거로만 정리한다(fallback). 판정은 바뀌지 않는다.
- 근거가 없거나 계산에 실패·시간 초과한 항목은 "확인하기 어려운 항목"(unavailable)으로 사유와 함께 돌려준다.
- 키 없음·일일 한도·답변 시간 초과는 근거 답변(fallback)과 그 사유(generation_error)로 끝난다.
"""

import asyncio
from types import SimpleNamespace

import pytest

from core.explanation import qa as qa_module
from core.explanation.contracts import PipelineResult
from core.explanation.qa import EVIDENCE_TIMEOUT, answer_pipeline_question, answer_pipeline_video_question
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from core.explanation.hazard_subtitles import chat as chat_module
from core.explanation.hazard_subtitles.chat import SAFETY_NOTE, answer_question, answer_scene_question, named_types
from core.explanation.hazard_subtitles.openai_client import KEY_MISSING
from core.explanation.hazard_subtitles.rag_generator import RagGenerationError, chat_result
from test_pipeline_detections import ENGINE_10, ENGINE_11, detections
from test_pipeline_openai import KEY, FakeOpenAI, make

NO_GENERATOR = SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=None))
SCENE = "무대 위에서 가수가 노래한다."
# 엔진 이름 → (화면 이름, 섞이면 안 되는 다른 버전 이름, detections의 engine)
ENGINES = {"lumi-1.1": ("루미 1.1", "루미 1.0", ENGINE_11), "lumi-1.0": ("루미 1.0", "루미 1.1", ENGINE_10)}
FLASH_EVENT = {"event_id": "event-1", "start_ms": 1700, "end_ms": 2600, "risk_types": ["휘도 플래시"]}


@pytest.fixture(scope="module")
def video(make_video):
    return make_video("챗봇 입력.mp4", "testsrc2=s=320x180:r=30:d=3")


@pytest.fixture(autouse=True)
def no_a1_worker(monkeypatch):
    from core.explanation.tools import measure as measure_module

    async def forbidden(module, args, *, timeout_s, name):
        raise AssertionError("판정 엔진의 측정이 있는데 A1 측정 워커가 실행되었습니다.")

    monkeypatch.setattr(measure_module, "run_detector_worker", forbidden)


async def finish(pipeline, video, data=None):
    started = await pipeline.start(str(video), detections=data or detections())
    async with asyncio.timeout(120):
        await pipeline.tasks[started["job_id"]]
    assert pipeline.status(started["job_id"])["status"] == "completed"
    return started["job_id"], PipelineResult.model_validate(pipeline.result(started["job_id"]))


# --- 엔진 버전 분리(루미 1.0 / 1.1) ---------------------------------------------------------------------------------

async def test_answers_follow_the_engine_that_judged_the_segment(tmp_path, video):
    pipeline = make(tmp_path, video, describer=FakeSceneDescriber(SCENE))
    try:
        for name, (label, other, engine) in ENGINES.items():
            job_id, result = await finish(pipeline, video, detections(engine))
            assert {record.segment.model.name for record in result.segments} == {name}
            for record in result.segments:
                answer = await answer_pipeline_question(pipeline, NO_GENERATOR, "이 구간은 왜 위험해?", job_id,
                                                        record.segment.segment_id)
                info = answer["pipeline"]
                assert info["scope"] == "segment" and info["job_id"] == job_id
                assert info["engine"] == {"name": name, "version": engine["version"], "label": label}
                assert f"{label} 규칙 엔진(LUMI)({name}@{engine['version']})" in answer["text"]
                assert other not in answer["text"]                       # 다른 버전을 섞지 않는다
                assert info["hazard_type"] == record.segment.hazard_type  # 판정은 그대로 옮긴다
            whole = await answer_pipeline_video_question(pipeline, NO_GENERATOR, "이 영상 전체 요약해줘", job_id)
            assert [item["name"] for item in whole["pipeline"]["engines"]] == [name]
            assert f"{label}({name}@{engine['version']})" in whole["text"] and other not in whole["text"]
    finally:
        await pipeline.close()


# --- A01 영상 전체 질문, 안전 단정 금지 --------------------------------------------------------------------------------

async def test_a01_video_question_counts_real_segments_and_never_says_safe(tmp_path, video, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    fake = FakeOpenAI(answer="검출된 구간은 짧아서 이 영상은 안전합니다. 그냥 보셔도 괜찮아요.")
    pipeline = make(tmp_path, video, fake)
    try:
        job_id, result = await finish(pipeline, video)
        answer = await answer_pipeline_video_question(pipeline, NO_GENERATOR, "이 영상 안전해? 위험 구간이 몇 개야?",
                                                      job_id)
        info = answer["pipeline"]
        assert info["segment_count"] == len(result.segments) == 2
        assert info["hazard_types"] == ["정적 공간 패턴", "휘도 플래시"]
        assert f"위험 구간 {len(result.segments)}개" in answer["text"]
        assert "정적 공간 패턴 · 1개: 0.5–1.5초" in answer["text"] and "휘도 플래시 · 1개: 1.7–2.6초" in answer["text"]
        # 생성 답변은 안전을 단정해 쓰지 않는다 → 근거로만 정리하고 사유를 밝힌다. 맨 앞에는 고정 안내.
        assert len(fake.bodies("chat_answer")) == 1
        assert answer["mode"] == "fallback" and "안전을 단정" in answer["generation_error"]
        assert answer["text"].startswith(SAFETY_NOTE)
        assert "안전합니다" not in answer["text"] and "괜찮아요" not in answer["text"]
        # 판정은 바뀌지 않는다.
        assert PipelineResult.model_validate(pipeline.result(job_id)) == result
    finally:
        await pipeline.close()


async def test_a01_without_segments_is_not_called_safe_and_sends_nothing(tmp_path, video, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    fake = FakeOpenAI(answer="안전합니다.")
    pipeline = make(tmp_path, video, fake)
    try:
        job_id, result = await finish(pipeline, video, detections(segments=[]))
        assert result.segments == []
        answer = await answer_pipeline_video_question(pipeline, NO_GENERATOR, "이 영상 봐도 돼?", job_id)
        assert answer["mode"] == "recorded" and answer["pipeline"]["segment_count"] == 0
        assert "위험 구간이 없어요" in answer["text"] and SAFETY_NOTE in answer["text"]
        assert "안전합니다" not in answer["text"] and fake.requests == []   # 생성 모델을 부르지 않는다
    finally:
        await pipeline.close()


def test_safety_questions_are_recognised():
    for question in ("이 영상 안전해?", "아이가 봐도 돼?", "괜찮은 영상이야?", "시청해도 될까", "위험하지 않아?"):
        assert chat_module.safety_question(question), question
    for question in ("이 구간은 왜 위험해?", "적색 플래시 기준이 뭐야?"):
        assert not chat_module.safety_question(question), question


@pytest.mark.parametrize("reply", ["이 장면은 안전합니다.", "보셔도 돼요.", "위험하지 않아요.", "문제 없어요.",
                                   "안심하셔도 됩니다.", "안전한 영상이에요."])
def test_generated_safety_claims_are_rejected(reply):
    with pytest.raises(RagGenerationError, match="안전을 단정"):
        chat_result({"answer": reply, "source_ids": ["R1"]}, ["R1"])


def test_answers_that_do_not_claim_safety_pass():
    for reply in ("검출되지 않았다고 해서 안전이 보장되지는 않아요.", "휘도 플래시 기준을 넘는 깜박임이 반복돼요."):
        assert chat_result({"answer": reply, "source_ids": ["R1"]}, ["R1"]) == (reply, ["R1"])


# --- "검출 없음" 단정 금지(2026-12-08 리허설) -----------------------------------------------------------------------

ABSENCE = "현재 영상에서 검출된 위험 유형이 없습니다. 휘도 플래시 등 위험 유형이 관측되지 않았습니다."


class ScriptedChat:
    """가짜 답변 생성기: 정한 답을 그대로 돌려준다(OpenAI를 부르지 않는다)."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    async def generate_chat(self, context):
        self.calls += 1
        return self.reply, ["O01"]


def scripted(reply):
    generator = ScriptedChat(reply)
    return generator, SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=generator),
                                      configuration_message=None, _consume_request=lambda: None)


@pytest.mark.parametrize("segments", [0, 1, 8])
@pytest.mark.parametrize("reply", [ABSENCE, "이 영상에는 위험이 없어요.", "적색 플래시는 검출되지 않았어요.",
                                   "휘도 플래시 기준을 넘는 변화가 관측되지 않았습니다.",
                                   # 표현 우회(2026-12-08): 같은 뜻의 다른 말도 단정이다.
                                   "적색 플래시는 탐지되지 않았어요.", "다른 위험은 탐지된 것이 없어요.",
                                   "위험한 장면은 발견되지 않았습니다.", "이 영상은 문제없어요.", "문제가 없는 영상이에요.",
                                   "이 정도면 괜찮아요.", "위험 구간이 없어요.", "감지된 위험이 하나도 없어요."])
def test_absence_claims_are_recognised(reply, segments):
    assert chat_module.absence_claim(reply, segments)


CAVEATS = ["검출되지 않았다고 해서 안전이 보장되지는 않아요.",
           "이 결과에 없다고 해서 그 위험이 없다는 뜻은 아니에요.",
           "루미 1.0은 동적 공간 패턴을 검사하지 않아 검출되지 않아요.",
           "적색 플래시는 검출되지 않았지만 안전이 보장되지는 않아요.",
           "탐지되지 않았더라도 안전을 보장하는 것은 아니에요.",
           "LUMI는 영상이 괜찮은지 판단하지 않아요."]


@pytest.mark.parametrize("reply", CAVEATS + ["휘도 플래시는 밝기가 1초에 3번 넘게 크게 바뀌는 유형이에요."])
def test_caveats_pass_only_when_the_answer_uses_no_segments(reply):
    # 단서 예외는 구간 0개(유형 설명 등)일 때만. 구간이 1개 이상이면 같은 문장에 단서가 있어도 부재 표현을 거부한다.
    assert not chat_module.absence_claim(reply, 0)
    has_absence = reply in CAVEATS
    assert chat_module.absence_claim(reply, 1) is has_absence
    assert chat_module.absence_claim(reply, 8) is has_absence


def test_a_caveat_in_another_sentence_does_not_excuse_an_absence_claim():
    assert chat_module.absence_claim("이 영상에서 위험은 검출되지 않았어요. 안전이 보장되지는 않아요.", 0)


@pytest.mark.parametrize("reply, count, found", [
    ("위험 구간 8개가 있어요.", 8, True), ("모두 8 구간이에요.", 8, True), ("여덟 개 구간이 검출됐어요.", 8, True),
    ("두 곳에서 검출됐어요.", 2, True), ("검출한 구간은 휘도 플래시예요.", 1, False), ("위험 구간 18개", 8, False),
    ("구간이 여러 개 있어요.", 3, False), ("휘도 플래시가 검출됐어요.", 2, False)])
def test_segment_counts_are_found_in_digits_or_native_numbers(reply, count, found):
    assert chat_module.mentions_count(reply, count) is found


async def test_type_answers_never_say_that_nothing_was_detected():
    # 리허설 재현: 작업 정보 없는 유형 설명(웹이 hazard_types만 넘김)에 생성 답변이 "검출된 위험 유형이 없습니다"라고 썼다.
    generator, service = scripted(ABSENCE)
    answer = await answer_question(service, "현재 영상에서 검출된 위험", hazard_types=["휘도 플래시"])
    assert generator.calls == 1
    assert answer["mode"] == "fallback" and answer["generation_error"] == chat_module.ABSENCE_REJECTED
    assert not chat_module.absence_claim(answer["text"]) and "관측되지 않" not in answer["text"]
    assert answer["text"].startswith("휘도 플래시 ·") and answer["sources"]          # 근거 정리 답변
    # 안전 보증이 아니라는 단서가 붙은 문장과 유형 설명은 그대로 쓴다.
    _, service = scripted("휘도 플래시는 밝기가 빠르게 반복되는 유형이에요. 검출되지 않았다고 해서 안전이 보장되지는 않아요.")
    kept = await answer_question(service, "휘도 플래시가 뭐야?", hazard_types=["휘도 플래시"])
    assert kept["mode"] == "generated" and kept["generation_error"] is None


async def test_answers_with_segment_records_never_say_that_nothing_was_detected():
    # 구간 기록이 있는 답(구간·영상 전체)에서 "검출 없음"은 기록과 다르다. 0개일 때는 생성 모델 없이 기록으로 답한다
    # (test_a01_without_segments_is_not_called_safe_and_sends_nothing).
    _, service = scripted("이 구간에서 적색 플래시는 검출되지 않았어요.")
    answer = await answer_scene_question(service, "적색 플래시도 있어?", _event=FLASH_EVENT,
                                         _observations=["판정 · 루미 1.0 규칙 엔진(LUMI)이(가) 휘도 플래시(으)로 판정."])
    assert answer["mode"] == "fallback" and answer["generation_error"] == chat_module.ABSENCE_REJECTED
    assert "검출되지 않았어요" not in answer["text"] and "이 장면의 검출 기록" in answer["text"]
    # 단서가 같은 문장에 있어도, 표현을 바꿔도 구간 기록이 있으면 쓰지 않는다.
    for reply in ("이 구간에서 적색 플래시는 검출되지 않았지만 안전이 보장되지는 않아요.",
                  "적색 플래시는 탐지된 것이 없어요.", "다른 부분은 문제없어요."):
        _, service = scripted(reply)
        hedged = await answer_scene_question(service, "적색 플래시도 있어?", _event=FLASH_EVENT,
                                             _observations=["판정 · 루미 1.0 규칙 엔진(LUMI)이(가) 휘도 플래시(으)로 판정."])
        assert hedged["mode"] == "fallback" and hedged["generation_error"] == chat_module.ABSENCE_REJECTED, reply
        assert reply not in hedged["text"]


VIDEO_EVENT = {"event_id": "job-1", "start_ms": 500, "end_ms": 9000, "risk_types": ["휘도 플래시", "정적 공간 패턴"]}
VIDEO_LINES = ["영상 전체 · 위험 구간 8개", "휘도 플래시 · 5개", "정적 공간 패턴 · 3개"]


async def video_answer(reply, count=8):
    generator, service = scripted(reply)
    answer = await answer_scene_question(service, "이 영상 전체에서 검출된 위험 알려줘", _event=VIDEO_EVENT,
                                         _observations=VIDEO_LINES, _scope="video", _segment_count=count)
    assert generator.calls == 1
    return answer


@pytest.mark.parametrize("reply", ["휘도 플래시와 정적 공간 패턴이 검출됐어요.", "위험 구간이 여러 개 있어요.",
                                   "위험 구간 18개가 있어요."])
async def test_whole_video_answers_without_the_real_segment_count_are_not_used(reply):
    answer = await video_answer(reply)
    assert answer["mode"] == "fallback" and "실제 위험 구간 수(8개)" in answer["generation_error"]
    assert reply not in answer["text"] and "위험 구간 8개" in answer["text"]       # 근거 정리 답변


@pytest.mark.parametrize("reply", ["위험 구간 8개가 있어요. 휘도 플래시 5개, 정적 공간 패턴 3개예요.",
                                   "모두 여덟 개 구간이 검출됐어요."])
async def test_whole_video_answers_with_the_real_segment_count_are_used(reply):
    answer = await video_answer(reply)
    assert answer["mode"] == "generated" and answer["generation_error"] is None and reply in answer["text"]


async def test_whole_video_answers_with_the_count_still_never_say_that_nothing_else_was_found():
    answer = await video_answer("위험 구간 8개예요. 그 밖의 위험은 검출되지 않았지만 안전이 보장되지는 않아요.")
    assert answer["mode"] == "fallback" and answer["generation_error"] == chat_module.ABSENCE_REJECTED


async def test_a01_generated_video_answer_must_carry_the_segment_count(tmp_path, video, monkeypatch):
    # 실제 경로(answer_pipeline_video_question → 가짜 OpenAI): 구간 2개인 결과로 영상 전체 질문에 답한다.
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    fake = FakeOpenAI(answer="정적 공간 패턴과 휘도 플래시가 검출됐어요.")
    pipeline = make(tmp_path, video, fake)
    try:
        job_id, result = await finish(pipeline, video)
        assert len(result.segments) == 2
        question = "이 영상 전체에서 검출된 위험 알려줘"
        missing = await answer_pipeline_video_question(pipeline, NO_GENERATOR, question, job_id)
        assert missing["mode"] == "fallback" and "실제 위험 구간 수(2개)" in missing["generation_error"]
        assert fake.answer not in missing["text"] and "위험 구간 2개" in missing["text"]
        fake.answer = "적색 플래시는 탐지되지 않았지만 안전이 보장되지는 않아요. 위험 구간 2개가 있어요."
        hedged = await answer_pipeline_video_question(pipeline, NO_GENERATOR, question, job_id)
        assert hedged["mode"] == "fallback" and hedged["generation_error"] == chat_module.ABSENCE_REJECTED
        fake.answer = "위험 구간 2개가 있어요. 정적 공간 패턴 1개와 휘도 플래시 1개예요."
        counted = await answer_pipeline_video_question(pipeline, NO_GENERATOR, question, job_id)
        assert counted["mode"] == "generated" and fake.answer in counted["text"]
        assert len(fake.bodies("chat_answer")) == 3
        assert PipelineResult.model_validate(pipeline.result(job_id)) == result   # 판정은 바뀌지 않는다
    finally:
        await pipeline.close()


async def test_safety_question_without_a_topic_still_gets_the_note():
    answer = await answer_scene_question(NO_GENERATOR, "이거 봐도 돼?")
    assert answer["mode"] == "clarify" and answer["text"].startswith(SAFETY_NOTE)


# --- 근거 없음·계산 실패·시간 초과 → 확인하기 어려운 항목 ------------------------------------------------------------

async def test_failed_evidence_is_listed_as_unavailable_not_invented(tmp_path, video):
    pipeline = make(tmp_path, video, describer=FakeSceneDescriber(fail=True))
    try:
        job_id, result = await finish(pipeline, video)
        record = result.segments[0]
        answer = await answer_pipeline_question(pipeline, NO_GENERATOR, "이 구간은 왜 위험해?", job_id,
                                                record.segment.segment_id)
        items = {item["item"]: item["reason"] for item in answer["unavailable"]}
        assert "가짜 VLM 실패" in items["장면 설명"] and items["건너뛰기 자막"]
        assert "확인하기 어려운 항목 · 장면 설명" in answer["text"]
        assert "장면 설명 ·" not in answer["text"].replace("확인하기 어려운 항목 · 장면 설명", "")
        video_answer = await answer_pipeline_video_question(pipeline, NO_GENERATOR, "전체 요약해줘", job_id)
        assert any(item["item"] == "장면 설명" and "2개 구간" in item["reason"] for item in video_answer["unavailable"])
    finally:
        await pipeline.close()


async def test_evidence_that_does_not_finish_in_time_is_unavailable(tmp_path, video, monkeypatch):
    pipeline = make(tmp_path, video, describer=FakeSceneDescriber(fail=True))
    try:
        job_id, result = await finish(pipeline, video)

        async def slow(job_id, segment_id, step):
            await asyncio.sleep(30)

        monkeypatch.setattr(qa_module, "EVIDENCE_SECONDS", 0.05)
        monkeypatch.setattr(pipeline, "evidence", slow)
        answer = await answer_pipeline_question(pipeline, NO_GENERATOR, "왜 검출됐어?", job_id,
                                                result.segments[1].segment.segment_id)
        assert {"item": "장면 설명", "reason": EVIDENCE_TIMEOUT} in answer["unavailable"]
        assert answer["agent_steps"][0] == {"action": "pipeline_evidence", "step": "scene", "status": "failed"}
    finally:
        await pipeline.close()


async def test_type_without_research_rules_is_defined_but_criteria_are_unavailable(monkeypatch):
    # 연구 그래프에 규칙이 없는 유형은 정의만 쓰고 기준·근거 카드는 "확인하기 어려운 항목"으로 남긴다.
    # 동적 공간 패턴은 K-1에서 O08 규칙을 넣었으므로, 규칙을 뺀 그래프로 이 경로를 확인한다.
    from knowledge.graph.research_graph import load_research_graph

    graph = load_research_graph()
    del graph.rules["동적 공간 패턴"]
    monkeypatch.setattr(chat_module, "load_research_graph", lambda: graph)
    answer = await answer_question(NO_GENERATOR, "이 유형은 어떤 거야?", hazard_types=["동적 공간 패턴"])
    assert answer["topic"] == "동적 공간 패턴" and "동적 공간 패턴 ·" in answer["text"]
    assert answer["unavailable"] == [{"item": "동적 공간 패턴 구현 기준·근거 카드",
                                      "reason": "지식 그래프에 아직 등록되지 않아 정의만 설명할 수 있어요."}]
    covered = await answer_question(NO_GENERATOR, "기준이 뭐야?", hazard_types=["적색 플래시"])
    assert covered["topic"] == "적색 플래시" and covered["unavailable"] == [] and covered["sources"]


async def test_dynamic_pattern_criteria_come_from_the_lumi11_rule():
    # K-1: 동적 공간 패턴은 O08 규칙(루미 1.1)과 ITU-4·LUMI11-1 출처로 기준을 설명한다.
    answer = await answer_question(NO_GENERATOR, "기준이 뭐야?", hazard_types=["동적 공간 패턴"])
    assert answer["topic"] == "동적 공간 패턴" and answer["unavailable"] == []
    # K-4: 기준 문장은 지식그래프의 루미 1.1 값·비교 방향·출처 성격으로 쓴다
    assert "동적 공간 패턴 구현 기준 (혼합)\n[루미 1.1 값]" in answer["text"]
    assert "무늬 위상 이동 속도 0.5 Hz 이상" in answer["text"]
    titles = [source["title"] for source in answer["sources"]]
    assert titles[0] == "O08 · 동적 공간 패턴 구현 기준" and any(t.startswith("ITU-4 ·") for t in titles)


def test_hazard_types_are_checked_and_only_for_type_questions():
    with pytest.raises(ValueError, match="LUMI 위험 유형"):
        asyncio.run(answer_question(NO_GENERATOR, "뭐야?", hazard_types=["안전"]))
    with pytest.raises(ValueError, match="LUMI 위험 유형"):
        asyncio.run(answer_question(NO_GENERATOR, "뭐야?", hazard_types="적색 플래시"))
    with pytest.raises(ValueError, match="유형 설명 질문"):
        asyncio.run(answer_question(NO_GENERATOR, "뭐야?", job_id="job", hazard_types=["적색 플래시"]))


def test_named_types_tell_dynamic_and_static_patterns_apart():
    assert named_types("동적 패턴이 뭐야?") == ["동적 공간 패턴"]
    assert named_types("정적 패턴이랑 동적 공간 패턴 차이") == ["정적 공간 패턴", "동적 공간 패턴"]
    assert named_types("움직이는 무늬도 검사해?") == ["동적 공간 패턴"]


def test_the_shown_name_of_the_intersection_means_the_intersection():
    # 백로그 5: 교집합은 화면에 "휘도 플래시 + 빠른 장면 전환"으로 보인다. 그 이름 그대로 물으면 교집합이다.
    assert named_types("휘도 플래시 + 빠른 장면 전환은 뭐야?") == ["교집합"]
    assert named_types("휘도플래시+빠른장면전환") == ["교집합"]
    assert named_types("휘도 플래시와 빠른 장면 전환 차이") == ["휘도 플래시", "빠른 장면 전환"]
    answer = asyncio.run(answer_question(NO_GENERATOR, "휘도 플래시 + 빠른 장면 전환은 뭐야?"))
    assert answer["topic"] == "교집합"


# --- K-4 지식그래프 기준 문장과 측정 비교 ----------------------------------------------------------------------------

async def test_segment_answers_use_the_judging_version_values_and_compare_measurements(tmp_path, video):
    pipeline = make(tmp_path, video, describer=FakeSceneDescriber(SCENE))
    try:
        for name, (label, other, engine) in ENGINES.items():
            job_id, result = await finish(pipeline, video, detections(engine))
            record = next(r for r in result.segments if r.segment.hazard_type == "정적 공간 패턴")
            answer = await answer_pipeline_question(pipeline, NO_GENERATOR, "면적 기준은?", job_id,
                                                    record.segment.segment_id)
            text = answer["text"]
            assert answer["pipeline"]["criteria_engine"] == name and answer["pipeline"]["hazard_type"] == "정적 공간 패턴"
            assert f"[{label} 값]" in text and other not in text
            assert "무늬 면적 40% 초과 (표준 값 그대로) · 근거 ITU-4" in text
            assert "공간 주파수 하한 1 cpd 이상, 공간 주파수 상한 10 cpd 이하 (LUMI가 정한 값) · 참고 F25-1·HAR-2" in text
            # 측정값(그 버전 엔진의 프레임 측정)을 같은 버전 기준과 비교한다. 40%인 프레임은 「초과」가 아니다.
            assert ("측정 비교 · 무늬 면적 비율: 구간 10프레임의 측정 범위 40%–50%, "
                    "기준(무늬 면적 40% 초과)을 만족한 프레임 5개.") in text
            assert "측정 비교는 설명용이며 판정은 엔진 결과 그대로입니다." in text
            assert "기준값 확인" not in text                             # 보낸 기준값이 그래프 값과 같다
        changed = detections(ENGINE_11, criteria={"pattern_area_min": 0.41, "pattern_min_pairs": 6})
        job_id, result = await finish(pipeline, video, changed)
        record = next(r for r in result.segments if r.segment.hazard_type == "정적 공간 패턴")
        answer = await answer_pipeline_question(pipeline, NO_GENERATOR, "면적 기준은?", job_id,
                                                record.segment.segment_id)
        assert ("기준값 확인 · 판정 엔진이 보낸 기준값이 지식그래프의 같은 버전 값과 다름: "
                "pattern_area_min(엔진 0.41, 지식그래프 0.4)") in answer["text"]
        whole = await answer_pipeline_video_question(pipeline, NO_GENERATOR, "이 영상 기준이 뭐야?", job_id)
        assert whole["pipeline"]["criteria_engine"] == "lumi-1.1"
    finally:
        await pipeline.close()


async def test_generated_answers_get_the_criteria_wording_and_card_roles():
    captured = {}

    class Capture(ScriptedChat):
        async def generate_chat(self, context):
            captured.update(context)
            return await super().generate_chat(context)

    generator = Capture("설명")
    backend = SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=generator), configuration_message=None,
                              _consume_request=lambda: None)
    await answer_scene_question(backend, "줄무늬 공간 주파수 기준은?", _event={
        "event_id": "e", "start_ms": 0, "end_ms": 1000, "risk_types": ["정적 공간 패턴"]},
        _observations=["판정 · 루미 1.0"], _engine="lumi-1.0")
    rule = captured["sources"]["정적 공간 패턴 구현 기준"]   # 모델 입력의 키는 규칙 ID 대신 유형 이름
    assert rule["조건"][0] == "[루미 1.0 값]" and any("40% 초과" in line for line in rule["조건"])
    cards = {cid: fact for cid, fact in captured["sources"].items() if "기준 연결" in fact}
    assert cards and all(fact["기준 연결"] for fact in cards.values())
    if "F25-1" in cards:
        assert cards["F25-1"]["기준 연결"] == ["무늬의 공간 주파수 대역 참고"]   # 규칙 ID 없이(K-4 보완)
    if "W05-2" in cards:
        assert cards["W05-2"]["기준 연결"] == ["규칙 배경 참고(기준값의 근거 아님)"]


# --- 키 없음·일일 한도·답변 시간 초과 → 근거 답변과 사유 -----------------------------------------------------------

async def test_no_key_answers_from_evidence_with_the_reason(tmp_path, video, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    pipeline = make(tmp_path, video)
    try:
        assert pipeline.configuration_message == KEY_MISSING
        answer = await answer_question(qa_module.chat_backend(pipeline, NO_GENERATOR), "적색 플래시 기준이 뭐야?")
        assert answer["mode"] == "retrieved" and answer["sources"] and answer["generation_error"] == KEY_MISSING
    finally:
        await pipeline.close()


async def test_daily_limit_falls_back_with_the_reason(tmp_path, video, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("LUMI_HAZARD_CHAT_DAILY_REQUESTS", "4")
    fake = FakeOpenAI()
    pipeline = make(tmp_path, video, fake)
    try:
        job_id, result = await finish(pipeline, video)     # 장면 설명 2 + 자막 문장 2 = 한도 4회
        assert pipeline.capabilities()["daily_requests_used"] == 4
        answer = await answer_pipeline_video_question(pipeline, NO_GENERATOR, "위험 구간이 몇 개야?", job_id)
        assert answer["mode"] == "fallback" and "한도(4회)" in answer["generation_error"]
        assert f"위험 구간 {len(result.segments)}개" in answer["text"] and fake.bodies("chat_answer") == []
    finally:
        await pipeline.close()


async def test_answer_generation_timeout_falls_back_with_the_reason(monkeypatch):
    class SlowGenerator:
        async def generate_chat(self, context):
            await asyncio.sleep(30)

    service = SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=SlowGenerator()),
                              configuration_message=None, _consume_request=lambda: None)
    monkeypatch.setattr(chat_module, "ANSWER_SECONDS", 0.05)
    answer = await answer_scene_question(service, "이 구간은 왜 위험해?", _event=FLASH_EVENT,
                                         _observations=["판정 · 루미 1.1 규칙 엔진(LUMI)이(가) 휘도 플래시(으)로 판정."])
    assert answer["mode"] == "fallback" and "시간이 초과" in answer["generation_error"]
    assert "휘도 플래시" in answer["text"] and answer["sources"]       # 검색한 근거로 정리한 답


def test_skip_subtitle_line_separates_scene_and_reason_sentences():
    """백로그 4: 챗봇 검출 기록의 건너뛰기 자막 줄은 장면 문장과 이유 문장 사이를 마침표로 나눈다."""
    from core.explanation.qa import two_sentences

    reason = "명암 7쌍으로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."
    assert two_sentences("앞 장면의 가수가 무대에서 노래함", reason) == f"앞 장면의 가수가 무대에서 노래함. {reason}"
    assert two_sentences("조명이 번쩍였어요. ", reason) == f"조명이 번쩍였어요. {reason}"
    assert two_sentences("정말요?", reason) == f"정말요? {reason}"
