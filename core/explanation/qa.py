"""Phase 8 장면 질의응답: 기존 ask_hazard_question을 게이트형 파이프라인 구간으로 확장한다.

순서(Phase 8): 캐시된 구간 기록 → 질문에 필요한데 비어 있는 근거만 근거 조회형 도구로 계산
→ 기존 chat.answer_scene_question(지식그래프·근거 카드·PDF RAG, 설정돼 있으면 LLM 답변 생성).

- 위험 판정은 탐지기 결과를 그대로 옮긴다. 이 모듈과 LLM은 판정·게이트 사유를 바꾸지 않는다(설계 원칙 1).
- 근거 계산은 오케스트레이터의 evidence(= MCP 근거 조회형 도구와 같은 함수)로만 한다(설계 원칙 2).
- 근거가 없거나 계산에 실패한 항목은 지어내지 않고 "확인하기 어려운 항목"으로 사유와 함께 적는다(설계 원칙 6).
- 보강 에이전트는 질문 중에 자동으로 돌리지 않는다(호출이 여러 번 필요해 응답 시간 한도를 넘을 수 있음).
  이미 보강한 구간이면 그 결과를 함께 쓰고, 아니면 보강 도구(reinforce_uncertain_segment)를 안내한다.
- V2.5 M8: 답변은 그 구간을 판정한 엔진 버전(루미 1.0/1.1)을 밝히고, 영상 전체 질문은 실제 구간 기록으로만 집계한다.
  비어 있는 근거 계산은 EVIDENCE_SECONDS 안에서만 하고(답변 생성 55초와 합쳐 웹·플레이어의 120초 안), 넘으면
  "확인하기 어려운 항목"으로 남긴다.
- K-4: 구현 기준 문장과 기준값은 지식그래프에서 그 구간을 판정한 엔진 버전의 것을 쓰고(criteria_engine), 같은 버전의
  측정값이 있으면 기준과 비교한 문장(측정 비교)을 관찰에 더한다. 비교는 설명용이며 판정을 바꾸지 않는다.
"""

from __future__ import annotations

import asyncio
import unicodedata
from types import SimpleNamespace
from typing import Any

from core.explanation.hazard_subtitles.chat import SAFETY_NOTE, answer_scene_question, measurement_lines
from core.explanation.hazard_subtitles.openai_client import OpenAIError
from core.explanation.hazard_subtitles.rag_generator import OpenAIChatGenerator, RagGenerationError
from knowledge.graph import wording
from knowledge.graph.graph import KGBackendError, load_knowledge_graph
from shared.korean import josa

from .contracts import INTEGER_MEASURES, PipelineResult, SegmentRecord
from .orchestrator import EXPECTED_ERRORS, PipelineOrchestrator
from .subtitles import STATIC_PATTERN
from .tools.measure import same_engine

MAX_QUESTION_CHARS = 600            # 기존 ask_hazard_question과 같은 질문 길이 상한
DEFAULT_QUESTION = "이 구간은 왜 위험으로 검출됐나요?"
DEFAULT_VIDEO_QUESTION = "이 영상에서 어떤 위험이 검출됐나요?"
EVIDENCE_SECONDS = 50               # 질문 중 비어 있는 근거 계산 한도(답변 생성 55초와 합쳐 120초 안)
EVIDENCE_TIMEOUT = "질문에 답하는 시간 안에 계산하지 못했습니다(시간 초과). 자동 재시도하지 않습니다."
MAX_LISTED_RANGES = 5               # 영상 전체 집계에서 유형마다 보여줄 구간 수
ADJACENT_TERMS = ("앞", "뒤", "전후", "직전", "직후", "이전", "다음", "맥락")

