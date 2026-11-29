"""Answer general and event-bound questions using the curated LUMI research cards."""

import asyncio
import json
import re
import unicodedata

from shared.config import PROJECT_ROOT
from .knowledge import load_graph
from .pdf_rag import index_directory, retrieve
from .gemini import CaptionError
from .rag_generator import RagGenerationError


ALIASES = {
    "휘도 플래시": ("휘도플래시", "밝기점멸", "밝기깜빡"),
    "교집합": ("교집합",),
    "빠른 장면 전환": ("장면전환", "화면전환", "빠른컷"),
    "적색 플래시": ("적색플래시", "적색점멸", "빨간깜빡", "빨간색플래시"),
    "휘도 연장": ("휘도연장", "밝기연장"),
    "적색 연장": ("적색연장",),
    "정적 공간 패턴": ("공간패턴", "공간무늬", "줄무늬", "정적패턴"),
}
DEFAULT_SOURCE = {"O01": "ITU-1", "O02": "ITU-7", "O03": "ITU-7", "O04": "W3C-1",
                  "O05": "IRIS-1", "O06": "IRIS-1", "O07": "ITU-4"}


def measurement_lines(event):
    lines = []
    for label in event["risk_types"]:
        for w in event.get("measurements", {}).get(label, []):
            channel = w["channel"]
            if channel == "pattern":
                lines.append(f"{label} · {w['timestamp_ms']} ms에서 면적 {w['area_pct']}%, "
                             f"명암 {w['pairs']}쌍, {w['cpd']} cpd. 연속 {w['run_frames']}프레임 "
                             f"(지속 기준 {w['min_frames']}프레임).")
                continue
            span = f"{w['start_ms']}–{w['end_ms']} ms"
            if "active_frames" in w:
                lines.append(f"{label} · {span}의 {w['window_frames']}프레임 중 "
                             f"{w['active_frames']}프레임이 후방 1초당 {w['band_low']}~{w['band_high']}전이 조건 충족 "
                             f"(필요 {w['min_active_frames']}프레임).")
            else:
                name = {"lum": "휘도", "red": "적색", "scene": "넓은 화면 변화"}[channel]
                relation = "이어 붙인 이웃 판정창" if w["relation"] == "adjacent" else "겹치는 판정창"
                lines.append(f"{label} · {name} {relation} {span}: 교대 전이 {w['transitions']}회, "
                             f"전이별 최소 변화 면적 {w['min_area_pct']}%. "
                             f"{w['spacing_stride']}전이 간격의 최댓값 {w['max_spacing_ms']} ms "
                             f"(구현 경계 {w['spacing_limit_ms']} ms 미만).")
    return lines


def source_score(question, card, default):
    terms = re.findall(r"[가-힣a-z0-9]{2,}", question.lower())
    terms += [term for term in ("면적", "횟수", "빈도", "간격", "지속", "색도", "포화", "대비", "움직임")
              if term in question]
    content = " ".join(card[k] or "" for k in ("title", "claim", "condition"))
    return (sum(term in content for term in terms), card["id"] == default)


