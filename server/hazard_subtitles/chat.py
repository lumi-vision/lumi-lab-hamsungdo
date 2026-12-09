"""Answer hazard questions from scene records and graph evidence, with one optional follow-up lookup."""

import asyncio
import re
import unicodedata

from server.knowledge_graph import wording
from server.knowledge_graph.graph import KGBackendError, load_knowledge_graph

from .display import display_types, grouped_types, table
from .knowledge import load_graph
from .pdf_rag import index_directory, retrieve
from .research_graph import load_research_graph
from .gemini import CaptionError
from .rag_generator import RagGenerationError


ALIASES = {
    "휘도 플래시": ("휘도플래시", "밝기점멸", "밝기깜빡"),
    "교집합": ("교집합",),
    "빠른 장면 전환": ("장면전환", "화면전환", "빠른컷"),
    "적색 플래시": ("적색플래시", "적색점멸", "빨간깜빡", "빨간색플래시"),
    "휘도 연장": ("휘도연장", "밝기연장"),
    "적색 연장": ("적색연장",),
    "정적 공간 패턴": ("정적공간패턴", "공간무늬", "줄무늬", "정적패턴"),
    "동적 공간 패턴": ("동적공간패턴", "동적패턴", "움직이는패턴", "움직이는무늬"),
}
DEFAULT_SOURCE = {"O01": "ITU-1", "O02": "ITU-7", "O03": "ITU-7", "O04": "W3C-1",
                  "O05": "IRIS-1", "O06": "IRIS-1", "O07": "ITU-4", "O08": "ITU-4"}
ANSWER_SECONDS = 55  # 답변 생성 한도. 플레이어·웹은 MCP 요청 전체에 120초를 준다(V2.5 M8).
# 안전 여부를 묻는 질문(V2.5 M8). "안전 간격" 같은 기술 용어는 걸리지 않게 "안전해/하/한/성"만 본다.
SAFETY_QUESTION = re.compile(r"안전(?:해|하|한|성)|괜찮|봐도|볼\s*수\s*있|시청해도|시청할\s*수|위험하지\s*않|"
                             r"위험이?\s*없|문제\s*없|무해|안심")
SAFETY_NOTE = ("LUMI는 검사한 위험 유형의 기준에 맞는 구간만 표시해요. 위험이 검출되지 않았다고 해서 안전이 "
               "보장되지는 않으며, LUMI는 영상이 안전한지 판단하지 않아요.")
# 생성 답변의 "검출 없음" 단정(2026-12-08 리허설). "검출 없음"은 실제 구간 기록이 0개일 때만 기록 그대로 말한다
# (answer_pipeline_video_question, 생성 모델을 부르지 않음). 그 밖의 생성 답변이 말하면 쓰지 않고 근거로만 정리한다.
_NONE = r"(?:이|가|은|는)?\s*(?:하나도\s*|전혀\s*|아무것도\s*)?없"
ABSENCE = (r"(?:(?:검출|관측|탐지|감지|발견)되지\s*않"
           rf"|(?:검출|관측|탐지|감지|발견)된\s*(?:것|게|위험|구간|유형|장면)?\s*{_NONE}"
           rf"|위험\s*(?:요소|장면|구간|유형|한\s*(?:장면|구간|부분))?\s*{_NONE}"
           r"|문제\s*(?:가|는)?\s*없|괜찮)")
ABSENCE_CLAIM = re.compile(ABSENCE)
# 단서 예외는 답이 쓰는 결과의 구간이 0개일 때(유형 설명 포함)만 둔다. 구간이 1개 이상이면 같은 문장에 단서가
# 있어도 부재 표현 자체를 쓰지 않는다(2026-12-08). 0개일 때 통과하는 것: 같은 문장에 안전 보증이 아니라는 단서가
# 있는 문장(예: "검출되지 않았다고 해서 안전이 보장되지는 않아요"), 조건·일반 문장("괜찮은지 판단하지 않아요").
ABSENCE_CAVEAT = re.compile(r"보장되지(?:는|도)?\s*않|보장하지(?:는)?\s*않|보장(?:되는|하는)\s*(?:것은|건)\s*아니|"
                            r"뜻(?:은|이)\s*아니|의미(?:하지\s*않|는\s*아니)|(?:다|라)고\s*해서|더라도|검사하지\s*않")
GENERIC_ABSENCE = re.compile(ABSENCE + r"(?:았|었)?(?:다고|더라도|어도|다는\s*(?:뜻|의미|것(?:은|만으로))"
                                       r"|은지|는지|은\s*것(?:은|이|만으로))")
