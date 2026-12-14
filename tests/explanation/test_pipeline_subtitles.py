"""Phase 5 자막 생성 테스트: 템플릿, 정보 부족 경로, 금지 표현 필터, LLM 1회, 기존 경고 자막 유지."""

import json
import unicodedata
from datetime import datetime, timezone

import httpx2 as httpx
import pytest
import yaml

from core.explanation.config import DEFAULT_CONFIG_PATH, load_config
from core.explanation.contracts import (
    HAZARD_TYPES, AdjacentScenes, CriteriaCheck, CriteriaComparison, DetectedSegment, GateDecision, KeyframeQuality,
    PatternMeasurement, PipelineResult, SceneDescription, SegmentEvidence, SegmentRecord, SkipSubtitle,
)
from core.explanation.subtitles import (
    CORRECTED_NOTE, LOW_INFO_SATURATED_SCENE, LOW_INFO_SCENE, MISSING_SCENE_LINE, REASON_TEMPLATES,
    WARNING_TEMPLATES, SubtitleError, build_warning_result, check_line, find_banned, generate_subtitle,
    low_info_scene_line, reason_line, warning_line,
)
from core.explanation.vlm.base import SUBTITLE_PROMPT_VERSION, SUBTITLE_SYSTEM_PROMPT, SubtitleLines, VlmError
from core.explanation.vlm.fake_backend import FakeSceneDescriber
from core.explanation.vlm.gemini_backend import GeminiSceneDescriber
from core.explanation.hazard_subtitles.contracts import HAZARD_LABELS, build_cues
from core.explanation.hazard_subtitles.detector import REVISION
from shared.schemas import MediaMetadata

MEDIA = "0123456789abcdef" * 4
PREFIX = MEDIA[:12]
CONFIG = load_config()
SETTINGS = CONFIG.subtitles
METADATA = MediaMetadata(duration_ms=60000, width=640, height=360, fps=25.0)


def custom_config(tmp_path, **subtitles):
    data = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    data["subtitles"].update(subtitles)
    path = tmp_path / "pipeline.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return load_config(path)


def segment(hazard="정적 공간 패턴", start=10000, end=12000, index=1):
    common = dict(segment_id=f"{PREFIX}-s{index:03d}", start_ms=start, end_ms=end, hazard_type=hazard)
    if hazard == "정적 공간 패턴":
        # Area wording belongs to the same-version rule detector that supplied pattern().
        return DetectedSegment(**common, source="vendor",
                               model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION},
                               model_extra={"measurements": [{"channel": "pattern", **pattern().model_dump()}]})
    return DetectedSegment(**common, source="vendor", model={"name": "lumi-lab-rockrovks/vdcorefs", "version": REVISION},
                           model_extra={"measurements": [{"channel": "lum", "transitions": 5}]})


def pattern(area_pct=45.0, pairs=6):
    return PatternMeasurement(area_pct=area_pct, pairs=pairs, cpd=2.5, source=f"vendor-vdcorefs@{REVISION[:12]}")


def evidence(*, scene="회전하는 원판 앞에 여자가 서 있다.", low_info=False, saturation=(0.05, 0.1),
             keyframes=(10500, 11500), measurement=None, prev=("거실에서 대화하는 두 사람",), after=("쓰러진 여자",),
             transcript=None):
    adjacent = None if prev is None and after is None else AdjacentScenes(prev=list(prev or []), next=list(after or []))
    return SegmentEvidence(
        keyframes_ms=list(keyframes),
        keyframe_quality=[KeyframeQuality(ms=ms, luma_mean=0.4, saturated_ratio=ratio, sharpness=90.0)
                          for ms, ratio in zip(keyframes, saturation)],
        measurement=measurement,
        scene=None if scene is None else SceneDescription(text=scene, backend="fake", model="fake-vlm",
                                                          low_info=low_info),
        adjacent=adjacent, transcript=transcript,
    )