SOURCE_LABELS = {"cnn": "8클래스 CNN", "vendor": "규칙 엔진(LUMI)"}
REASON_LABELS = {
    "SCORE_MARGIN": "점수가 판정 기준에 가까움",
    "VLM_LOW_INFO": "화면 정보가 부족함(어둡거나 밝기 포화, 또는 장면 설명이 부족)",
    "TEMPORAL_FLIP": "구간 안에서 프레임별 판정이 자주 바뀜",
    "EXPLANATION_MISMATCH": "모델이 주목한 영역과 패턴 측정이 서로 맞지 않음",
    "OOD": "학습 때 본 화면과 성격이 다를 수 있음",
    "NEAR_CRITERIA": "측정값이 같은 엔진 버전의 판정 기준값에 가까움",
}
CRITERIA_LABELS = {"pattern_area": "면적", "pattern_pairs": "명암 쌍"}
CRITERIA_STATUS_LABELS = {
    "no_measurement": "판정 엔진의 같은 버전 측정값이 없어 기준과 비교하지 않음",
    "no_criteria": "판정 엔진의 같은 버전 기준값이 없어 기준과 비교하지 않음",
    "not_comparable": "측정이 판정 엔진과 다른 엔진으로 잰 값이라 기준과 비교하지 않음(not_comparable)",
}
STEP_LABELS = {"keyframes": "키프레임", "measurement": "정적 패턴 측정", "gradcam": "Grad-CAM",
               "scene": "장면 설명", "adjacent": "앞뒤 장면", "transcript": "대사", "subtitle": "건너뛰기 자막"}
TOOL_LABELS = {"corrected_frames": "밝기 보정 프레임", "median_composite": "시간 중앙값 합성",
               "adjacent_scenes": "앞뒤 장면", "transcript": "대사", "measure_pattern": "정적 패턴 측정",
               "get_gradcam": "Grad-CAM"}
STATUS_LABELS = {"ok": "성공", "failed": "실패", "skipped": "건너뜀"}


def needed_steps(record: SegmentRecord, question: str, adjacent_enabled: bool) -> list[str]:
    """질문에 답하는 데 필요한 근거 항목. 장면 설명은 늘, 측정·Grad-CAM은 해당 구간만, 앞뒤 장면은 물을 때만."""
    steps = ["scene"]
    if record.segment.hazard_type == STATIC_PATTERN:
        steps.append("measurement")
    if record.segment.source == "cnn":
        steps.append("gradcam")
    if adjacent_enabled and any(term in question for term in ADJACENT_TERMS):
        steps.append("adjacent")
    return steps


def _seconds(ms: int) -> str:
    return f"{ms / 1000:g}초"


def engine_label(name: str) -> str:
    """lumi-1.1 → 루미 1.1. 그 밖의 이름(CNN 등)은 그대로."""
    return "루미 " + name.split("-", 1)[1] if name.startswith("lumi-") else name


def engine_of(record: SegmentRecord) -> dict[str, str]:
    return {"name": record.segment.model.name, "version": record.segment.model.version,
            "label": engine_label(record.segment.model.name)}


def criteria_engine(segment: Any) -> str | None:
    """구현 기준 값을 읽을 지식그래프 엔진 버전: 그 구간을 판정한 규칙 엔진. CNN 구간·모르는 엔진은 None.

    루트 A1 내장 엔진(lumi-lab-rockrovks/vdcorefs)은 지식그래프의 별칭으로, 같은 커밋일 때만 그 버전이다.
    """
    if segment.source != "vendor":
        return None
    try:
        return load_knowledge_graph().resolve_engine(segment.model.name, segment.model.version)
    except (KGBackendError, OSError, ValueError):
        return None


def measured_comparison(record: SegmentRecord) -> list[str]:
    """같은 엔진 버전의 측정값을 그 버전 기준값과 비교한 문장(백로그 3). 측정이 없거나 다른 엔진 것이면 빈 목록."""
    segment, measurement = record.segment, record.evidence.measurement
    engine = criteria_engine(segment)
    if engine is None:
        return []
    try:
        trace = load_knowledge_graph().kg_trace(segment.hazard_type, engine)
    except (KGBackendError, OSError, ValueError):
        return ["측정 비교 · 지식그래프를 읽지 못해 측정값을 기준과 비교하지 않음."]
    lines = []
    sent = segment.extra.get("criteria")
    if isinstance(sent, dict):   # 판정 엔진이 함께 보낸 기준값(detections.criteria)과 그래프 값이 다르면 알린다
        graph_values = {p["name"]: p["value"] for rule in trace["rules"] for c in rule["criteria"]
                        for p in c["parameters"]}
        differ = [f"{name}(엔진 {sent[name]:g}, 지식그래프 {graph_values[name]:g})" for name in sorted(sent)
                  if name in graph_values and graph_values[name] is not None and sent[name] != graph_values[name]]
        if differ:
            lines.append("기준값 확인 · 판정 엔진이 보낸 기준값이 지식그래프의 같은 버전 값과 다름: "
                         + ", ".join(differ) + ". 판정은 엔진 결과 그대로입니다.")
    frames = segment.extra.get("frame_measurements")
    if isinstance(frames, dict):
        return lines + wording.measured_lines(trace, frames)
    if measurement is not None and same_engine(segment, measurement):
        return lines + wording.summary_lines(trace, measurement)
    return lines


