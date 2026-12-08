"""V2.5 M8 (spec 05 §4.1, 03 §0, A01): the player's chatbot asks the root MCP server, never OpenAI itself.

The web decides what a question is about and passes the matching ids to the root `ask_hazard_question`:

- segment: the playback position is inside a danger segment of this job that the explanation pipeline described
  → `pipeline_job_id` + `segment_id`. The position is original time in every view (the corrected video keeps the
  original timeline, spec 03 §0).
- video: a question about the whole video ("이 영상", "몇 개", "전체") of a job whose pipeline finished
  → `pipeline_job_id` only; the root counts the real segment records.
- type: everything else (no segment at the position, no pipeline, nothing analysed) → a hazard-type explanation,
  with the segment's types as `hazard_types` when the position is inside an undescribed segment.

The answer is always about this job's own engine (루미 1.0 or 1.1): a reply about another engine or another
pipeline job is not shown. A position without a detected segment is never called safe. When the root MCP server is
off or slow, only the chatbot says so (`mode: "error"`); playback, skipping and captions do not depend on it.
"""
from dataclasses import dataclass, field
import logging
import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from server.contracts import B2_ENGINE_NAMES, B2_HAZARD_TYPES, B2_MODELS, HAZARD_TYPES, PIPELINE_MODELS, DangerSegment
from server.hazard_display import display_types, grouped_types, user_text
from server.pipeline_adapter import NoResponse, PipelineError, unreachable

QUESTION_MAX = 600       # the root keeps the same limit
CHAT_SECONDS = 120       # whole request; the root itself stops answer generation after 55 seconds
VIDEO_TERMS = ("영상", "전체", "몇 개", "몇개", "모두", "모든", "총 ")
SCENE_TERMS = ("이 장면", "이장면", "이 구간", "이구간", "여기", "지금", "현재", "이 부분", "이부분")
KEEP_WORKING = "재생·건너뛰기·자막은 그대로 쓸 수 있어요."
NOT_SAFE = "검출되지 않았다고 해서 안전이 보장되지는 않아요."
MODES = ("generated", "fallback", "retrieved", "recorded", "clarify")
MAX_SOURCES = 20
MAX_ITEMS = 10
logger = logging.getLogger("lumi.chat")


class HazardQuestion(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=QUESTION_MAX)]
    video_id: str | None = Field(default=None, max_length=80)
    model_id: str | None = Field(default=None, max_length=80)
    analysis_job_id: str | None = Field(default=None, max_length=80)
    at_seconds: float | None = Field(default=None, ge=0, le=1e8, allow_inf_nan=False)
    view: Literal["original", "result", "compare"] = "original"
    previous_topic: str | None = Field(default=None, max_length=80)


@dataclass
class ChatPlan:
    scope: Literal["segment", "video", "type"]
    arguments: dict
    notices: list = field(default_factory=list)
    model_id: str | None = None        # the job's LUMI engine (web model id)
    segment: DangerSegment | None = None
    pipeline_job_id: str | None = None


def compact(text):
    return re.sub(r"\s+", "", text)


def named_types(question):
    """LUMI hazard types named in the question, in the contract's order."""
    text = compact(question)
    named = [name for name in HAZARD_TYPES if compact(name) in text]
    # A grouped shown name (공간 패턴, root config/hazard_display.json) names every engine type it stands for.
    for shown in display_types(HAZARD_TYPES):
        members = [name for name in grouped_types(shown) if name in HAZARD_TYPES]
        if len(members) > 1 and compact(shown) in text and not any(name in named for name in members):
            named += members
    return [name for name in HAZARD_TYPES if name in named]


def is_video_question(question):
    return any(term in question for term in VIDEO_TERMS) and not any(term in question for term in SCENE_TERMS)


def engine_label(model_id):
    return B2_MODELS[model_id]["name"] if model_id in B2_MODELS else None