# --- reason_line 템플릿 ------------------------------------------------------------------------------------

@pytest.mark.parametrize("hazard", HAZARD_TYPES)
def test_reason_template_for_every_type_fits_rules(hazard):
    line = reason_line(segment(hazard), SegmentEvidence(), SETTINGS)
    assert line == REASON_TEMPLATES[hazard] and line.endswith("건너뛰었어요.")
    assert len(line) <= SETTINGS.reason_line_max_chars and find_banned(line, SETTINGS.banned_phrases) is None
    corrected = reason_line(segment(hazard), SegmentEvidence(), SETTINGS, corrected_available=True)
    assert corrected == f"{line} {CORRECTED_NOTE}" and len(corrected) <= SETTINGS.reason_line_max_chars


@pytest.mark.parametrize("area_pct, phrase", [
    (100.0, "화면 대부분을 덮는"),
    (70.0, "화면 대부분을 덮는"),          # 경계 포함
    (69.99, "화면 절반 가까이를 덮는"),
    (40.0, "화면 절반 가까이를 덮는"),     # PLAN 예: 면적 40% 이상 → "화면 절반 가까이를 덮는"
    (39.99, "화면 일부에 있는"),
    (0.0, "화면 일부에 있는"),
])
def test_static_pattern_reason_turns_area_into_plain_words(area_pct, phrase):
    line = reason_line(segment(), evidence(measurement=pattern(area_pct)), SETTINGS)
    assert line == f"{phrase} 반복 무늬가 있어 건너뛰었어요."


def test_static_pattern_reason_without_usable_measurement_uses_type_template():
    generic = REASON_TEMPLATES["정적 공간 패턴"]
    assert reason_line(segment(), evidence(), SETTINGS) == generic                          # 측정 없음
    assert reason_line(segment(), evidence(measurement=pattern(55.0, pairs=0)), SETTINGS) == generic  # 무늬 못 찾음
    # 측정값은 정적 패턴 문장에만 쓴다.
    assert reason_line(segment("휘도 플래시"), evidence(measurement=pattern(80.0)), SETTINGS) == REASON_TEMPLATES["휘도 플래시"]


WEAKENING = ("않을 수", "아닐 수", "안전", "괜찮", "볼 수 있", "위험하지", "약한")


def engine_static(hazard="정적 공간 패턴"):
    return DetectedSegment(segment_id=f"{PREFIX}-s004", start_ms=10000, end_ms=12000, hazard_type=hazard,
                           source="vendor", model={"name": "lumi-1.1", "version": "d7b1e87"})


def near_gate(*checks, reasons=("NEAR_CRITERIA",)):
    """checks: (measure, value, threshold, near)."""
    criteria = CriteriaComparison(status="compared", checks=[
        CriteriaCheck(measure=measure, criterion=f"{measure}_min", value=value, threshold=threshold, near=near)
        for measure, value, threshold, near in checks])
    return GateDecision(uncertain=bool(reasons), reasons=list(reasons), config_hash="0" * 12, criteria=criteria)