def unavailable_items(missing: dict[str, str]) -> list[dict[str, str]]:
    """확인하기 어려운 항목을 화면에 그대로 보여줄 수 있는 모양으로."""
    return [{"item": STEP_LABELS.get(step, step), "reason": reason} for step, reason in missing.items()]


def _criteria_value(measure: str, value: float) -> str:
    return f"{value:g}쌍" if measure in INTEGER_MEASURES else f"{value * 100:.1f}%"


def criteria_line(record: SegmentRecord) -> str | None:
    """NEAR_CRITERIA 기준 비교 관찰 문장. 판정은 그대로라는 점을 함께 적는다(08 §1.1)."""
    comparison = record.gate.criteria
    if comparison is None:
        return None
    if comparison.status != "compared":
        return f"기준 비교 · {CRITERIA_STATUS_LABELS[comparison.status]}."
    parts = []
    for check in comparison.checks:
        label = CRITERIA_LABELS.get(check.measure, check.measure)
        state = "기준에 가까움" if check.near else "기준과 차이가 있음"
        parts.append(f"{label} 중앙값 {_criteria_value(check.measure, check.value)}"
                     f"(기준값 {_criteria_value(check.measure, check.threshold)}, {state})")
    engine = f"{record.segment.model.name}@{record.segment.model.version}"
    return (f"기준 비교 · {engine}의 같은 버전 측정과 기준값: {', '.join(parts)}. "
            "기준에 가까워도 판정은 바뀌지 않으며 경고를 유지합니다.")