async def answer_question(service, question, job_id=None, event_id=None, previous_topic=None):
    question = unicodedata.normalize("NFC", question).strip()
    if len(question) > 600 or not question and not event_id:
        raise ValueError("질문은 1~600자로 입력하세요.")
    question = question or "이 장면은 왜 위험으로 검출됐나요?"
    event = None
    if event_id:
        if not job_id:
            raise ValueError("이 영상을 위험 분석한 뒤 장면을 선택하세요.")
        result = service.result(job_id)
        event = next((e for e in result["events"] if e["event_id"] == event_id), None)
        if event is None:
            raise ValueError("이 분석 결과에서 선택한 장면을 찾지 못했습니다.")
    compact = re.sub(r"\s+", "", question)
    named = [key for key, aliases in ALIASES.items() if any(term in compact for term in aliases)]
    labels = list(dict.fromkeys((event["risk_types"] if event else []) + named))
    pdf = None
    data_dir = getattr(service, "data_dir", None)
    if data_dir is not None:
        directory = index_directory(data_dir)
        # The event already supplies its topic when the user sends only a scene chip.
        query = " ".join(labels + [question]) if event and not named else question
        pdf = await asyncio.to_thread(retrieve, directory, query, labels)
        if not labels and pdf and pdf["topic"]:
            labels = [pdf["topic"]]
    if not labels and previous_topic in ALIASES:
        labels = [previous_topic]
        if data_dir is not None:
            pdf = await asyncio.to_thread(retrieve, directory, question, labels)
    if not labels and not (pdf and pdf["hits"]):
        return {"text": "어떤 위험 유형이 궁금한가요? " + ", ".join(ALIASES)
                + " 중 하나를 묻거나 @장면을 선택해 주세요.", "sources": [], "topic": None, "mode": "clarify"}
    graph = load_graph()
    research = json.loads((PROJECT_ROOT / "config/hazard_research.json").read_text(encoding="utf-8"))
    cards = {s["id"]: s for s in research["sources"]}
    rules = {r["label"]: r for r in research["rules"]}
    # Intersection is defined by two independent raw mask criteria.
    expanded = list(labels)
    if "교집합" in labels:
        expanded = list(dict.fromkeys(labels + ["휘도 플래시", "빠른 장면 전환"]))
    facts = {}
    links = {}
    for label in expanded:
        rule = rules[label]
        facts[rule["id"]] = {"유형": label, "기준 성격": rule["kind"], "정의": graph.lookup(label).description,
                              "구현": rule["method"], "조건": rule["bounds"], "한계": rule["limit"]}
        links[rule["id"]] = {"title": rule["id"] + " · " + label + " 구현 기준", "url": rule["url"]}
        candidates = [cards[c] for c in rule["sources"]]
        candidates.sort(key=lambda c: source_score(question, c, DEFAULT_SOURCE[rule["id"]]), reverse=True)
        for card in candidates[:2]:
            cid = card["id"]
            facts[cid] = {k: card[k] for k in ("title", "claim", "condition", "value", "limit", "location", "kind")}
            links[cid] = {"title": cid + " · " + card["title"] + " · " + card["location"], "url": card["url"] or card["card"]}
    passages = pdf["hits"] if pdf else []
    for p in passages:
        pid = p["id"]
        facts[pid] = {"자료": p["title"], "PDF 페이지": p["page"], "인쇄 쪽": p["printed"],
                      "절": p["section"], "연결 근거": json.loads(p["cards"]), "원문": p["body"]}
        url = p["url"] + (f"#page={p['page']}" if p["url"].lower().endswith(".pdf") else "")
        links[pid] = {"title": f"{p['title']} · {p['section']} · PDF {p['page']}쪽 (인쇄 {p['printed']})",
                      "url": url}
    observations = measurement_lines(event) if event else []
    context = {"question": question, "sources": facts, "detected_types": event["risk_types"] if event else [],
               "event_observations": observations, "selected_event": bool(event)}
    selected = [rules[label]["id"] for label in labels]
    text = "\n".join(f"{label} · {graph.lookup(label).description}" for label in labels)
    if not labels:
        text = "질문과 관련된 원문을 찾았어요. 특정 장면의 판정 이유는 장면을 선택하면 함께 확인할 수 있어요."
    detail = event or any(x in question for x in ("기준", "수치", "원리", "횟수", "어떻게", "면적", "왜", "근거", "조건", "간격"))
    if detail and labels:
        text += "\n" + "\n".join(f"{label} 구현 기준 ({rules[label]['kind']}) · {rules[label]['bounds']}" for label in expanded)
        selected = [rules[label]["id"] for label in expanded]
    for label in labels:
        available = [cards[c] for c in rules[label]["sources"] if c in facts]
        card = max(available, key=lambda c: source_score(question, c, DEFAULT_SOURCE[rules[label]["id"]]))
        selected.append(card["id"])
        text += f"\n{card['kind']} · {card['claim']}"
    if passages:
        p = passages[0]
        excerpt = p["body"][:250] + ("…" if len(p["body"]) > 250 else "")
        text += f"\n\n검색된 PDF 원문 · {p['title']}, PDF {p['page']}쪽\n“{excerpt}”"
        selected.append(p["id"])
    mode = "retrieved"
    generator = service.rag.generator
    if getattr(generator, "generate_chat", None) and not service.configuration_message:
        try:
            service._consume_request()
            reply, citations = await generator.generate_chat(context)
            selected, text, mode = citations, reply, "generated"
        except (CaptionError, RagGenerationError):
            mode = "fallback"
    if data_dir is not None and pdf is None:
        text += "\nPDF 유사도 검색을 사용할 수 없어 등록된 근거 카드로 답했어요."
    if event:
        heading = f"{event['start_ms']/1000:g}–{event['end_ms']/1000:g}초 · " + " / ".join(event["risk_types"])
        if observations:
            text = heading + "\n" + text + "\n\n이 장면의 검출 기록\n" + "\n".join(observations)
        else:
            text = heading + "\n이 구간에는 유형·시간만 저장돼 있어 실제 측정값은 확인할 수 없어요. " \
                   "원본 영상에서 로컬 위험 분석을 다시 실행하면 측정 기록을 조회할 수 있어요.\n\n" + text
    return {"text": text, "mode": mode, "topic": next(iter(named or labels), None),
            "sources": [links[k] for k in dict.fromkeys(selected)]}