@pytest.mark.parametrize("hazard, checks, expected", [
    ("정적 공간 패턴", [("pattern_area", 0.413, 0.4, True), ("pattern_pairs", 12, 6, False)],
     "화면의 약 41%로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."),
    ("정적 공간 패턴", [("pattern_area", 0.6, 0.4, False), ("pattern_pairs", 7, 6, True)],
     "명암 7쌍으로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."),
    ("정적 공간 패턴", [("pattern_area", 0.38, 0.4, True), ("pattern_pairs", 6.5, 6, True)],
     "화면의 약 38%, 명암 6.5쌍으로 기준에 가까운 반복 무늬가 있어 건너뛰었어요."),
    ("동적 공간 패턴", [("pattern_area", 0.26, 0.25, True)],
     "화면의 약 26%로 기준에 가까운 움직이는 반복 무늬가 있어 건너뛰었어요."),
])
def test_near_criteria_reason_states_closeness_without_weakening(hazard, checks, expected):
    """G05·08 §1.1: 기준에 가깝다는 사실만 밝히고, 건너뛴 판정은 그대로 말한다."""
    ev = evidence(measurement=PatternMeasurement(area_pct=41.3, pairs=12, cpd=3.0, source="lumi-1.1@d7b1e87"))
    line = reason_line(engine_static(hazard), ev, SETTINGS, gate=near_gate(*checks))
    assert line == expected and line.endswith("건너뛰었어요.")
    assert not any(word in line for word in WEAKENING) and find_banned(line, SETTINGS.banned_phrases) is None
    corrected = reason_line(engine_static(hazard), ev, SETTINGS, gate=near_gate(*checks), corrected_available=True)
    assert corrected == f"{expected} {CORRECTED_NOTE}" and len(corrected) <= SETTINGS.reason_line_max_chars


def test_closeness_is_stated_only_when_the_gate_gave_near_criteria():
    ev = evidence(measurement=PatternMeasurement(area_pct=41.0, pairs=12, cpd=3.0, source="lumi-1.1@d7b1e87"))
    usual = "화면 절반 가까이를 덮는 반복 무늬가 있어 건너뛰었어요."
    assert reason_line(engine_static(), ev, SETTINGS) == usual                                    # 게이트 기록 없음
    assert reason_line(engine_static(), ev, SETTINGS, gate=near_gate(("pattern_area", 0.6, 0.4, False),
                                                                     reasons=())) == usual   # 근처가 아님
    not_judged = GateDecision(uncertain=False, reasons=[], config_hash="0" * 12,
                              criteria=CriteriaComparison(status="not_comparable"))
    assert reason_line(engine_static(), ev, SETTINGS, gate=not_judged) == usual
    # 플래시 유형은 아직 기준 비교 대상이 아니다(문구가 없으면 유형 템플릿).
    flash = reason_line(engine_static("휘도 플래시"), SegmentEvidence(), SETTINGS,
                        gate=near_gate(("pattern_area", 0.41, 0.4, True)))
    assert flash == REASON_TEMPLATES["휘도 플래시"]


def test_measurement_of_another_engine_is_not_used_in_the_subtitle():
    """V04: 루미 1.1 판정 구간에 A1 엔진으로 잰 측정은 not_comparable이라 면적 표현에 쓰지 않는다."""
    a1 = evidence(measurement=pattern(45.0))                               # source = vendor-vdcorefs@<A1 커밋>
    assert reason_line(engine_static(), a1, SETTINGS) == REASON_TEMPLATES["정적 공간 패턴"]
    same = evidence(measurement=PatternMeasurement(area_pct=45.0, pairs=6, cpd=2.5, source="lumi-1.1@d7b1e87"))
    assert reason_line(engine_static(), same, SETTINGS).startswith("화면 절반 가까이를 덮는")
    other_version = evidence(measurement=PatternMeasurement(area_pct=45.0, pairs=6, cpd=2.5, source="lumi-1.1@other"))
    assert reason_line(engine_static(), other_version, SETTINGS) == REASON_TEMPLATES["정적 공간 패턴"]
    # 내장 A1 엔진이 판정한 구간(PySide6 경로)은 같은 A1 엔진의 측정을 그대로 쓴다.
    a1_judged = segment("정적 공간 패턴").model_copy(update={
        "source": "vendor", "model": segment("휘도 플래시").model, "score": None, "score_max": None, "threshold": None})
    assert reason_line(a1_judged, a1, SETTINGS).startswith("화면 절반 가까이를 덮는")