def observation_lines(record: SegmentRecord, missing: dict[str, str]) -> list[str]:
    """구간 기록을 사람이 읽는 관찰 문장으로. LLM에는 이 문장만 사실로 넘긴다."""
    segment, evidence, gate = record.segment, record.evidence, record.gate
    lines = []
    source = SOURCE_LABELS.get(segment.source, segment.source)
    if segment.source == "vendor":   # 판정한 엔진 버전을 밝힌다. 다른 버전의 기준으로 설명하지 않는다(V2.5 M8).
        source = f"{engine_label(segment.model.name)} {source}({segment.model.name}@{segment.model.version})"
    judged = f"판정 · {josa(source, '이/가')} {josa(segment.hazard_type, '으로/로')} 판정"
    if segment.score is not None and segment.threshold is not None:
        judged += f" (구간 점수 {segment.score:.2f}, 판정 기준 {segment.threshold:.2f})"
    else:
        judged += " (규칙 엔진은 점수 없이 조건 충족 여부로 판정)"
    lines.append(judged + ". 이 판정은 설명 단계에서 바뀌지 않습니다.")
    if evidence.measurement is not None:
        m = evidence.measurement
        other = segment.source == "vendor" and not same_engine(segment, m)
        note = (f"측정 엔진 {m.source}가 판정 엔진과 달라 기준 비교에 쓰지 않음" if other
                else "설명 근거이며 판정에 쓰지 않음")
        lines.append(f"정적 패턴 측정 · 면적 {m.area_pct:g}%, 명암 {m.pairs}쌍, {m.cpd:g} cpd ({note}).")
    windows = segment.extra.get("measurements") if segment.source == "vendor" else None
    if windows:   # 루트 A1 엔진 경로의 판정 창 측정(기존 위험 자막 챗봇과 같은 문장)
        try:
            lines.extend(measurement_lines({"risk_types": [segment.hazard_type],
                                            "measurements": {segment.hazard_type: windows}}))
        except (KeyError, TypeError):
            lines.append("판정 창 측정 · 저장된 측정 기록의 형식을 읽지 못해 측정값을 옮기지 않음.")
    lines.extend(measured_comparison(record))
    criteria = criteria_line(record)
    if criteria is not None:
        lines.append(criteria)
    if evidence.gradcam:
        largest = max(evidence.gradcam, key=lambda region: region.bbox[2] * region.bbox[3])
        area = largest.bbox[2] * largest.bbox[3] * 100
        lines.append(f"Grad-CAM · 키프레임 {len(evidence.gradcam)}장에서 모델이 주목한 영역을 확인함 "
                     f"(가장 넓은 영역이 화면의 {area:.0f}%, 집중도 {largest.concentration:.2f}).")
    agent = record.agent
    scene = agent.scene if agent is not None and "VLM_LOW_INFO" in agent.resolved else evidence.scene
    if scene is not None:
        note = " (정보가 부족한 설명으로 표시됨)" if scene.low_info else ""
        origin = "보강 에이전트의 " if scene is not evidence.scene else ""
        lines.append(f"{origin}장면 설명 · {scene.text}{note}")
    adjacent = evidence.adjacent or (agent.adjacent if agent is not None else None)
    if adjacent is not None:
        if adjacent.prev:
            lines.append("앞 장면 · " + " / ".join(adjacent.prev))
        if adjacent.next:
            lines.append("뒤 장면 · " + " / ".join(adjacent.next))
    transcript = evidence.transcript or (agent.transcript if agent is not None else None)
    if transcript:
        lines.append(f"대사 · {transcript}")
    if gate.uncertain:
        reasons = ", ".join(REASON_LABELS.get(code, code) for code in gate.reasons)
        lines.append(f"불확실 게이트 · 판단이 불확실한 구간으로 표시됨({reasons}). 안전을 위해 경고는 유지합니다.")
    else:
        lines.append("불확실 게이트 · 불확실 사유가 없는 구간입니다.")
    if agent is not None:
        used = [f"{TOOL_LABELS.get(a.tool, a.tool)} {STATUS_LABELS[a.status]}" for a in agent.actions]
        summary = f"보강 에이전트 · 도구 {agent.tool_calls}회 사용(예산 {agent.budget}회)"
        if used:
            summary += ": " + ", ".join(used)
        if agent.resolved:
            summary += ". 화면 정보 부족은 보강으로 해소됨"
        elif agent.exhausted:
            summary += ". 예산을 다 써서 정보 부족 상태로 마무리함"
        lines.append(summary + ".")
    elif gate.uncertain:
        lines.append("보강 에이전트 · 아직 실행하지 않음. 보강 분석을 요청하면 추가 근거를 모을 수 있습니다.")
    if record.subtitle is not None:
        sub = record.subtitle
        origin = "보강 에이전트" if sub.source == "agent" else "고정 파이프라인"
        lines.append(f"건너뛰기 자막({origin}) · {two_sentences(sub.scene_line, sub.reason_line)}")
    if missing:
        hard = "; ".join(f"{STEP_LABELS.get(step, step)}: {reason}" for step, reason in missing.items())
        lines.append(f"확인하기 어려운 항목 · {hard}")
    return lines


class PipelineChat:
    """answer_scene_question이 받는 서비스 모양. 답변 생성은 파이프라인과 같은 LLM(vlm.backend: openai)을 쓴다(M7).

    PDF 인덱스 위치(data_dir)는 기존 위험 자막 서비스와 같다. 한도는 장면 설명과 같은 OpenAI 카운터를 쓰고,
    한도를 넘으면 RagGenerationError로 바꿔 answer_scene_question이 근거 카드 답변으로 마무리하게 한다.
    """

    def __init__(self, data_dir: Any, generator: Any, quota: Any, configuration_message: str | None) -> None:
        self.data_dir = data_dir
        self.rag = SimpleNamespace(generator=generator)
        self.configuration_message = configuration_message
        self._quota = quota

    def _consume_request(self) -> None:
        try:
            self._quota.consume()
        except OpenAIError as exc:
            raise RagGenerationError(str(exc)) from None


