"""V2.5 M8: the player's chatbot asks the root MCP server (`ask_hazard_question`) over the M3 pipeline connection.

The MCP server is a fake (no OpenAI, no root server): it records the arguments and answers in the root's shape.
Checked here (spec 05 §1·§4, 03 §0, A01):
- the playback position becomes this job's `segment_id` with its `pipeline_job_id`; outside a segment, or without a
  finished pipeline, the question is a hazard-type question without ids;
- a whole-video question (A01) passes `pipeline_job_id` only; nothing is called safe;
- LUMI 1.0 and 1.1 answers stay apart: a reply about another engine or pipeline job is not shown;
- sources, "확인하기 어려운 항목" and the fallback reason reach the player as the root wrote them;
- MCP off, unreachable, slow, failing or over its daily limit: only the chatbot says so, the rest keeps working.
"""
import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.web_player.backend import hazard_chat, integrations, pipeline_adapter
from apps.web_player.backend.contracts import B2_HAZARD_TYPES, B2_ID, HAZARD_TYPES, LUMI11_ID, LUMI12_ID
from apps.web_player.backend.hazard_display import explain_name
from apps.web_player.backend.korean import final_sound, josa
from apps.web_player.backend.main import create_app
from test_pipeline_adapter import (
    LUMI10, LUMI11, PIPELINE_JOB, PIPELINE_JOBS, REASON, SCENE, SEGMENTS, FakeMcp, analyse, connect, environment,
    lumi_run, pipeline_record, segment_id, settled, upload, wait,
)

URL = "/api/hazard-chat"
LUMI10_JOB = PIPELINE_JOBS["lumi-1.0"]
NOT_SAFE = hazard_chat.NOT_SAFE
SOURCES = [{"title": "R1 · 휘도 플래시 구현 기준", "url": "https://www.itu.int/rec/R-REC-BT.1702"},
           {"title": "C01 · 휘도 플래시 근거 카드", "url": "config/cards/C01.md"},
           {"title": "가이드 PDF · 2.1절 · PDF 3쪽", "url": "javascript:alert(1)"},
           {"url": "https://example.com/no-title"}]
SHOWN_SOURCES = [{"title": "R1 · 휘도 플래시 구현 기준", "url": "https://www.itu.int/rec/R-REC-BT.1702"},
                 {"title": "C01 · 휘도 플래시 근거 카드", "url": None},
                 {"title": "가이드 PDF · 2.1절 · PDF 3쪽", "url": None}]
UNAVAILABLE = [{"item": "앞뒤 장면", "reason": "질문 시간 안에 계산하지 못했습니다(시간 초과)."}]
LIMIT = "오늘 사용할 수 있는 OpenAI 요청 한도(30회)를 모두 썼습니다."


def label(name):
    return "루미 " + name.split("-", 1)[1]


