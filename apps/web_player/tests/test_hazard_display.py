"""Shown hazard names (2026-12-08): the engine's types stay in results and requests; what the viewer reads uses the
root's config/hazard_display.json. 교집합 reads "휘도 플래시 + 빠른 장면 전환", 정적·동적 공간 패턴 read "공간 패턴".
"""
import json

from fastapi.testclient import TestClient

from apps.web_player.backend import hazard_chat, hazard_display
from apps.web_player.backend.contracts import B2_HAZARD_TYPES, DangerSegment
from apps.web_player.backend.main import create_app
from test_pipeline_adapter import LUMI10, LUMI11, LUMI12, environment  # noqa: F401  (fixture)


def test_the_table_is_the_roots_one_file():
    root = json.loads(hazard_display.DEFAULT_FILE.read_text(encoding="utf8"))
    assert hazard_display.DEFAULT_FILE.parent.name == "config" and hazard_display.table(LUMI11) == root["default"]
    assert hazard_display.display_types(B2_HAZARD_TYPES[LUMI11], LUMI11) == [
        "휘도 플래시", "빠른 장면 전환", "적색 플래시", "휘도 연장", "적색 연장", "공간 패턴"]
    assert hazard_display.user_text("교집합 · 동적 공간 패턴", LUMI11) == \
        "휘도 플래시 + 빠른 장면 전환(두 유형이 겹친 구간) · 공간 패턴(움직이는 무늬)"


def test_engine_versions_can_differ(tmp_path, monkeypatch):
    table = {"default": {"교집합": {"display": ["휘도 플래시", "빠른 장면 전환"]}},
             "engines": {"lumi-1.0": {"정적 공간 패턴": {"display": ["줄무늬"]}}}}
    (tmp_path / "display.json").write_text(json.dumps(table, ensure_ascii=False), encoding="utf8")
    monkeypatch.setenv("LUMI_HAZARD_DISPLAY_FILE", str(tmp_path / "display.json"))
    assert hazard_display.display_types(["정적 공간 패턴", "교집합"], LUMI10) == ["줄무늬", "휘도 플래시", "빠른 장면 전환"]
    assert hazard_display.display_types(["정적 공간 패턴"], LUMI11) == ["정적 공간 패턴"]


def test_a_missing_table_keeps_engine_names(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMI_HAZARD_DISPLAY_FILE", str(tmp_path / "none.json"))
    assert hazard_display.user_text("교집합", LUMI11) == "교집합"


def test_config_sends_the_table_per_engine(environment, tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        config = client.get("/api/config").json()
    assert set(config["hazard_display"]) == {LUMI10, LUMI11, LUMI12}  # 1.2 shows the same names
    assert config["hazard_display"][LUMI12]["동적 공간 패턴"]["display"] == ["공간 패턴"]
    assert config["hazard_display"][LUMI10]["교집합"]["display"] == ["휘도 플래시", "빠른 장면 전환"]
    # Analysis still runs on the engine's own types.
    assert "교집합" in config["lumi_hazard_types"][LUMI10]


def test_spatial_pattern_question_names_both_pattern_types():
    assert hazard_chat.named_types("공간 패턴이 뭐야?") == ["정적 공간 패턴", "동적 공간 패턴"]
    assert hazard_chat.named_types("정적 공간 패턴 기준은?") == ["정적 공간 패턴"]
    # LUMI 1.0 never checks the moving kind: the notice says which part of 공간 패턴 it is.
    notice = hazard_chat.unchecked_notice("공간 패턴도 있어?", LUMI10)
    shown = hazard_chat.chat_response({"text": "답"}, hazard_chat.ChatPlan("type", {}, notice, model_id=LUMI10))
    assert shown["notices"] == ["루미 1.0은 공간 패턴(움직이는 무늬)을 검사하지 않아요. 이 결과에 없다고 해서 "
                                "그 위험이 없다는 뜻은 아니에요."]


def test_chat_answer_never_shows_the_intersection_name():
    segment = DangerSegment(start=1, end=2, risk="교집합")
    plan = hazard_chat.ChatPlan("segment", {}, ["이 위치에는 교집합 구간도 겹쳐 있어요."], model_id=LUMI11, segment=segment)
    reply = {"text": "교집합 · 기준", "sources": [{"title": "O02 · 교집합 구현 기준", "url": ""}],
             "unavailable": [{"item": "교집합 측정", "reason": "교집합 기록 없음"}]}
    shown = hazard_chat.chat_response(reply, plan)
    assert "교집합" not in json.dumps(shown, ensure_ascii=False)
    assert shown["segment"]["risk"] == "휘도 플래시 + 빠른 장면 전환(두 유형이 겹친 구간)"
    assert shown["text"].startswith("휘도 플래시 + 빠른 장면 전환")
    error = hazard_chat.error_response("timeout", "늦어요.", plan)
    assert "교집합" not in json.dumps(error, ensure_ascii=False)