def two_sentences(first: str, second: str) -> str:
    """장면 문장과 이유 문장을 한 줄로: 앞 문장이 문장 부호로 끝나지 않으면 마침표를 넣는다(백로그 4)."""
    first = first.strip()
    if first and first[-1] not in ".!?…。":
        first += "."
    return f"{first} {second.strip()}"


def chat_backend(pipeline: PipelineOrchestrator, service: Any) -> Any:
    """질의응답 답변 생성기. openai 백엔드면 장면 설명과 같은 클라이언트·한도, 아니면 기존 서비스(Gemini) 그대로.

    키가 없으면(describer 없음) 생성기 없이 근거 카드 답변만 한다(W05).
    """
    backend = pipeline.describer.backend if pipeline.describer is not None else pipeline.config.vlm.backend
    if backend != "openai":
        return service
    data_dir = getattr(service, "data_dir", None)
    client = getattr(pipeline.describer, "client", None)
    if client is None or pipeline.openai_quota is None:
        return PipelineChat(data_dir, None, None,
                            pipeline.configuration_message or "OpenAI 답변 생성기가 설정되지 않았습니다.")
    return PipelineChat(data_dir, OpenAIChatGenerator(client), pipeline.openai_quota, None)


async def answer_pipeline_question(pipeline: PipelineOrchestrator, service: Any, question: str, job_id: str,
                                   segment_id: str, previous_topic: str | None = None) -> dict[str, Any]:
    question = unicodedata.normalize("NFC", question or "").strip()
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"질문은 1~{MAX_QUESTION_CHARS}자로 입력하세요.")
    question = question or DEFAULT_QUESTION
    record = SegmentRecord.model_validate(pipeline.segment_record(job_id, segment_id))
    steps: list[dict[str, Any]] = []
    computed: dict[str, str] = {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + EVIDENCE_SECONDS
    for step in needed_steps(record, question, bool(pipeline.config.evidence.adjacent_scenes)):
        if getattr(record.evidence, step) is not None:
            continue
        try:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                await pipeline.evidence(job_id, segment_id, step)
        except TimeoutError:
            computed[step] = EVIDENCE_TIMEOUT
            steps.append({"action": "pipeline_evidence", "step": step, "status": "failed"})
            continue
        except EXPECTED_ERRORS as exc:
            computed[step] = str(exc)
            steps.append({"action": "pipeline_evidence", "step": step, "status": "failed"})
            continue
        steps.append({"action": "pipeline_evidence", "step": step, "status": "ok"})
    if steps:
        record = SegmentRecord.model_validate(pipeline.segment_record(job_id, segment_id))
    # 새로 계산하지 못한 항목 → 저장된 실패 사유 순. 성공해 채워진 항목은 저장된 실패 사유가 지워져 있다.
    missing = {**{step: reason for step, reason in record.errors.items()}, **computed}
    segment = record.segment
    event = {"event_id": segment.segment_id, "start_ms": segment.start_ms, "end_ms": segment.end_ms,
             "risk_types": [segment.hazard_type]}
    engine = criteria_engine(segment)
    answer = await answer_scene_question(chat_backend(pipeline, service), question, previous_topic=previous_topic,
                                         _event=event, _observations=observation_lines(record, missing),
                                         _engine=engine)
    answer["agent_steps"] = steps + list(answer.get("agent_steps", []))
    answer["unavailable"] = unavailable_items(missing) + list(answer.get("unavailable", []))
    answer["pipeline"] = {
        "scope": "segment", "job_id": job_id, "segment_id": segment_id, "hazard_type": segment.hazard_type,
        "source": segment.source, "engine": engine_of(record), "criteria_engine": engine,
        "start_ms": segment.start_ms, "end_ms": segment.end_ms,
        "uncertain": record.gate.uncertain, "reasons": list(record.gate.reasons),
        "reinforced": record.agent is not None,
        "subtitle_source": record.subtitle.source if record.subtitle is not None else None,
        "missing": missing,
    }
    return answer


def _ranges(records: list[SegmentRecord]) -> str:
    shown = [f"{_seconds(r.segment.start_ms)[:-1]}–{_seconds(r.segment.end_ms)}" for r in records[:MAX_LISTED_RANGES]]
    rest = len(records) - len(shown)
    return ", ".join(shown) + (f" 외 {rest}개" if rest > 0 else "")


def video_summary_lines(records: list[SegmentRecord]) -> list[str]:
    """영상 전체 집계(A01). 실제 구간 기록만 센다. 판정·게이트 사유는 그대로 옮긴다."""
    engines = list(dict.fromkeys(f"{engine_label(r.segment.model.name)}({r.segment.model.name}@"
                                 f"{r.segment.model.version})" for r in records))
    lines = [f"검사 결과 · {josa(', '.join(engines), '이/가')} 찾은 위험 구간 {len(records)}개 "
             f"(이 판정은 설명 단계에서 바뀌지 않습니다)."]
    by_type: dict[str, list[SegmentRecord]] = {}
    for record in records:
        by_type.setdefault(record.segment.hazard_type, []).append(record)
    for hazard, items in by_type.items():
        lines.append(f"{hazard} · {len(items)}개: {_ranges(items)}")
    uncertain = [r for r in records if r.gate.uncertain]
    if uncertain:
        lines.append(f"불확실 게이트 · {len(uncertain)}개 구간이 판단이 불확실한 구간으로 표시됨: {_ranges(uncertain)}. "
                     "안전을 위해 경고는 유지합니다.")
    return lines


async def answer_pipeline_video_question(pipeline: PipelineOrchestrator, service: Any, question: str, job_id: str,
                                         previous_topic: str | None = None) -> dict[str, Any]:
    """영상 전체 질문(A01): 파이프라인 작업의 실제 구간 기록으로 집계하고, 검출된 유형의 근거로 설명한다."""
    question = unicodedata.normalize("NFC", question or "").strip()
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"질문은 1~{MAX_QUESTION_CHARS}자로 입력하세요.")
    question = question or DEFAULT_VIDEO_QUESTION
    result = PipelineResult.model_validate(pipeline.result(job_id))
    records = list(result.segments)
    failed = [r for r in records if "scene" in r.errors or "subtitle" in r.errors]
    unavailable = ([{"item": "장면 설명", "reason": f"{len(failed)}개 구간은 장면 설명을 만들지 못해 위험 유형만 있어요: "
                                                   f"{_ranges(failed)}"}] if failed else [])
    engines: dict[str, dict[str, str]] = {}
    for record in records:
        engine = engine_of(record)
        engines.setdefault(f"{engine['name']}@{engine['version']}", engine)
    # 구현 기준 값: 판정한 규칙 엔진 버전이 하나면 그 버전, 아니면(CNN만·여러 버전) 그 유형을 검사하는 버전 모두
    resolved = {criteria_engine(r.segment) for r in records}
    engine = next(iter(resolved)) if len(resolved) == 1 else None
    pipeline_info = {"scope": "video", "job_id": job_id, "segment_count": len(records),
                     "hazard_types": list(dict.fromkeys(r.segment.hazard_type for r in records)),
                     "engines": list(engines.values()), "uncertain_count": sum(r.gate.uncertain for r in records),
                     "criteria_engine": engine}
    if not records:
        # 미검출은 안전 보증이 아니다. 생성 모델을 부르지 않고 기록 그대로 답한다.
        return {"text": "이 검사 결과에는 위험 구간이 없어요.\n" + SAFETY_NOTE, "mode": "recorded", "topic": None,
                "sources": [], "evidence_paths": [], "agent_steps": [], "generation_error": None,
                "unavailable": [], "pipeline": pipeline_info}
    types = pipeline_info["hazard_types"]
    event = {"event_id": job_id, "start_ms": records[0].segment.start_ms,
             "end_ms": max(r.segment.end_ms for r in records), "risk_types": types}
    answer = await answer_scene_question(chat_backend(pipeline, service), question, previous_topic=previous_topic,
                                         _event=event, _observations=video_summary_lines(records), _scope="video",
                                         _segment_count=len(records), _engine=engine)
    answer["unavailable"] = unavailable + list(answer.get("unavailable", []))
    answer["pipeline"] = pipeline_info
    return answer