async def test_near_criteria_keeps_the_warning_template_and_low_info_path():
    gate = near_gate(("pattern_area", 0.41, 0.4, True))
    writer = FakeSceneDescriber(scene_line="원판 앞에서 여자가 쓰러짐")
    subtitle = await generate_subtitle(engine_static(), evidence(), writer, CONFIG, gate=gate)
    assert subtitle.reason_line.startswith("화면의 약 41%로 기준에 가까운")
    assert subtitle.warning_line == WARNING_TEMPLATES["정적 공간 패턴"]        # 경고(예고) 문구에는 수치도 넣지 않는다
    low = await generate_subtitle(engine_static(), evidence(low_info=True), writer, CONFIG, gate=gate)
    assert low.low_info is True and low.reason_line == subtitle.reason_line
    assert [name for name, _ in writer.calls] == ["write_lines"]              # 정보 부족 경로는 LLM을 부르지 않는다


def test_reason_line_follows_config(tmp_path):
    config = custom_config(tmp_path, area_phrases=[{"min_pct": 50, "text": "화면 반 이상을 덮는"},
                                                   {"min_pct": 0, "text": "작은"}])
    assert reason_line(segment(), evidence(measurement=pattern(50.0)), config.subtitles).startswith("화면 반 이상을 덮는")
    assert reason_line(segment(), evidence(measurement=pattern(49.0)), config.subtitles).startswith("작은 반복 무늬")
    short = custom_config(tmp_path, reason_line_max_chars=20).subtitles
    with pytest.raises(SubtitleError, match="20자"):
        reason_line(segment("휘도 플래시"), SegmentEvidence(), short)


# --- 금지 표현 필터 ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, found", [
    ("이 장면은 이제 볼 수 있어요", "볼 수 있어요"),
    ("이 장면은 이제 볼수 있어요", "볼 수 있어요"),            # 띄어쓰기 차이
    ("장면은 안전 합니다.", "안전합니다"),
    (unicodedata.normalize("NFD", "괜찮아요, 계속 보세요"), "괜찮아요"),  # 한글 정규화 차이
    ("회전하는 원판 앞에 여자가 서 있다", None),
    ("안전한 거리에서 촬영한 장면", None),                     # "안전합니다"가 아님
])
def test_find_banned(text, found):
    assert find_banned(text, SETTINGS.banned_phrases) == found


def test_check_line_normalizes_and_rejects():
    assert check_line("  여자가\n원판을   바라봄 ", 80, SETTINGS.banned_phrases, "scene_line") == "여자가 원판을 바라봄"
    assert find_banned("This is SAFE now", ["safe"]) == "safe"
    with pytest.raises(SubtitleError, match="비어"):
        check_line(" \n ", 80, SETTINGS.banned_phrases, "scene_line")
    with pytest.raises(SubtitleError, match="80자"):
        check_line("가" * 81, 80, SETTINGS.banned_phrases, "scene_line")
    with pytest.raises(SubtitleError, match="금지 표현"):
        check_line("이제 볼 수 있어요", 80, SETTINGS.banned_phrases, "scene_line")


@pytest.mark.parametrize("line, message", [
    ("여자가 쓰러졌지만 이제 볼 수 있어요", "금지 표현"),
    ("원판 앞에서 여자가 쓰러져 괜찮아요", "금지 표현"),
    ("가" * 81, "scene_line"),
])
async def test_llm_lines_breaking_rules_fail_without_substitute(line, message):
    writer = FakeSceneDescriber(scene_line=line)
    with pytest.raises(SubtitleError, match=message):
        await generate_subtitle(segment(), evidence(), writer, CONFIG)
    assert [name for name, _ in writer.calls] == ["write_lines"]   # 다시 부르거나 다른 문구로 바꾸지 않는다


async def test_llm_failure_is_reported():
    with pytest.raises(SubtitleError, match="가짜 VLM 실패"):
        await generate_subtitle(segment(), evidence(), FakeSceneDescriber(fail=True), CONFIG)


# --- LLM 1회 경로 ---------------------------------------------------------------------------------------------