def seconds(value):
    return f"{value:.2f}".rstrip("0").rstrip(".") + "초"


def saved_segments(job, key="danger_segments"):
    """The job's readable segments: `danger_segments` (original check) or `processed_danger_segments` (보정본)."""
    segments = []
    for value in ((job or {}).get("result") or {}).get(key) or []:
        try:
            segments.append(DangerSegment.model_validate(value))
        except ValidationError:
            continue
    return segments


def pipeline_job(job):
    """This job's finished pipeline job id, or None. Segment ids are only valid inside it (M4)."""
    result = job.get("result") or {}
    pipeline_job_id = job.get("pipeline_job_id")
    if (job.get("pipeline_status") == "completed" and isinstance(pipeline_job_id, str)
            and result.get("pipeline_job_id") == pipeline_job_id
            and result.get("pipeline_engine") == B2_ENGINE_NAMES.get(job.get("model_id"))):
        return pipeline_job_id
    return None


def missing_explanation(job):
    if job.get("model_id") not in PIPELINE_MODELS:  # LUMI 1.2: its result is shown, its scenes are not explained
        return f"{engine_label(job.get('model_id'))}은(는) 장면 설명을 아직 지원하지 않아"
    status = job.get("pipeline_status")
    if status in ("waiting", "queued", "running"):
        return "장면 설명을 아직 준비하고 있어"
    if status in ("failed", "cancelled"):
        return "장면 설명을 준비하지 못해"
    if status is None:
        return "장면 설명 파이프라인이 연결되지 않아"
    return "이 구간의 장면 설명 기록이 없어"


def unchecked_notice(question, model_id):
    """V02: a type the engine never checks is not "not detected"."""
    checked = B2_HAZARD_TYPES.get(model_id)
    if checked is None:
        return []
    return [f"{engine_label(model_id)}은(는) {name}을(를) 검사하지 않아요. 이 결과에 없다고 해서 그 위험이 없다는 "
            "뜻은 아니에요." for name in named_types(question) if name not in checked]


def type_counts(segments):
    counts = {}
    for segment in segments:
        counts[segment.risk] = counts.get(segment.risk, 0) + 1
    return ", ".join(f"{risk} {count}개" for risk, count in counts.items())


def lumi_types(risks):
    """The root accepts LUMI hazard type names only; None when no saved name is one (then nothing is sent)."""
    names = [name for name in dict.fromkeys(risks) if name in HAZARD_TYPES]
    return names or None


def choose_segment(segments, question):
    """One segment for the root: the one whose type the question names, else the shortest (spec 03 §0)."""
    named = set(named_types(question))
    preferred = [segment for segment in segments if segment.risk in named] or segments
    return min(preferred, key=lambda segment: (segment.end - segment.start, segment.start))