class ChatMcp(FakeMcp):
    """FakeMcp that also answers `ask_hazard_question` the way the root MCP server shapes its answers."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.answer = None      # function(arguments) -> reply (or raises): one scripted answer
        self.timeouts = []

    def questions(self):
        return [arguments for name, arguments in self.calls if name == "ask_hazard_question"]

    async def call(self, name, arguments, timeout=30.0):
        if name != "ask_hazard_question":
            return await super().call(name, arguments, timeout)
        self.calls.append((name, arguments))
        self.timeouts.append(timeout)
        if self.down:
            raise httpx.ConnectError("MCP 서버가 꺼져 있음")
        if self.silent:
            await asyncio.sleep(3600)
        return (self.answer or self.root_answer)(arguments)

    def root_answer(self, arguments):
        job_id = arguments.get("pipeline_job_id")
        records = self.records.get(job_id, [])
        common = {"mode": "retrieved", "evidence_paths": [], "agent_steps": [], "generation_error": None,
                  "unavailable": []}
        if "segment_id" in arguments:
            record = next(item for item in records if item["segment"]["segment_id"] == arguments["segment_id"])
            segment = record["segment"]
            engine = {**segment["model"], "label": label(segment["model"]["name"])}
            return {**common, "topic": segment["hazard_type"], "sources": SOURCES, "unavailable": UNAVAILABLE,
                    "agent_steps": [{"action": "pipeline_evidence", "step": "adjacent", "status": "failed"}],
                    "text": f"{segment['start_ms'] / 1000:g}–{segment['end_ms'] / 1000:g}초 · {segment['hazard_type']}\n"
                            f"판정 · {engine['label']} 규칙 엔진(LUMI)({engine['name']}@{engine['version']})",
                    "pipeline": {"scope": "segment", "job_id": job_id, "segment_id": segment["segment_id"],
                                 "hazard_type": segment["hazard_type"], "source": "vendor", "engine": engine}}
        if job_id is not None:
            engines = list({item["segment"]["model"]["name"]: {**item["segment"]["model"],
                                                               "label": label(item["segment"]["model"]["name"])}
                            for item in records}.values())
            return {**common, "topic": None, "sources": SOURCES[:1],
                    "text": f"영상 전체\n검사 결과 · 위험 구간 {len(records)}개\n검출되지 않았다고 해서 안전이 보장되지는 않아요.",
                    "pipeline": {"scope": "video", "job_id": job_id, "segment_count": len(records),
                                 "engines": engines}}
        types = arguments.get("hazard_types") or []
        if not types:
            return {**common, "mode": "clarify", "topic": None, "sources": [], "text": "어떤 위험 유형이 궁금한가요?"}
        return {**common, "topic": types[0], "sources": SOURCES[:1], "text": " / ".join(types) + " 설명"}


@contextmanager
def finished(environment, tmp_path, fake, *models):
    """A web app whose LUMI analyses (one per model, same video) finished with their explanation pipelines."""
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        jobs = {}
        for model_id in models:
            _, job_id = analyse(client, model_id, video)
            done = wait(client, job_id, settled)
            assert done["pipeline_status"] == "completed", done
            jobs[model_id] = done
        yield client, video, jobs


def ask(client, question, **body):
    response = client.post(URL, json={"question": question, **body})
    assert response.status_code == 200, response.text
    return response.json()


# --- A01: segment, whole video, outside a segment ------------------------------------------------------------------

def test_a01_position_becomes_this_jobs_segment_and_video_questions_count_its_segments(environment, tmp_path):
    fake = ChatMcp()
    with finished(environment, tmp_path, fake, LUMI11) as (client, video, jobs):
        job = jobs[LUMI11]
        assert job["result"]["danger_segments"][0]["segment_id"] == segment_id()
        base = {"video_id": video["id"], "model_id": LUMI11, "analysis_job_id": job["id"]}
        marker = "원본 0.03–0.10초에서 ‘휘도 플래시’ 판정이 나온 이유는 무엇인가요? 검출 근거를 알려주세요."
        inside = ask(client, marker, **base, at_seconds=0.05, view="original", previous_topic="적색 플래시")
        whole = ask(client, "이 영상 안전해? 위험 구간이 몇 개야?", **base)
        whole_at = ask(client, "이 영상 전체에서 위험 구간이 몇 개야?", **base, at_seconds=0.05)
        outside = ask(client, "여기는 왜 위험해?", **base, at_seconds=1.5)
        general = ask(client, "적색 플래시 기준이 뭐야?", **base)

    first, second, third, fourth, fifth = fake.questions()
    # Inside a described segment: this job's pipeline job and the segment's id (never the position itself).
    assert first == {"question": marker, "previous_topic": "적색 플래시", "pipeline_job_id": PIPELINE_JOB,
                     "segment_id": segment_id()}
    assert inside["scope"] == "segment" and inside["engine"] == "루미 1.1" and inside["error"] is None
    assert inside["segment"] == {"segment_id": segment_id(), "start": SEGMENTS[0]["start"], "end": SEGMENTS[0]["end"],
                                 "risk": "휘도 플래시"}
    assert "루미 1.1 규칙 엔진(LUMI)(lumi-1.1@" in inside["text"] and inside["topic"] == "휘도 플래시"
    # Sources are shown with their titles; only web addresses become links.
    assert inside["sources"] == SHOWN_SOURCES
    assert inside["unavailable"] == UNAVAILABLE and inside["generation_error"] is None
    assert inside["agent_steps"] == [{"action": "pipeline_evidence", "step": "adjacent", "status": "failed"}]
    assert inside["notices"] == [] and inside["mode"] == "retrieved"
    shown = {"job_id": job["id"], "analysis_mode": "detect", "label": "원본 검사 결과"}
    assert inside["result"] == whole["result"] == outside["result"] == shown and general["result"] is None
    # A01: the whole video is the pipeline job only; the root counts the real segment records.
    assert second == {"question": "이 영상 안전해? 위험 구간이 몇 개야?", "pipeline_job_id": PIPELINE_JOB}
    assert third == {"question": "이 영상 전체에서 위험 구간이 몇 개야?", "pipeline_job_id": PIPELINE_JOB}
    for answer in (whole, whole_at):
        assert answer["scope"] == "video" and answer["segment"] is None and answer["engine"] == "루미 1.1"
        assert "위험 구간 1개" in answer["text"] and "안전이 보장되지는 않" in answer["text"]
    # Outside every segment: a type question without ids, and the player says that this is not "safe".
    assert fourth == {"question": "여기는 왜 위험해?"}
    assert outside["scope"] == "type" and outside["segment"] is None and outside["error"] is None
    assert outside["notices"] == [f"1.5초 위치에는 루미 1.1이 검출한 위험 구간이 없어요. {NOT_SAFE}"]
    # A question without a position is a type question.
    assert fifth == {"question": "적색 플래시 기준이 뭐야?"} and general["scope"] == "type" and general["notices"] == []


# --- LUMI 1.0 / 1.1 -----------------------------------------------------------------------------------------------

def test_lumi_10_and_11_answers_never_mix(environment, tmp_path):
    fake = ChatMcp(records={PIPELINE_JOB: [pipeline_record()], LUMI10_JOB: [pipeline_record(engine="lumi-1.0")]})
    question = "이 장면은 왜 위험해?"
    with finished(environment, tmp_path, fake, LUMI10, LUMI11) as (client, video, jobs):
        def at(model_id, **extra):
            return ask(client, extra.pop("question", question), video_id=video["id"], model_id=model_id,
                       analysis_job_id=jobs[model_id]["id"], at_seconds=0.05, **extra)

        assert jobs[LUMI10]["result"]["pipeline_engine"] == "lumi-1.0"
        answer10, answer11 = at(LUMI10), at(LUMI11)
        latest10 = ask(client, question, video_id=video["id"], model_id=LUMI10, at_seconds=0.05)
        unchecked = at(LUMI10, question="동적 공간 패턴도 있어?")

        # A reply about the other engine, another pipeline job, or a mix of engines is never shown.
        def other_engine(arguments):
            reply = fake.root_answer(arguments)
            reply["pipeline"]["engine"] = {"name": "lumi-1.1", "version": "34631c2836f5", "label": "루미 1.1"}
            return reply

        def other_job(arguments):
            reply = fake.root_answer(arguments)
            reply["pipeline"]["job_id"] = "c" * 64
            return reply

        def mixed_video(arguments):
            reply = fake.root_answer(arguments)
            reply["pipeline"]["engines"].append({"name": "lumi-1.0", "version": "34631c2836f5", "label": "루미 1.0"})
            return reply

        fake.answer = other_engine
        wrong_engine = at(LUMI10)
        fake.answer = other_job
        wrong_job = at(LUMI11)
        fake.answer = mixed_video
        wrong_video = at(LUMI11, question="이 영상 위험 구간 몇 개야?")

    asked = fake.questions()
    assert [item["pipeline_job_id"] for item in asked[:3]] == [LUMI10_JOB, PIPELINE_JOB, LUMI10_JOB]
    assert answer10["engine"] == latest10["engine"] == "루미 1.0" and "루미 1.0 규칙 엔진" in answer10["text"]
    # Without the shown result the chatbot does not pick one itself (2026-12-08): the root is not asked.
    assert latest10["scope"] == "no_result" and latest10["text"] == hazard_chat.NO_RESULT
    assert answer11["engine"] == "루미 1.1" and "루미 1.1 규칙 엔진" in answer11["text"]
    assert "루미 1.1" not in json.dumps(answer10, ensure_ascii=False)
    assert "루미 1.0" not in json.dumps(answer11, ensure_ascii=False)
    # V02: LUMI 1.0 never checks 동적 공간 패턴, so "not in this result" is not "not there". The notice uses the
    # shown name (root config/hazard_display.json).
    assert unchecked["notices"] == ["루미 1.0은 공간 패턴(움직이는 무늬)을 검사하지 않아요. 이 결과에 없다고 해서 그 위험이 "
                                    "없다는 뜻은 아니에요."]
    for dropped in (wrong_engine, wrong_job, wrong_video):
        assert dropped["mode"] == "error" and dropped["error"]["code"] == "mismatch"
        assert "규칙 엔진" not in dropped["text"] and "위험 구간 1개" not in dropped["text"]
        assert dropped["sources"] == [] and dropped["segment"] is None


# --- positions without a described segment ------------------------------------------------------------------------

def stored_job(store, video_id, *, model_id=LUMI11, pipeline_status="completed", segments=None, processed=(),
               engine=None, job_id="saved", analysis_mode="detect"):
    segments = segments if segments is not None else [{"start": 2, "end": 3, "risk": "휘도 플래시",
                                                       "segment_id": segment_id(1)}]
    store.put("jobs", {
        "id": job_id, "video_id": video_id, "model_id": model_id, "kind": "analysis", "status": "completed",
        "analysis_mode": analysis_mode, "pipeline_status": pipeline_status, "pipeline_job_id": PIPELINE_JOB,
        "result": {"danger_segments": segments, "processed_danger_segments": list(processed),
                   "pipeline_job_id": PIPELINE_JOB, "pipeline_engine": engine or ("lumi-1.1" if model_id == LUMI11
                                                                                  else "lumi-1.0")},
    })


def test_undescribed_positions_ask_about_the_segment_types(environment, tmp_path):
    fake = ChatMcp(records={PIPELINE_JOB: [pipeline_record(2000, 3000, index=1),
                                           pipeline_record(2500, 4000, "적색 플래시", index=2)]})
    connect(environment, fake)
    with TestClient(create_app(tmp_path)) as client:
        store = client.app.state.store
        video = upload(client)
        base = {"video_id": video["id"], "model_id": LUMI11, "analysis_job_id": "saved"}
        two = [{"start": 2, "end": 3, "risk": "휘도 플래시", "segment_id": segment_id(1)},
               {"start": 2.5, "end": 4, "risk": "적색 플래시", "segment_id": segment_id(2)}]
        stored_job(store, video["id"], pipeline_status="failed", segments=two)
        failed = ask(client, "이 장면은 왜 위험해?", **base, at_seconds=2.6)
        failed_video = ask(client, "이 영상 위험 구간 몇 개야?", **base)
        stored_job(store, video["id"], pipeline_status="running")
        running = ask(client, "이 장면은 왜 위험해?", **base, at_seconds=2.5)
        stored_job(store, video["id"], engine="lumi-1.0")  # a pipeline result of another engine is not used
        other_engine = ask(client, "이 장면은 왜 위험해?", **base, at_seconds=2.5)
        stored_job(store, video["id"], segments=two,
                   processed=[{"start": 5, "end": 6, "risk": "적색 플래시"}])
        overlap = ask(client, "적색 플래시가 왜 나왔어?", **base, at_seconds=2.6)
        shortest = ask(client, "왜 위험해?", **base, at_seconds=2.6, view="compare")
        residual = ask(client, "왜 위험해?", **base, at_seconds=5.5, view="result")
        residual_original = ask(client, "왜 위험해?", **base, at_seconds=5.5, view="original")
        stored_job(store, video["id"], segments=[])
        empty_video = ask(client, "이 영상 봐도 돼?", **base)
        store.put("jobs", {"id": "other-model", "video_id": video["id"], "model_id": "custom-model",
                           "kind": "analysis", "status": "completed", "result": {"danger_segments": two}})
        experimental = ask(client, "이 장면은 왜 위험해?", video_id=video["id"], model_id="custom-model",
                           at_seconds=2.6)

    asked = fake.questions()
    assert asked[0] == {"question": "이 장면은 왜 위험해?", "hazard_types": ["휘도 플래시", "적색 플래시"]}
    assert failed["scope"] == "type" and failed["notices"] == [
        "2.6초 위치는 루미 1.1이 검출한 휘도 플래시, 적색 플래시 구간이에요. 장면 설명을 준비하지 못해 위험 유형 설명으로 답했어요."]
    assert asked[1] == {"question": "이 영상 위험 구간 몇 개야?", "hazard_types": ["휘도 플래시", "적색 플래시"]}
    assert failed_video["notices"] == ["루미 1.1 검사 결과 위험 구간은 2개(휘도 플래시 1개, 적색 플래시 1개)예요. "
                                       "장면 설명을 준비하지 못해 위험 유형 설명으로 답했어요."]
    assert "아직 준비하고 있어" in running["notices"][0] and "segment_id" not in asked[2]
    assert other_engine["scope"] == "type" and "segment_id" not in asked[3]
    # Overlapping described segments: the one the question names, else the shortest; the other type is mentioned.
    assert asked[4]["segment_id"] == segment_id(2) and overlap["segment"]["risk"] == "적색 플래시"
    assert overlap["notices"] == ["이 위치에는 휘도 플래시 구간도 겹쳐 있어요. 적색 플래시 구간 기준으로 답했어요. "
                                  "다른 유형은 유형 이름을 넣어 다시 물어보세요."]
    assert asked[5]["segment_id"] == segment_id(1) and shortest["segment"]["risk"] == "휘도 플래시"
    assert shortest["notices"][0].startswith("보정본 화면에서 물었지만")
    assert shortest["notices"][1].startswith("이 위치에는 적색 플래시 구간도 겹쳐 있어요. 휘도 플래시 구간 기준으로")
    # A risk left only in the corrected video is not called "no segment".
    assert asked[6] == {"question": "왜 위험해?", "hazard_types": ["적색 플래시"]}
    assert residual["notices"] == ["5.5초 위치는 보정본에 적색 플래시 위험이 남은 구간이에요. 원본 검사에는 이 위치의 "
                                   "구간 기록이 없어 위험 유형 설명으로 답했어요."]
    assert residual_original["notices"] == [f"5.5초 위치에는 루미 1.1이 검출한 위험 구간이 없어요. {NOT_SAFE}"]
    assert asked[8] == {"question": "이 영상 봐도 돼?", "pipeline_job_id": PIPELINE_JOB}
    assert empty_video["scope"] == "video" and empty_video["result"]["label"] == "원본 검사 결과"
    # Experimental models are not LUMI verdicts (V05): a question about their result is not sent to the root.
    assert len(asked) == 9 and experimental["scope"] == "no_result" and experimental["engine"] is None
    assert experimental["text"] == hazard_chat.NO_RESULT
    assert experimental["notices"] == ["이 모델의 결과는 LUMI 판정이 아니라서 챗봇이 쓰지 않아요. 루미 1.0 또는 1.1 결과를 열어 주세요."]


def eight_segments():
    return [{"start": 2 * index, "end": 2 * index + 1, "risk": "휘도 플래시", "segment_id": segment_id(index)}
            for index in range(1, 9)]


def test_rehearsal_range_mismatch_never_turns_a_video_question_into_a_type_answer(environment, tmp_path):
    # 2026-12-08 rehearsal: 포켓몬.mp4 had one 루미 1.0 보정 검증 result (8 segments, pipeline done) while the screen
    # showed the other analysis range, and "현재 영상에서 검출된 위험" became a type explanation ("no hazard
    # detected"). "현재" made the whole-video question a scene question, and the type answer had no records.
    records = [pipeline_record(2000 * index, 2000 * index + 1000, index=index, engine="lumi-1.0")
               for index in range(1, 9)]
    fake = ChatMcp(records={PIPELINE_JOB: records})
    connect(environment, fake)
    question = "현재 영상에서 검출된 위험"
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        stored_job(client.app.state.store, video["id"], model_id=LUMI10, segments=eight_segments(),
                   engine="lumi-1.0", analysis_mode="verify", job_id="pokemon")
        base = {"video_id": video["id"], "model_id": LUMI10}
        # The screen shows no result (its analysis range differs): app.js sends analysis_job_id null.
        unselected = ask(client, question, **base, analysis_job_id=None)
        scene_unselected = ask(client, "이 장면은 왜 위험해?", **base, analysis_job_id=None, at_seconds=2.5)
        assert fake.questions() == []                          # neither the root nor any LLM is asked
        # The result is opened from 처리 내역 ('보기'): the same question counts this result's real segments.
        selected = ask(client, question, **base, analysis_job_id="pokemon")

    for answer in (unselected, scene_unselected):
        assert answer["scope"] == "no_result" and answer["mode"] == "clarify" and answer["error"] is None
        assert answer["text"] == hazard_chat.NO_RESULT and answer["engine"] == "루미 1.0" and answer["result"] is None
        assert answer["notices"] == ["이 영상에는 루미 1.0 보정 검증 결과(위험 구간 8개)가 있어요. "
                                     "처리 내역에서 그 결과의 '보기'를 누르면 그 결과로 답해요."]
        assert answer["sources"] == [] and "검출되지 않" not in answer["text"]
    assert fake.questions() == [{"question": question, "pipeline_job_id": PIPELINE_JOB}]
    assert selected["scope"] == "video" and selected["engine"] == "루미 1.0" and "위험 구간 8개" in selected["text"]
    assert selected["result"] == {"job_id": "pokemon", "analysis_mode": "verify", "label": "보정 검증 결과"}


def test_video_questions_without_a_result_are_answered_without_the_root(environment, tmp_path):
    fake = ChatMcp()
    connect(environment, fake)
    video_questions = ("현재 영상에서 검출된 위험", "검출된 위험 알려줘", "위험 구간 몇 개야?", "이 영상 봐도 돼?",
                       "지금 이 영상에 뭐가 나왔어?")
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        base = {"video_id": video["id"], "model_id": LUMI11, "analysis_job_id": None}
        unanalysed = [ask(client, question, **base) for question in video_questions]
        at_position = ask(client, "왜 위험해?", **base, at_seconds=1.0)
        stale = ask(client, "이 영상 위험 구간 몇 개야?", **{**base, "analysis_job_id": "deleted-job"})
        no_video = ask(client, "현재 영상에서 검출된 위험")
        # A question about a hazard type still gets a type explanation.
        typed = ask(client, "휘도 플래시는 어떻게 검출해?", **base)
        typed_alone = ask(client, "몇 번 깜빡이면 위험해?")

    for answer in (*unanalysed, at_position, stale):
        assert answer["scope"] == "no_result" and answer["text"] == hazard_chat.NO_RESULT
        assert answer["notices"] == ["이 영상은 아직 루미 1.1로 분석을 마치지 않았어요."]
    assert no_video["scope"] == "no_result" and no_video["engine"] is None
    assert no_video["notices"] == ["열린 영상이 없어요. 영상을 열고 분석 결과를 연 뒤 물어봐 주세요."]
    assert typed["scope"] == typed_alone["scope"] == "type"
    assert fake.questions() == [{"question": "휘도 플래시는 어떻게 검출해?"}, {"question": "몇 번 깜빡이면 위험해?"}]


def test_video_and_scene_words_are_told_apart():
    for question in ("현재 영상에서 검출된 위험", "지금 이 영상에 위험 구간이 몇 개야?", "이 영상 안전해?", "영상 전체 요약해줘"):
        assert hazard_chat.is_video_question(question) and hazard_chat.refers_to_video(question), question
    for question in ("이 장면은 왜 위험해?", "현재 구간 기준은?", "여기 왜 위험해?", "검출된 위험 알려줘", "위험 구간 알려줘"):
        assert not hazard_chat.is_video_question(question) and hazard_chat.refers_to_video(question), question
    for question in ("적색 플래시 기준이 뭐야?", "휘도 플래시는 어떻게 검출해?", "몇 번 깜빡이면 위험해?", "공간 패턴이 뭐야?"):
        assert not hazard_chat.refers_to_video(question), question


def test_analysed_video_without_segments_is_not_called_safe(environment, tmp_path):
    fake = ChatMcp()
    connect(environment, fake)
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        stored_job(client.app.state.store, video["id"], pipeline_status="failed", segments=[])
        answer = ask(client, "이 영상 안전해?", video_id=video["id"], model_id=LUMI11, analysis_job_id="saved")
    assert fake.questions() == [{"question": "이 영상 안전해?"}]
    assert answer["notices"] == [f"루미 1.1 검사 결과 위험 구간이 없어요. {NOT_SAFE}"]


# --- what the root reports is passed through, never invented --------------------------------------------------------

@pytest.mark.parametrize("reason", [LIMIT, "답변 생성 시간이 초과되었습니다(55초). 자동 재시도하지 않습니다.",
                                    "OpenAI API 키(OPENAI_API_KEY)를 루트 .env에 넣은 뒤 MCP 서버를 다시 시작하세요."])
def test_root_fallback_answers_keep_their_reason(environment, tmp_path, reason):
    fake = ChatMcp()

    def fallback(arguments):
        return {**fake.root_answer(arguments), "mode": "fallback", "generation_error": reason}

    fake.answer = fallback
    with finished(environment, tmp_path, fake, LUMI11) as (client, video, jobs):
        answer = ask(client, "이 장면은 왜 위험해?", video_id=video["id"], model_id=LUMI11, at_seconds=0.05,
                     analysis_job_id=jobs[LUMI11]["id"])
    assert answer["mode"] == "fallback" and answer["generation_error"] == reason and answer["error"] is None
    assert answer["sources"] == SHOWN_SOURCES and answer["unavailable"] == UNAVAILABLE


# --- failures stay in the chatbot -----------------------------------------------------------------------------------

def other_parts_work(client, video, job):
    """Playback, skipping (the saved caption) and the job list do not depend on the chatbot."""
    assert client.get(video["url"]).content == b"test-video"
    skip = client.post(f"/api/jobs/{job['id']}/skip-scene", json={"view": "original", "start": SEGMENTS[0]["start"],
                                                                  "end": SEGMENTS[0]["end"]})
    assert skip.json() == {"status": "ready", "scene": SCENE, "reason": REASON, "low_info": False}
    assert job["id"] in [item["id"] for item in client.get("/api/jobs").json()]


def test_mcp_failures_answer_only_in_the_chat(environment, tmp_path, monkeypatch):
    fake = ChatMcp()

    def raises(error):
        def answer(arguments):
            raise error
        return answer

    scripted = {
        "timeout": raises(pipeline_adapter.NoResponse(pipeline_adapter.NO_RESPONSE)),
        "server_error": raises(pipeline_adapter.PipelineError("질문은 1~600자로 입력하세요.")),
        "bad_reply": lambda arguments: {"text": "  ", "mode": "generated"},
        "crash": raises(RuntimeError("예상하지 못한 오류")),
    }
    with finished(environment, tmp_path, fake, LUMI11) as (client, video, jobs):
        job = jobs[LUMI11]
        body = {"video_id": video["id"], "model_id": LUMI11, "at_seconds": 0.05, "analysis_job_id": job["id"]}
        fake.down = True
        down = ask(client, "이 장면은 왜 위험해?", **body)
        other_parts_work(client, video, job)
        fake.down = False
        answers = {}
        for name, answer in scripted.items():
            fake.answer = answer
            answers[name] = ask(client, "이 장면은 왜 위험해?", **body)
        fake.answer = None
        recovered = ask(client, "이 장면은 왜 위험해?", **body)
        # The whole request is limited (120 seconds; shortened here): a silent server ends as a timeout answer.
        monkeypatch.setattr(hazard_chat, "CHAT_SECONDS", 1)
        fake.silent = True
        started = time.monotonic()
        silent = ask(client, "이 장면은 왜 위험해?", **body)
        elapsed = time.monotonic() - started
        fake.silent = False
        other_parts_work(client, video, job)

    assert down["mode"] == "error" and down["error"]["code"] == "unreachable"
    assert down["text"].endswith(hazard_chat.KEEP_WORKING) and down["sources"] == []
    assert answers["timeout"]["error"]["code"] == "timeout" and "120초" in answers["timeout"]["text"]
    assert answers["server_error"]["error"] == {"code": "server_error",
                                                "message": "챗봇이 답하지 못했어요: 질문은 1~600자로 입력하세요."}
    assert answers["bad_reply"]["error"]["code"] == "server_error"
    assert answers["crash"]["error"] == {"code": "server_error", "message": "챗봇이 답하지 못했어요."}
    assert all(answer["text"].endswith(hazard_chat.KEEP_WORKING) for answer in answers.values())
    assert recovered["error"] is None and recovered["scope"] == "segment"
    assert silent["error"]["code"] == "timeout" and elapsed < 10
    # The MCP call itself is given 10 seconds less than the whole request (120 → 110; never below 1 second).
    assert fake.timeouts[0] == 110 and fake.timeouts[-1] == 1


def test_chat_without_a_root_connection_says_so(environment, tmp_path):
    with TestClient(create_app(tmp_path / "off")) as client:          # LUMI_PIPELINE_MCP_URL is not set
        assert client.get("/api/config").json()["hazard_chat_configured"] is False
        off = ask(client, "적색 플래시가 뭐야?")
    assert off["error"]["code"] == "not_connected" and "LUMI_PIPELINE_MCP_URL" in off["text"]
    environment.setenv("LUMI_PIPELINE_MCP_URL", "http://192.168.0.10:8000/mcp")   # not this PC: never called
    with TestClient(create_app(tmp_path / "remote")) as client:
        assert client.get("/api/config").json()["hazard_chat_configured"] is True
        remote = ask(client, "적색 플래시가 뭐야?")
    assert remote["error"]["code"] == "not_connected" and "같은 PC" in remote["text"]


def test_question_limits(environment, tmp_path):
    fake = ChatMcp()
    connect(environment, fake)
    with TestClient(create_app(tmp_path)) as client:
        video = upload(client)
        assert ask(client, "가" * 600)["error"] is None
        for body in ({"question": "가" * 601}, {"question": ""}, {"question": "   "},
                     {"question": "왜?", "at_seconds": 1}, {"question": "왜?", "video_id": video["id"], "at_seconds": -1},
                     {"question": "왜?", "video_id": video["id"], "view": "side"}):
            assert client.post(URL, json=body).status_code == 422, body
        assert client.post(URL, json={"question": "왜?", "video_id": "missing"}).status_code == 404
    assert len(fake.questions()) == 1


def test_the_web_never_calls_openai_or_the_old_mcp():
    """보안 규칙: OpenAI 키는 루트 .env에만 있고, 웹은 OpenAI·옛 위험 자막 MCP를 직접 부르지 않는다(루트 MCP만 거친다).

    릴리스 구조: 웹 서버 코드는 apps/web_player/backend. 옛 검사 대상이던 개발용 묶음 스크립트(tools/package_project.py)는
    삭제됐으므로, 대신 웹 앱의 다른 코드(subtitle_mcp, colab, 화면 JS)까지 같은 규칙으로 본다.
    """
    root = Path(__file__).resolve().parents[1]   # apps/web_player
    assert not hasattr(integrations, "hazard_chat")
    paths = [*(root / "backend").rglob("*.py"), *(root / "subtitle_mcp").rglob("*.py"), *(root / "colab").rglob("*.py"),
             *(root / "web").glob("*.js")]
    assert len(paths) > 20 and root / "backend" / "hazard_chat.py" in paths
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for word in ("api.openai.com", "OPENAI_API_KEY", "import openai", "hazard_mcp", "hazard_rag",
                     "LUMI_PDF_RAG_DIR"):
            assert word not in text, (path.name, word)


# --- 조사(K-4 보완): "루미 1.0은(는)" 대신 받침에 맞는 조사 하나 -------------------------------------------------

@pytest.mark.parametrize("model_id, topic, subject, by", [
    (B2_ID, "루미 1.0은", "루미 1.0이", "루미 1.0으로"),
    (LUMI11_ID, "루미 1.1은", "루미 1.1이", "루미 1.1로"),
    (LUMI12_ID, "루미 1.2는", "루미 1.2가", "루미 1.2로"),
])
def test_engine_names_take_one_particle(model_id, topic, subject, by):
    name = hazard_chat.engine_label(model_id)
    assert (josa(name, "은/는"), josa(name, "이/가"), josa(name, "으로/로")) == (topic, subject, by)


def test_lumi12_scene_notice_uses_one_particle():
    assert hazard_chat.missing_explanation({"model_id": LUMI12_ID}) == "루미 1.2는 장면 설명을 아직 지원하지 않아"


def test_display_names_keep_the_final_sound_of_engine_names():
    """안내 문구는 엔진 유형 이름에 조사를 붙인 뒤 표시 이름으로 바꾼다. 바꾼 뒤에도 같은 조사가 맞아야 한다."""
    for model_id in (B2_ID, LUMI11_ID, LUMI12_ID):
        for name in B2_HAZARD_TYPES.get(model_id) or HAZARD_TYPES:
            shown = explain_name(name, model_id)
            assert final_sound(name) == final_sound(shown), (model_id, name, shown)