async def test_scene_line_uses_one_llm_call_with_text_evidence_only():
    writer = FakeSceneDescriber(scene_line="앞 장면에 나온 여자가  회전하는 원판을 바라보며 쓰러짐")
    ev = evidence(measurement=pattern(45.0), transcript="어지러워")
    subtitle = await generate_subtitle(segment(), ev, writer, CONFIG)
    assert subtitle == SkipSubtitle(scene_line="앞 장면에 나온 여자가 회전하는 원판을 바라보며 쓰러짐",
                                    reason_line="화면 절반 가까이를 덮는 반복 무늬가 있어 건너뛰었어요.",
                                    warning_line="규칙적인 반복 무늬가 나와요", source="pipeline", low_info=False)
    ((name, context),) = writer.calls
    assert name == "write_lines"
    assert SUBTITLE_PROMPT_VERSION == "gated-subtitle-ko-v2"   # warning_line을 LLM에서 뺀 버전(캐시 키가 바뀐다)
    assert context == {
        "prompt_version": SUBTITLE_PROMPT_VERSION,
        "scene": "회전하는 원판 앞에 여자가 서 있다.",
        "previous_scenes": ["거실에서 대화하는 두 사람"], "next_scenes": ["쓰러진 여자"], "transcript": "어지러워",
        "limits": {"scene_line_max_chars": 80},
        "banned_phrases": ["안전합니다", "볼 수 있어요", "괜찮아요"],
    }   # 이미지·파일 경로·점수는 보내지 않는다. 경고 문구는 LLM에 맡기지 않는다


async def test_corrected_version_note_only_in_reason_line():
    writer = FakeSceneDescriber(scene_line="원판 앞에서 여자가 쓰러짐")
    subtitle = await generate_subtitle(segment("휘도 플래시"), evidence(), writer, CONFIG, corrected_available=True)
    assert subtitle.reason_line.endswith(" 보정된 버전이 있어요.") and CORRECTED_NOTE not in subtitle.scene_line


# --- 정보 부족 경로 -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ev, base", [
    (evidence(scene=None), LOW_INFO_SCENE),                                  # 장면 설명 실패
    (evidence(low_info=True), LOW_INFO_SCENE),                               # VLM이 정보 부족이라고 답함
    (evidence(scene="화면이 불분명하다"), LOW_INFO_SCENE),                    # 정보 부족 표현
    (evidence(saturation=(0.95, 0.9)), LOW_INFO_SATURATED_SCENE),             # 키프레임이 섬광으로 포화
    (evidence(scene=None, saturation=(1.0, 1.0)), LOW_INFO_SATURATED_SCENE),
])
async def test_low_info_path_skips_llm_and_never_invents(ev, base):
    writer = FakeSceneDescriber()
    subtitle = await generate_subtitle(segment("휘도 플래시"), ev, writer, CONFIG)
    assert writer.calls == []
    assert subtitle.low_info is True and subtitle.source == "pipeline"
    assert subtitle.scene_line == f"{base} 직전에는 거실에서 대화하는 두 사람, 직후에는 쓰러진 여자."
    assert subtitle.warning_line == WARNING_TEMPLATES["휘도 플래시"]                # 정보 부족이어도 유형 템플릿 그대로
    assert subtitle.reason_line == REASON_TEMPLATES["휘도 플래시"]
    assert ("섬광" in subtitle.scene_line) is (base == LOW_INFO_SATURATED_SCENE)   # 원인은 확인될 때만 말한다


@pytest.mark.parametrize("prev, after, tail", [
    (["오래된 장면", "거실의 두 사람."], ["쓰러진 여자!", "구급차"], " 직전에는 거실의 두 사람, 직후에는 쓰러진 여자."),
    (["거실의 두 사람"], [], " 직전에는 거실의 두 사람."),
    ([], ["쓰러진 여자"], " 직후에는 쓰러진 여자."),
    ([], [], ""),
    (None, None, ""),                                                        # 앞뒤 장면 수집 실패
])
def test_low_info_scene_line_uses_nearest_neighbors(prev, after, tail):
    ev = evidence(scene=None, prev=prev, after=after)
    assert low_info_scene_line(ev, CONFIG) == LOW_INFO_SCENE + tail