ABSENCE_REJECTED = "생성된 답변이 구간 기록으로 확인되지 않은 '검출 없음'을 말해 쓰지 않았습니다."
NATIVE_COUNTS = {1: "한", 2: "두", 3: "세", 4: "네", 5: "다섯", 6: "여섯", 7: "일곱", 8: "여덟", 9: "아홉", 10: "열"}


def absence_claim(text, segments=0):
    """답이 이 영상에 위험이 없다고(검출되지 않았다고) 말하면 True. segments: 답이 쓰는 결과의 구간 수."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if not segments:
            if ABSENCE_CAVEAT.search(sentence):
                continue
            sentence = GENERIC_ABSENCE.sub(" ", sentence)
        if ABSENCE_CLAIM.search(sentence):
            return True
    return False


def mentions_count(text, count):
    """영상 전체 답이 실제 구간 수를 말하는지("8개", "8 구간", "여덟 개")."""
    words = rf"(?<![\d.]){count}"
    if count in NATIVE_COUNTS:   # "검출한 구간"의 "한"은 수가 아니다: 앞에 한글이 붙으면 세지 않는다
        words += rf"|(?<![가-힣]){NATIVE_COUNTS[count]}"
    return bool(re.search(rf"(?:{words})\s*(?:개|구간|곳|군데|건)", text or ""))


def named_types(question):
    """질문에 이름이 나온 위험 유형. 다른 유형의 더 긴 별칭 안에 든 짧은 별칭은 세지 않는다
    (예: "동적공간패턴" 안의 "공간패턴"은 정적 공간 패턴이 아니다).

    여러 표시 유형으로 보이는 유형의 화면 이름(config/hazard_display.json, 예: 교집합 → "휘도 플래시 + 빠른 장면 전환")을
    그대로 물으면 그 유형이다(백로그 5). 따로 이름이 나온 유형만 각각 연다("휘도 플래시와 빠른 장면 전환").
    """
    compact = re.sub(r"\s+", "", question)
    for key, rule in table().items():
        shown = rule.get("display") or []
        if key in ALIASES and len(shown) > 1:
            compact = compact.replace("+".join(re.sub(r"\s+", "", name) for name in shown), f" {ALIASES[key][0]} ")
    found = []
    for key, aliases in ALIASES.items():
        text = compact
        for other, longer_aliases in ALIASES.items():
            if other == key:
                continue
            for longer in longer_aliases:
                if any(alias != longer and alias in longer for alias in aliases):
                    text = text.replace(longer, " ")
        if any(term in text for term in aliases):
            found.append(key)
    # 묶은 표시 유형 이름(config/hazard_display.json, 예: "공간 패턴")만 물으면 묶인 유형을 모두 연다.
    for shown in display_types(ALIASES):
        members = grouped_types(shown)
        bare = compact
        for key in members:
            for alias in ALIASES[key]:
                bare = bare.replace(alias, " ")
        if len(members) > 1 and re.sub(r"\s+", "", shown) in bare:
            found.extend(key for key in members if key not in found)
    return found


def safety_question(question):
    return bool(SAFETY_QUESTION.search(question))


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


async def answer_question(service, question, job_id=None, event_id=None, previous_topic=None, event_ids=None,
                          hazard_types=None):
    """hazard_types(V2.5 M8): 유형 설명 질문에서 먼저 설명할 유형(웹이 재생 위치의 구간 유형을 넘긴다). 장면 선택과 함께 쓰지 않는다."""
    from .video_chat import answer_video_question

    if hazard_types is not None:
        if job_id or event_id or event_ids:
            raise ValueError("hazard_types는 장면을 고르지 않은 유형 설명 질문에만 씁니다.")
        if (not isinstance(hazard_types, list) or len(hazard_types) > 8
                or any(not isinstance(name, str) or name not in ALIASES for name in hazard_types)):
            raise ValueError("hazard_types에는 LUMI 위험 유형 이름을 8개까지 넣으세요.")

    question = unicodedata.normalize("NFC", question).strip()
    if len(question) > 600 or not question and not (event_id or event_ids):
        raise ValueError("질문은 1~600자로 입력하세요.")
    requested = ([event_id] if event_id else []) + (event_ids or [])
    if any(not isinstance(e, str) for e in requested):
        raise ValueError("장면 ID는 문자열이어야 합니다.")
    selected = list(dict.fromkeys(requested))
    if len(selected) > 8:
        raise ValueError("장면은 한 번에 8개까지 선택하세요.")
    if selected and not job_id:
        raise ValueError("이 영상을 위험 분석한 뒤 장면을 선택하세요.")
    if job_id and getattr(service.rag.generator, "choose_video_action", None) and not service.configuration_message:
        return await answer_video_question(service, question or "선택한 장면은 왜 검출됐나요?",
                                           job_id, selected, previous_topic)
    named_type = bool(named_types(question))
    video_scope = any(term in question for term in ("영상", "전체", "가장", "처음", "마지막", "비교", "차이"))
    if job_id and (len(selected) > 1 or not selected and (video_scope or not named_type)):
        from .video_chat import recorded_answer
        return recorded_answer(service, job_id, selected)
    return await answer_scene_question(service, question, job_id, event_id or next(iter(selected), None),
                                       previous_topic, _types=hazard_types)


async def answer_scene_question(service, question, job_id=None, event_id=None, previous_topic=None,
                                *, _context_only=False, _risk_type=None, _event=None, _observations=None,
                                _scope="event", _types=None, _segment_count=None, _engine=None):
    # _event·_observations: 게이트형 파이프라인 질의응답(lumi_pipeline/qa.py)이 구간과 관찰 문장을 직접 넘길 때 쓴다.
    # _scope: "event"(구간 하나) 또는 "video"(영상 전체 집계, _event는 검출된 유형을 모은 것).
    # _segment_count: 영상 전체 답이 쓰는 결과의 실제 구간 수. 생성 답변에 이 수가 없으면 쓰지 않는다.
    # _engine: 구현 기준 값을 읽을 엔진 버전(그 구간을 분석한 버전, K-4). 없으면 그 유형을 검사하는 버전 모두의 값.
    # 응답의 generation_error: 답변 생성을 하지 않았거나 실패해 근거로만 정리한 이유(키 없음·한도·시간 초과 등).
    # unavailable: 근거가 없어 답에 쓰지 못한 항목 [{"item", "reason"}]. 지어내지 않는다(설계 원칙 6).
    question = unicodedata.normalize("NFC", question).strip()
    if len(question) > 600 or not question and not (event_id or _event):
        raise ValueError("질문은 1~600자로 입력하세요.")
    question = question or "이 장면은 왜 위험으로 검출됐나요?"
    event = _event
    if event is None and event_id:
        if not job_id:
            raise ValueError("이 영상을 위험 분석한 뒤 장면을 선택하세요.")
        result = service.result(job_id)
        event = next((e for e in result["events"] if e["event_id"] == event_id), None)
        if event is None:
            raise ValueError("이 분석 결과에서 선택한 장면을 찾지 못했습니다.")
    named = named_types(question)
    labels = list(dict.fromkeys((event["risk_types"] if event else []) + list(_types or []) + named))
    if _risk_type is not None:
        labels = [_risk_type]
    research = load_research_graph()
    pdf = None
    data_dir = getattr(service, "data_dir", None)
    directory = index_directory(data_dir) if data_dir is not None else None
    if directory is not None:
        # The event already supplies its topic when the user sends only a scene chip.
        query = " ".join(labels + [question]) if event and not named else question
        pdf = await asyncio.to_thread(retrieve, directory, query, labels, research)
        if not labels and pdf and pdf["topic"]:
            labels = [pdf["topic"]]
    if not labels and previous_topic in ALIASES:
        labels = [previous_topic]
        if directory is not None:
            pdf = await asyncio.to_thread(retrieve, directory, question, labels, research)
    safety = safety_question(question)
    if not labels and not (pdf and pdf["hits"]):
        text = ("어떤 위험 유형이 궁금한가요? " + ", ".join(display_types(ALIASES))
                + " 중 하나를 묻거나 @장면을 선택해 주세요.")
        return {"text": (SAFETY_NOTE + "\n\n" + text) if safety else text, "sources": [], "topic": None,
                "mode": "clarify", "evidence_paths": [], "agent_steps": [], "generation_error": None,
                "unavailable": []}
    graph = load_graph()
    cards, rules = research.cards, research.rules
    # 연구 그래프에 구현 규칙이 없는 유형은 정의만 쓰고, 기준·근거 카드는 "확인하기 어려운 항목"으로 남긴다.
    # (동적 공간 패턴은 K-1에서 O08 규칙과 루미 1.1 코드 출처 LUMI11-1을 넣었다.)
    unavailable = [{"item": f"{label} 구현 기준·근거 카드",
                    "reason": "지식 그래프에 아직 등록되지 않아 정의만 설명할 수 있어요."}
                   for label in labels if label not in rules]
    walks = list(research.walk_rules([label for label in labels if label in rules]))
    expanded = list(dict.fromkeys(research.rules_by_id[path[-1]]["label"] for _, path in walks))
    facts = {}
    links = {}
    # 구현 기준 문장은 지식그래프(K-4)에서: 분석한 엔진 버전의 값, 비교 방향, 출처 성격, 근거 역할을 그대로 쓴다.
    criteria, roles = {}, {}
    if expanded:
        try:
            kg = load_knowledge_graph()
            for label in expanded:
                criteria[label] = wording.criteria_text(kg, label, _engine, rule_id=rules[label]["id"])
                for card_id, used in wording.card_roles(kg, label, _engine).items():
                    known = roles.setdefault(card_id, [])
                    known.extend(u for u in used if u not in known)
        except (KGBackendError, OSError, ValueError) as exc:
            criteria, roles = {}, {}
            unavailable.append({"item": "지식그래프 구현 기준",
                                "reason": f"지식그래프를 읽지 못해 등록된 기준 요약으로 답해요({exc})."})

    def add_card(card):
        cid = card["id"]
        facts[cid] = {k: card[k] for k in ("title", "claim", "condition", "value", "limit", "location", "kind")}
        if criteria:
            facts[cid]["기준 연결"] = roles.get(cid) or ["이 유형의 기준값과 직접 잇지 않은 자료"]
        links[cid] = research.source_link(cid)

    for label in expanded:
        rule = rules[label]
        facts[rule["id"]] = {"유형": label, "기준 성격": rule["kind"], "정의": graph.lookup(label).description,
                              "구현": rule["method"], "조건": criteria.get(label) or rule["bounds"],
                              "한계": rule["limit"]}
        # 구현 규칙은 LUMI 자체 문서라 원문 링크가 없다(옛 Notion 링크는 K-1에서 지웠다).
        links[rule["id"]] = {"title": rule["id"] + " · " + label + " 구현 기준", "url": ""}
        candidates = [cards[c] for c in rule["sources"]]
        candidates.sort(key=lambda c: source_score(question, c, DEFAULT_SOURCE[rule["id"]]), reverse=True)
        for card in candidates[:2]:
            add_card(card)
    passages = pdf["hits"] if pdf else []
    evidence_paths = []

    def add_passage(p):
        pid = p["id"]
        paths = p["paths"]
        facts[pid] = {"자료": p["title"], "PDF 페이지": p["page"], "인쇄 쪽": p["printed"],
                      "절": p["section"], "연결 근거": list(dict.fromkeys(link["card_id"] for link in paths)),
                      "원문": p["body"], "검색 경로": paths}
        evidence_paths.extend({**path, "page": p["page"]} for path in paths)
        url = p["url"] + (f"#page={p['page']}" if p["url"].lower().endswith(".pdf") else "")
        links[pid] = {"title": f"{p['title']} · {p['section']} · PDF {p['page']}쪽 (인쇄 {p['printed']})",
                      "url": url}

    for passage in passages:
        add_passage(passage)
    observations = list(_observations) if _observations is not None else measurement_lines(event) if event else []
    context = {"question": question, "sources": facts, "detected_types": event["risk_types"] if event else [],
               "event_observations": observations, "selected_event": bool(event) and _scope == "event",
               "whole_video": _scope == "video"}
    if _context_only:
        return {"sources": facts, "links": links, "paths": evidence_paths}
    selected = [rules[label]["id"] for label in labels if label in rules]
    text = "\n".join(f"{label} · {graph.lookup(label).description}" for label in labels)
    if not labels:
        text = "질문과 관련된 원문을 찾았어요. 특정 장면의 판정 이유는 장면을 선택하면 함께 확인할 수 있어요."
    detail = event or any(x in question for x in ("기준", "수치", "원리", "횟수", "어떻게", "면적", "왜", "근거", "조건", "간격"))
    if detail and labels:
        for label in expanded:
            if criteria.get(label):
                text += f"\n{label} 구현 기준 ({rules[label]['kind']})\n" + "\n".join(criteria[label])
            else:
                text += f"\n{label} 구현 기준 ({rules[label]['kind']}) · {rules[label]['bounds']}"
        selected = [rules[label]["id"] for label in expanded]
    for label in expanded:
        available = [cards[c] for c in rules[label]["sources"] if c in facts]
        if not available:
            continue
        card = max(available, key=lambda c: source_score(question, c, DEFAULT_SOURCE[rules[label]["id"]]))
        selected.append(card["id"])
        text += f"\n{card['kind']} · {card['claim']}"
        if facts[card["id"]].get("기준 연결"):   # 근거·참고·대조를 구분해 기준의 근거처럼 읽히지 않게 한다(K-4)
            text += f" ({card['id']} · {'; '.join(facts[card['id']]['기준 연결'])})"
    if passages:
        p = passages[0]
        excerpt = p["body"][:250] + ("…" if len(p["body"]) > 250 else "")
        text += f"\n\n검색된 PDF 원문 · {p['title']}, PDF {p['page']}쪽\n“{excerpt}”"
        selected.extend(p["id"] for p in passages)
    mode = "retrieved"
    agent_steps = []
    generation_error = None
    generator = service.rag.generator
    configuration_message = getattr(service, "configuration_message", None)
    if configuration_message:
        generation_error = configuration_message
    elif getattr(generator, "generate_chat", None) and not facts:
        generation_error = "답변에 인용할 근거가 없어 등록된 설명만 보여줘요."
    elif getattr(generator, "generate_chat", None):
        try:
            async with asyncio.timeout(ANSWER_SECONDS):  # The player allows 120 seconds for the whole MCP request.
                service._consume_request()
                options = {cid: cards[cid]["title"] for label in expanded for cid in rules[label]["sources"]}
                review = getattr(generator, "review_chat", None)
                if review and options:
                    decision = await review(context, options)
                else:
                    decision = await generator.generate_chat(context)
                if isinstance(decision, str):
                    if decision not in options:
                        raise RagGenerationError("허용되지 않은 근거 검색 요청입니다.")
                    added = []
                    if decision not in facts:
                        add_card(cards[decision])
                        added.append(decision)
                    if directory is not None:
                        extra = await asyncio.to_thread(
                            retrieve, directory, question, labels, research, card_id=decision,
                            exclude_ids={p["id"] for p in passages},
                        )
                        for passage in extra["hits"] if extra else ():
                            add_passage(passage)
                            added.append(passage["id"])
                    agent_steps.append({"action": "search_evidence", "card_id": decision,
                                        "title": options[decision], "new_source_ids": added})
                    selected.extend(added)
                    context["additional_evidence"] = agent_steps[-1]
                    service._consume_request()
                    decision = await generator.generate_chat(context)
                reply, citations = decision
                # 구간 기록이 있는 답(구간·영상 전체)은 구간이 1개 이상이라 부재 표현을 단서와 함께여도 쓰지 않는다.
                # 유형 설명에는 이 영상의 기록이 없어 조건·일반 문장만 통과한다.
                records = (_segment_count or 1) if event else 0
                if absence_claim(reply, records):
                    raise RagGenerationError(ABSENCE_REJECTED)
                if _scope == "video" and _segment_count and not mentions_count(reply, _segment_count):
                    raise RagGenerationError(f"생성된 답변에 실제 위험 구간 수({_segment_count}개)가 없어 쓰지 않았습니다.")
                selected, text, mode = citations, reply, "generated"
                if review and options:
                    agent_steps.append({"action": "answer"})
        except TimeoutError:
            mode = "fallback"
            generation_error = f"답변 생성 시간이 초과되었습니다({ANSWER_SECONDS}초). 자동 재시도하지 않습니다."
        except (CaptionError, RagGenerationError) as exc:
            mode = "fallback"
            generation_error = str(exc) or "답변 생성에 실패했습니다."
    if directory is not None and pdf is None and not evidence_paths:
        text += "\nPDF 유사도 검색을 사용할 수 없어 등록된 근거 카드로 답했어요."
    if event and _scope == "video":
        heading = "영상 전체 · " + " / ".join(event["risk_types"])
        text = heading + "\n" + text + "\n\n이 영상의 검출 기록\n" + "\n".join(observations)
    elif event:
        heading = f"{event['start_ms']/1000:g}–{event['end_ms']/1000:g}초 · " + " / ".join(event["risk_types"])
        if observations:
            text = heading + "\n" + text + "\n\n이 장면의 검출 기록\n" + "\n".join(observations)
        else:
            text = heading + "\n이 구간에는 유형·시간만 저장돼 있어 실제 측정값은 확인할 수 없어요. " \
                   "원본 영상에서 로컬 위험 분석을 다시 실행하면 측정 기록을 조회할 수 있어요.\n\n" + text
    if safety:
        text = SAFETY_NOTE + "\n\n" + text
    return {"text": text, "mode": mode, "topic": next(iter(named or labels), None),
            "sources": [links[k] for k in dict.fromkeys(selected) if k in links],
            "evidence_paths": evidence_paths, "agent_steps": agent_steps,
            "generation_error": generation_error, "unavailable": unavailable}