def plan_question(body, job):
    """What to ask the root MCP server, and the notices the player shows above the answer."""
    question = body.question
    base = {"question": question, "previous_topic": body.previous_topic}
    if job is None:
        notices = []
        if body.at_seconds is not None or (body.video_id and is_video_question(question)):
            notices.append("이 영상은 아직 이 모델로 분석을 마치지 않아 위험 유형 설명으로 답했어요.")
        return ChatPlan("type", base, notices)
    model_id = job["model_id"]
    engine = engine_label(model_id)
    notices = unchecked_notice(question, model_id)
    pipeline_job_id = pipeline_job(job)
    segments = saved_segments(job)
    plan = ChatPlan("type", base, notices, model_id=model_id, pipeline_job_id=pipeline_job_id)

    if is_video_question(question) or body.at_seconds is None:
        if not is_video_question(question):
            return plan
        if pipeline_job_id is not None:
            plan.scope, plan.arguments = "video", {**base, "pipeline_job_id": pipeline_job_id}
            return plan
        if segments:
            notices.insert(0, f"{engine} 검사 결과 위험 구간은 {len(segments)}개({type_counts(segments)})예요. "
                              f"{missing_explanation(job)} 위험 유형 설명으로 답했어요.")
            plan.arguments = {**base, "hazard_types": lumi_types(segment.risk for segment in segments)}
        else:
            notices.insert(0, f"{engine} 검사 결과 위험 구간이 없어요. {NOT_SAFE}")
        return plan

    at = body.at_seconds
    hits = [segment for segment in segments if segment.start <= at < segment.end]
    if body.view != "original" and hits:
        notices.append("보정본 화면에서 물었지만, 설명은 원본 검사에서 같은 시각에 검출한 구간 기준이에요.")
    if not hits:
        residual = ([segment for segment in saved_segments(job, "processed_danger_segments")
                     if segment.start <= at < segment.end] if body.view != "original" else [])
        if residual:  # a risk left in the corrected video where the original check has no segment
            risks = list(dict.fromkeys(segment.risk for segment in residual))
            notices.insert(0, f"{seconds(at)} 위치는 보정본에 {', '.join(risks)} 위험이 남은 구간이에요. 원본 검사에는 "
                              "이 위치의 구간 기록이 없어 위험 유형 설명으로 답했어요.")
            plan.arguments = {**base, "hazard_types": lumi_types(risks)}
            return plan
        notices.insert(0, f"{seconds(at)} 위치에는 {engine}이(가) 검출한 위험 구간이 없어요. {NOT_SAFE}")
        return plan
    explained = [segment for segment in hits if segment.segment_id] if pipeline_job_id else []
    if explained:
        chosen = choose_segment(explained, question)
        others = list(dict.fromkeys(segment.risk for segment in hits if segment.risk != chosen.risk))
        if others:
            notices.append(f"이 위치에는 {', '.join(others)} 구간도 겹쳐 있어요. {chosen.risk} 구간 기준으로 답했어요. "
                           "다른 유형은 유형 이름을 넣어 다시 물어보세요.")
        plan.scope, plan.segment = "segment", chosen
        plan.arguments = {**base, "pipeline_job_id": pipeline_job_id, "segment_id": chosen.segment_id}
        return plan
    risks = list(dict.fromkeys(segment.risk for segment in hits))
    notices.insert(0, f"{seconds(at)} 위치는 {engine}이(가) 검출한 {', '.join(risks)} 구간이에요. "
                      f"{missing_explanation(job)} 위험 유형 설명으로 답했어요.")
    plan.arguments = {**base, "hazard_types": lumi_types(risks)}
    return plan


def text_value(value, limit):
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def clean_sources(values):
    """Sources as the player shows them: a title always, a link only when it is a web address."""
    sources = []
    for value in values if isinstance(values, list) else []:
        if not isinstance(value, dict):
            continue
        title = text_value(value.get("title"), 300)
        if title is None:
            continue
        url = value.get("url") if isinstance(value.get("url"), str) else ""
        sources.append({"title": title, "url": url if re.match(r"https?://", url) else None})
    return sources[:MAX_SOURCES]


def clean_items(values):
    items = []
    for value in values if isinstance(values, list) else []:
        if isinstance(value, dict) and text_value(value.get("item"), 80) and text_value(value.get("reason"), 300):
            items.append({"item": text_value(value["item"], 80), "reason": text_value(value["reason"], 300)})
    return items[:MAX_ITEMS]


def matches_plan(reply, plan):
    """The root's answer is about this job's own engine and pipeline job; anything else is not shown."""
    if plan.scope == "type":
        return True
    info = reply.get("pipeline")
    expected = B2_ENGINE_NAMES.get(plan.model_id)
    if not isinstance(info, dict) or info.get("job_id") != plan.pipeline_job_id or info.get("scope") != plan.scope:
        return False
    if plan.scope == "segment":
        engine = info.get("engine")
        return (info.get("segment_id") == plan.segment.segment_id and isinstance(engine, dict)
                and engine.get("name") == expected)
    engines = info.get("engines")
    return isinstance(engines, list) and all(isinstance(item, dict) and item.get("name") == expected
                                             for item in engines)