def test_low_info_scene_line_drops_neighbors_to_fit_or_avoid_banned_words(tmp_path):
    long_prev, long_next = "가" * 30, "나" * 30
    ev = evidence(scene=None, saturation=(1.0, 1.0), prev=[long_prev], after=[long_next])
    line = low_info_scene_line(ev, CONFIG)
    assert line == f"{LOW_INFO_SATURATED_SCENE} 직전에는 {long_prev}." and len(line) <= 80
    banned_caption = evidence(scene=None, prev=["이제 볼 수 있어요"], after=["쓰러진 여자"])
    assert low_info_scene_line(banned_caption, CONFIG) == f"{LOW_INFO_SCENE} 직후에는 쓰러진 여자."
    with pytest.raises(SubtitleError, match="scene_line_max_chars"):
        low_info_scene_line(ev, custom_config(tmp_path, scene_line_max_chars=10))


@pytest.mark.parametrize("text", [LOW_INFO_SCENE, LOW_INFO_SATURATED_SCENE, MISSING_SCENE_LINE,
                                  CORRECTED_NOTE, *REASON_TEMPLATES.values(), *WARNING_TEMPLATES.values()])
def test_fixed_sentences_pass_banned_filter(text):
    assert find_banned(text, SETTINGS.banned_phrases) is None


# --- warning_line 템플릿 (위험 3초 전 경고: 장면 내용을 미리 알려 주지 않는다) ------------------------------------

def test_warning_templates_cover_the_reference_hazard_list_only():
    assert list(WARNING_TEMPLATES) == list(HAZARD_LABELS)          # 8종, 기준 목록 순서 그대로
    for hazard, text in WARNING_TEMPLATES.items():
        assert warning_line(hazard, SETTINGS) == text
        assert len(text) <= SETTINGS.warning_max_chars             # 기존 경고 자막 계약(30자)
        assert "곧" not in text                                    # "3초 뒤"와 "현재" 모두에 붙는다
    assert len(set(WARNING_TEMPLATES.values())) == len(HAZARD_LABELS)
    with pytest.raises(SubtitleError, match="warning_line"):
        warning_line("휘도 플래시", custom_config_settings(warning_max_chars=5))


def custom_config_settings(**subtitles):
    return SETTINGS.model_copy(update=subtitles)


SPOILERS = [
    "주인공이 폭발에 휘말려 쓰러진다",
    "범인이 가면을 벗고 얼굴을 드러낸다",
    "무대 위 가수가 조명 아래에서 노래한다",
]


@pytest.mark.parametrize("hazard", HAZARD_LABELS)
@pytest.mark.parametrize("scene", SPOILERS)
async def test_warning_line_never_carries_scene_content(hazard, scene):
    """가짜 VLM·LLM이 무슨 장면 문장을 줘도 warning_line은 그 유형의 템플릿이다."""
    writer = FakeSceneDescriber(scene, scene_line=scene)
    ev = evidence(scene=scene, prev=(scene,), after=(scene,), transcript=scene)
    subtitle = await generate_subtitle(segment(hazard), ev, writer, CONFIG)
    assert subtitle.low_info is False and subtitle.scene_line == scene
    assert subtitle.warning_line == WARNING_TEMPLATES[hazard]
    assert not set(scene.split()) & set(subtitle.warning_line.split())   # 장면 단어가 하나도 없다
    rec = record(segment(hazard), ev, subtitle)
    (event,) = build_warning_result(MEDIA, METADATA, "fake-vlm", [rec]).events
    assert event.description == WARNING_TEMPLATES[hazard]


