"""엔진 유형 → 표시 유형(2026-12-08 결정, config/hazard_display.json).

판정·측정·기준값·근거 연결은 엔진 유형 그대로이고, 챗봇이 사용자에게 보이는 문장에서만
교집합 → "휘도 플래시 + 빠른 장면 전환", 정적·동적 공간 패턴 → "공간 패턴"으로 바꾼다.
"""

import json
from types import SimpleNamespace

import pytest

from core.explanation.hazard_subtitles import display
from core.explanation.hazard_subtitles.chat import answer_question, named_types

NO_GENERATOR = SimpleNamespace(data_dir=None, rag=SimpleNamespace(generator=None))


def shown_json(answer):
    return json.dumps({k: answer[k] for k in ("text", "sources", "unavailable")}, ensure_ascii=False)


def test_table_lists_each_shown_type_once():
    assert display.display_types(["교집합", "휘도 플래시", "정적 공간 패턴", "동적 공간 패턴"]) == [
        "휘도 플래시", "빠른 장면 전환", "공간 패턴"]
    assert display.grouped_types("공간 패턴") == ["정적 공간 패턴", "동적 공간 패턴"]
    once = display.user_text("교집합과 정적 공간 패턴")
    assert once == "휘도 플래시 + 빠른 장면 전환(두 유형이 겹친 구간)과 공간 패턴(정지한 무늬)"
    assert display.user_text(once) == once


def test_engine_version_override(tmp_path, monkeypatch):
    path = tmp_path / "display.json"
    path.write_text(json.dumps({"default": {"교집합": {"display": ["휘도 플래시", "빠른 장면 전환"]}},
                                "engines": {"lumi-1.1": {"교집합": {"display": ["겹침"]}}}},
                               ensure_ascii=False), encoding="utf8")
    monkeypatch.setenv("LUMI_HAZARD_DISPLAY_FILE", str(path))
    assert display.display_types(["교집합"], "lumi-1.0") == ["휘도 플래시", "빠른 장면 전환"]
    assert display.display_types(["교집합"], "lumi-1.1") == ["겹침"]


@pytest.mark.asyncio
async def test_intersection_question_shows_both_criteria_without_the_word():
    answer = display.shown_answer(await answer_question(NO_GENERATOR, "기준이 뭐야?", hazard_types=["교집합"]))
    assert "교집합" not in shown_json(answer)
    # 교집합 구간의 기준은 휘도 플래시(O01)와 빠른 장면 전환(O03)의 기준·근거를 함께 보여준다.
    assert "휘도 플래시 구현 기준" in answer["text"] and "빠른 장면 전환 구현 기준" in answer["text"]
    assert any(s["title"].startswith("O02 · 휘도 플래시 + 빠른 장면 전환") for s in answer["sources"])
    assert answer["topic"] == "교집합"   # 내부 값(다음 질문의 previous_topic)은 엔진 유형 그대로


@pytest.mark.asyncio
async def test_spatial_pattern_question_explains_static_and_dynamic_together():
    assert named_types("공간 패턴 기준이 뭐야?") == ["정적 공간 패턴", "동적 공간 패턴"]
    answer = display.shown_answer(await answer_question(NO_GENERATOR, "공간 패턴 기준이 뭐야?"))
    text = answer["text"]
    assert "정적 공간 패턴" not in shown_json(answer) and "동적 공간 패턴" not in shown_json(answer)
    assert "공간 패턴(정지한 무늬) 구현 기준" in text and "공간 패턴(움직이는 무늬) 구현 기준" in text
    assert "무늬 면적 40% 초과" in text and "무늬 위상 이동 속도 0.5 Hz 이상" in text   # O07·O08 기준값을 함께
    assert answer["unavailable"] == []


@pytest.mark.asyncio
async def test_clarify_lists_shown_types_only():
    answer = display.shown_answer(await answer_question(NO_GENERATOR, "음"))
    assert answer["mode"] == "clarify"
    assert "휘도 플래시, 빠른 장면 전환, 적색 플래시, 휘도 연장, 적색 연장, 공간 패턴" in answer["text"]
    assert "교집합" not in answer["text"]