def chat_response(reply, plan):
    """The web answer shape (docs/frontend_integration.md §3.6)."""
    segment = plan.segment
    model_id = plan.model_id
    sources = [{**source, "title": user_text(source["title"], model_id)} for source in clean_sources(reply.get("sources"))]
    unavailable = [{"item": user_text(item["item"], model_id), "reason": user_text(item["reason"], model_id)}
                   for item in clean_items(reply.get("unavailable"))]
    # Shown text uses the shown hazard names (교집합 -> 휘도 플래시 + 빠른 장면 전환); the segment id stays.
    return {
        "text": user_text(reply["text"].strip(), model_id),
        "mode": reply.get("mode") if reply.get("mode") in MODES else "retrieved",
        "scope": plan.scope,
        "topic": text_value(reply.get("topic"), 80),
        "engine": engine_label(plan.model_id),
        "segment": None if segment is None else {"segment_id": segment.segment_id, "start": segment.start,
                                                 "end": segment.end, "risk": user_text(segment.risk, model_id)},
        "notices": [user_text(notice, model_id) for notice in plan.notices],
        "sources": sources,
        "unavailable": unavailable,
        "generation_error": text_value(reply.get("generation_error"), 300),
        "agent_steps": [step for step in reply.get("agent_steps") or [] if isinstance(step, dict)][:MAX_ITEMS],
        "error": None,
    }


def error_response(code, message, plan=None):
    text = f"{message} {KEEP_WORKING}"
    return {"text": text, "mode": "error", "scope": plan.scope if plan else None, "topic": None,
            "engine": engine_label(plan.model_id) if plan else None, "segment": None,
            "notices": [user_text(notice, plan.model_id) for notice in plan.notices] if plan else [],
            "sources": [], "unavailable": [], "generation_error": None,
            "agent_steps": [], "error": {"code": code, "message": message}}


async def ask(client, plan, config_error=None):
    """Ask the root MCP server. Every failure becomes an `error` answer; nothing else in the player changes."""
    if client is None:
        message = ("챗봇은 루트 MCP 서버에 연결돼야 써요(웹플레이어 .env의 LUMI_PIPELINE_MCP_URL)."
                   + (f" {config_error}" if config_error else ""))
        return error_response("not_connected", message, plan)
    arguments = {key: value for key, value in plan.arguments.items() if value is not None}
    try:
        reply = await client.call("ask_hazard_question", arguments, timeout=max(CHAT_SECONDS - 10, 1))
    except (TimeoutError, NoResponse):
        return error_response("timeout", f"챗봇 응답이 {CHAT_SECONDS}초 안에 오지 않았어요. 잠시 후 다시 물어봐 주세요.", plan)
    except PipelineError as exc:  # the server answered with a tool error
        return error_response("server_error", f"챗봇이 답하지 못했어요: {str(exc)[:200]}", plan)
    except Exception as exc:
        if unreachable(exc):
            return error_response("unreachable", "챗봇 서버(루트 MCP)에 연결하지 못했어요. 서버가 켜져 있는지 확인해 주세요.",
                                  plan)
        logger.exception("Hazard chat failed")
        return error_response("server_error", "챗봇이 답하지 못했어요.", plan)
    if not isinstance(reply.get("text"), str) or not reply["text"].strip():
        return error_response("server_error", "챗봇의 응답 형식이 올바르지 않아요.", plan)
    if not matches_plan(reply, plan):
        logger.warning("Hazard chat reply of another job or engine was dropped (%s)", plan.scope)
        return error_response("mismatch", "다른 엔진이나 다른 작업의 기록이 섞인 답이라 보여주지 않았어요.", plan)
    return chat_response(reply, plan)