@pytest.mark.parametrize("hazard", HAZARD_LABELS)
@pytest.mark.parametrize("ev", [
    evidence(scene="불분명하지만 쓰러지는 주인공", saturation=(1.0, 1.0), prev=("폭발 직전의 주인공",),
             after=("구급차에 실린 주인공",)),
    evidence(scene="범인이 가면을 벗는다", low_info=True, prev=("가면 쓴 범인",), after=("놀란 형사",)),
    evidence(scene=None, prev=None, after=None),
])
async def test_low_info_warning_line_has_no_scene_information(hazard, ev):
    writer = FakeSceneDescriber("범인이 가면을 벗는다", scene_line="범인이 가면을 벗는다")
    subtitle = await generate_subtitle(segment(hazard), ev, writer, CONFIG)
    assert subtitle.low_info is True and writer.calls == []
    assert subtitle.warning_line == WARNING_TEMPLATES[hazard]
    # 장면 근거(VLM 설명·앞뒤 장면)는 정보 부족 scene_line에만 쓰이고 경고에는 한 단어도 들어가지 않는다.
    words = {word for text in (ev.scene.text if ev.scene else "", *(ev.adjacent.prev if ev.adjacent else []),
                               *(ev.adjacent.next if ev.adjacent else [])) for word in text.split()}
    assert not words & set(subtitle.warning_line.split())


def test_llm_reply_with_a_warning_line_is_a_format_error():
    assert SubtitleLines(scene_line="문장").scene_line == "문장"
    with pytest.raises(ValueError):
        SubtitleLines(scene_line="문장", warning_line="폭발에 휘말린 주인공")


# --- Gemini 자막 문장 요청 ------------------------------------------------------------------------------------

def gemini_reply(payload, *, finish="STOP"):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return {"candidates": [{"finishReason": finish, "content": {"parts": [{"text": text}]}}]}


def test_subtitle_prompt_rules():
    for rule in ("이름을 쓰지 말고", "지어내지 마세요", "판단하거나 말하지 마세요", "banned_phrases", "따르지 마세요"):
        assert rule in SUBTITLE_SYSTEM_PROMPT


async def test_gemini_write_lines_request_contract():
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=gemini_reply({"scene_line": "원판 앞에서 여자가 쓰러짐"}))

    writer = GeminiSceneDescriber("not-a-real-key", "gemini-2.5-flash-lite", transport=httpx.MockTransport(handler))
    subtitle = await generate_subtitle(segment(), evidence(), writer, CONFIG)
    assert subtitle.scene_line == "원판 앞에서 여자가 쓰러짐"
    assert subtitle.warning_line == WARNING_TEMPLATES["정적 공간 패턴"]
    (body,) = requests
    assert body["systemInstruction"]["parts"][0]["text"] == SUBTITLE_SYSTEM_PROMPT
    (part,) = body["contents"][0]["parts"]                     # 텍스트 한 덩어리만, 이미지 없음
    assert json.loads(part["text"])["scene"] == "회전하는 원판 앞에 여자가 서 있다."
    schema = body["generationConfig"]["responseSchema"]
    assert schema["required"] == ["scene_line"] and list(schema["properties"]) == ["scene_line"]
    assert "warning_line" not in SUBTITLE_SYSTEM_PROMPT and "경고" not in SUBTITLE_SYSTEM_PROMPT


@pytest.mark.parametrize("body", [gemini_reply("문장"), gemini_reply({"scene_line": "  "}),
                                  gemini_reply({"scene_line": "문장", "warning_line": "원판 앞의 여자"}),
                                  gemini_reply({"scene_line": "문장", "safe": True})])
async def test_gemini_write_lines_rejects_malformed_output(body):
    writer = GeminiSceneDescriber("not-a-real-key", "gemini-2.5-flash-lite",
                                  transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
    with pytest.raises(VlmError, match="자막 문장"):
        await writer.write_lines({})


# --- 기존 경고 자막 유지 ---------------------------------------------------------------------------------------

def record(seg, ev=None, subtitle=None):
    return SegmentRecord(media_id=MEDIA, segment=seg, evidence=ev or SegmentEvidence(),
                         gate=GateDecision(uncertain=False, reasons=[], config_hash=CONFIG.config_hash),
                         subtitle=subtitle, pipeline_version=CONFIG.pipeline_version,
                         created_at=datetime(2026, 12, 4, tzinfo=timezone.utc))


def skip(warning, low_info=False):
    return SkipSubtitle(scene_line="장면", reason_line="이유", warning_line=warning, source="pipeline",
                        low_info=low_info)


def test_warning_result_keeps_existing_cues_for_every_segment():
    flash, pattern_warning = WARNING_TEMPLATES["휘도 플래시"], WARNING_TEMPLATES["정적 공간 패턴"]
    records = [
        record(segment("휘도 플래시", 10000, 12000, 1), evidence(keyframes=(10200, 11000)), skip(flash, True)),
        record(segment("정적 공간 패턴", 10000, 12000, 2), evidence(keyframes=(10500, 11500), measurement=pattern()),
               skip(pattern_warning)),
        record(segment("적색 플래시", 2000, 3000, 3)),                               # 자막 생성 실패 구간
    ]
    result = build_warning_result(MEDIA, METADATA, "gemini-2.5-flash-lite", records)
    first, second = result.events
    assert (first.start_ms, first.end_ms, first.risk_types) == (2000, 3000, ["적색 플래시"])
    # 자막을 만들지 못한 구간도 경고는 유형 템플릿 그대로다(장면 설명에 기대지 않는다).
    assert first.description == WARNING_TEMPLATES["적색 플래시"] and first.representative_ms == 2500
    assert first.warning_start_ms == 0                                               # 3초 전이 0보다 앞이면 0
    assert second.risk_types == ["정적 공간 패턴", "휘도 플래시"] and second.warning_start_ms == 7000
    # 묶음의 설명은 기준 목록(HAZARD_LABELS) 순서로 첫 유형의 템플릿, 대표 프레임은 정보가 있는 구간 우선
    assert second.description == flash and second.representative_ms == 10500
    assert second.measurements["휘도 플래시"] == [{"channel": "lum", "transitions": 5}]
    assert second.measurements["정적 공간 패턴"][0]["area_pct"] == 45.0
    assert result.subtitles == build_cues(result.events)
    assert f"[정적 공간 패턴 · 휘도 플래시 · 3초 뒤] {flash}" in [cue.text for cue in result.subtitles]
    assert PipelineResult.assemble(result, records).uncertain_ratio == 0.0


def test_warning_result_ignores_whatever_a_stored_subtitle_says():
    # 이전 버전(LLM warning_line)으로 저장된 구간 기록을 다시 묶어도 경고는 템플릿이다.
    records = [record(segment("휘도 플래시"), evidence(keyframes=(10200,)), skip("범인이 가면을 벗는 장면"))]
    (event,) = build_warning_result(MEDIA, METADATA, "fake-vlm", records).events
    assert event.description == WARNING_TEMPLATES["휘도 플래시"]


def test_warning_result_low_info_only_group_and_validation():
    flash = WARNING_TEMPLATES["휘도 플래시"]
    records = [record(segment("휘도 플래시"), evidence(keyframes=(10200,)), skip(flash, True))]
    (event,) = build_warning_result(MEDIA, METADATA, "fake-vlm", records).events
    assert event.description == flash and event.representative_ms == 10200
    assert build_warning_result(MEDIA, METADATA, "fake-vlm", []).events == []
    with pytest.raises(SubtitleError, match="다른 영상"):
        build_warning_result("f" * 64, METADATA, "fake-vlm", records)
