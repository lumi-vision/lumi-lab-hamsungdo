import copy

import pytest
import yaml
from pydantic import ValidationError

from core.explanation.config import (
    CNN_PROFILE_PATH, CNN_TRIGGERS, DEFAULT_CONFIG_PATH, ConfigError, apply_profile, config_hash_of, load_config,
)
from core.explanation.contracts import HAZARD_TYPES, REASON_CODES

DELETE = object()


def default_data() -> dict:
    return yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))


def cnn_data() -> dict:
    """기본 설정에 CNN 확장 프로필을 덮어쓴 내용."""
    return apply_profile(default_data(), yaml.safe_load(CNN_PROFILE_PATH.read_text(encoding="utf-8")))


def write_config(tmp_path, data: dict, name="pipeline.yaml"):
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def changed(keys: tuple, value, data: dict | None = None) -> dict:
    data = copy.deepcopy(data if data is not None else default_data())
    target = data
    for key in keys[:-1]:
        target = target[key]
    if value is DELETE:
        del target[keys[-1]]
    else:
        target[keys[-1]] = value
    return data


# --- V2.5 기본 설정 ---------------------------------------------------------------------------------------

def test_default_config_loads_with_documented_values():
    config = load_config()
    assert config.pipeline_version == "gated-v1"
    assert set(config.detector_sources) == set(HAZARD_TYPES)
    # V2.5(docs/spec 02 §3, 08 §1): 8종 모두 규칙 엔진 판정, 켜는 트리거는 VLM_LOW_INFO와 NEAR_CRITERIA.
    assert set(config.detector_sources.values()) == {"vendor"} and config.cnn_hazard_types() == []
    assert config.uncertainty_gate.enabled == ["VLM_LOW_INFO", "NEAR_CRITERIA"]
    assert config.uncertainty_gate.VLM_LOW_INFO.luma_saturated_ratio == 0.9
    near = config.uncertainty_gate.NEAR_CRITERIA
    assert near.relative_margin == 0.1 and near.types == ["정적 공간 패턴", "동적 공간 패턴"]   # 08 §1.1 예
    assert config.subtitles.warning_max_chars == 30
    assert config.agent.enabled is False
    assert config.config_hash == config_hash_of(DEFAULT_CONFIG_PATH.read_bytes())
    assert len(config.config_hash) == 12


def test_default_config_has_no_cnn_settings():
    """CNN 설정(cnn 탐지기, Grad-CAM, CNN 트리거 기준값, 그 보강 도구 순서)은 기본 설정에 없다."""
    config = load_config()
    assert config.cnn is None and config.evidence.gradcam is None
    assert all(getattr(config.uncertainty_gate, code) is None for code in CNN_TRIGGERS)
    # NEAR_CRITERIA는 측정이 비어 있을 때만 measure_pattern(05 §2.1). 해결 개념이 없어 다른 도구는 없다.
    assert config.agent.priorities == {"VLM_LOW_INFO": ["corrected_frames", "median_composite", "adjacent_scenes",
                                                        "transcript"],
                                       "NEAR_CRITERIA": ["measure_pattern"]}
    data = default_data()     # 파일 자체에도 키가 없다(기본값으로 숨긴 것이 아니다)
    assert "cnn" not in data and "gradcam" not in data["evidence"]
    assert not set(CNN_TRIGGERS) & set(data["uncertainty_gate"]) and not set(CNN_TRIGGERS) & set(data["agent"]["priorities"])
    assert "cnn" not in data["detector_sources"].values()
    assert set(CNN_TRIGGERS) | {"VLM_LOW_INFO", "NEAR_CRITERIA"} == set(REASON_CODES)


def test_cnn_triggers_and_sources_need_the_cnn_profile(tmp_path):
    with pytest.raises(ConfigError, match="pipeline.cnn.yaml") as info:
        load_config(write_config(tmp_path, changed(("uncertainty_gate", "enabled"), ["SCORE_MARGIN", "VLM_LOW_INFO"])))
    assert "SCORE_MARGIN" in str(info.value)
    with pytest.raises(ConfigError, match="pipeline.cnn.yaml") as info:
        load_config(write_config(tmp_path, changed(("detector_sources", "정적 공간 패턴"), "cnn"), "cnn-source.yaml"))
    assert "정적 공간 패턴" in str(info.value)


# --- CNN 확장 프로필 --------------------------------------------------------------------------------------

def test_cnn_profile_restores_cnn_settings():
    base, config = load_config(), load_config(profiles=[CNN_PROFILE_PATH])
    assert config.cnn_hazard_types() == ["정적 공간 패턴"]
    assert all(config.detector_sources[name] == "vendor" for name in HAZARD_TYPES if name != "정적 공간 패턴")
    assert config.cnn.score_class == "정적 공간 패턴" and config.cnn.gradcam_layer == "layer1"
    assert config.cnn.class_names[0] == "안전" and len(config.cnn.class_names) == 8
    assert config.cnn.threshold == 0.5 and config.evidence.gradcam.region_threshold == 0.5
    assert config.uncertainty_gate.enabled == ["SCORE_MARGIN", "VLM_LOW_INFO", "NEAR_CRITERIA"]
    assert config.uncertainty_gate.NEAR_CRITERIA == base.uncertainty_gate.NEAR_CRITERIA
    assert config.uncertainty_gate.SCORE_MARGIN.margin == 0.1
    assert config.uncertainty_gate.TEMPORAL_FLIP.min_crossings == 2
    assert config.uncertainty_gate.EXPLANATION_MISMATCH.min_bbox_overlap == 0.1
    assert config.uncertainty_gate.OOD.percentile == 95
    # 매핑은 합쳐지므로 기본 설정의 값은 그대로 남는다.
    assert config.uncertainty_gate.VLM_LOW_INFO == base.uncertainty_gate.VLM_LOW_INFO
    assert config.agent.priorities["VLM_LOW_INFO"] == base.agent.priorities["VLM_LOW_INFO"]
    assert set(config.agent.priorities) == set(REASON_CODES)
    assert config.subtitles == base.subtitles and config.vlm == base.vlm
    # 해시는 기본 설정과 프로필을 함께 본다.
    expected = config_hash_of(DEFAULT_CONFIG_PATH.read_bytes(), CNN_PROFILE_PATH.read_bytes())
    assert config.config_hash == expected != base.config_hash


def test_cnn_profile_cannot_be_used_alone():
    with pytest.raises(ConfigError, match="설정 값이 올바르지 않습니다"):
        load_config(CNN_PROFILE_PATH)


def test_apply_profile_merges_mappings_and_replaces_lists():
    base = {"a": {"x": 1, "y": [1, 2]}, "b": 1, "c": {"k": 1}}
    profile = {"a": {"y": [3], "z": 2}, "b": {"new": 1}, "d": 4}
    assert apply_profile(base, profile) == {"a": {"x": 1, "y": [3], "z": 2}, "b": {"new": 1}, "c": {"k": 1}, "d": 4}
    assert base == {"a": {"x": 1, "y": [1, 2]}, "b": 1, "c": {"k": 1}}     # 원본은 바꾸지 않는다


def test_config_hash_ignores_line_endings_but_tracks_values(tmp_path):
    raw = DEFAULT_CONFIG_PATH.read_bytes().replace(b"\r\n", b"\n")
    lf, crlf = tmp_path / "lf.yaml", tmp_path / "crlf.yaml"
    lf.write_bytes(raw)
    crlf.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert load_config(lf).config_hash == load_config(crlf).config_hash == load_config().config_hash
    edited = tmp_path / "edited.yaml"
    edited.write_bytes(raw.replace(b"luma_saturated_ratio: 0.9", b"luma_saturated_ratio: 0.85"))
    assert load_config(edited).uncertainty_gate.VLM_LOW_INFO.luma_saturated_ratio == 0.85
    assert load_config(edited).config_hash != load_config().config_hash
    # 프로필도 줄바꿈과 무관하고 값 변경은 반영한다.
    profile = CNN_PROFILE_PATH.read_bytes().replace(b"\r\n", b"\n")
    profile_lf, profile_crlf, profile_edited = (tmp_path / f"{name}.cnn.yaml" for name in ("lf", "crlf", "edited"))
    profile_lf.write_bytes(profile)
    profile_crlf.write_bytes(profile.replace(b"\n", b"\r\n"))
    profile_edited.write_bytes(profile.replace(b"threshold: 0.5", b"threshold: 0.55"))
    with_profile = load_config(profiles=[CNN_PROFILE_PATH]).config_hash
    assert load_config(profiles=[profile_lf]).config_hash == load_config(profiles=[profile_crlf]).config_hash == with_profile
    assert load_config(profiles=[profile_edited]).cnn.threshold == 0.55
    assert load_config(profiles=[profile_edited]).config_hash != with_profile


def test_config_is_immutable():
    config = load_config()
    with pytest.raises(ValidationError):
        config.uncertainty_gate.VLM_LOW_INFO.luma_saturated_ratio = 0.1
    with pytest.raises(ValidationError):
        load_config(profiles=[CNN_PROFILE_PATH]).cnn.threshold = 0.9


# --- 잘못된 값 (모든 키를 검사하도록 기본 설정 + CNN 프로필 내용에서 바꾼다) ---------------------------------------

@pytest.mark.parametrize("keys,value,where", [
    (("cnn", "threshold"), 1.5, "cnn.threshold"),
    (("cnn", "threshold"), 0, "cnn.threshold"),
    (("cnn", "threshold"), "0.5", "cnn.threshold"),          # 문자열을 숫자로 바꿔 주지 않는다
    (("cnn", "segment_score"), "max", "cnn.segment_score"),
    (("cnn", "score_class"), "안전", "cnn.score_class"),
    (("cnn", "weights_env"), "lumi weights", "cnn.weights_env"),
    (("cnn", "class_names"), ["안전", "정적 공간 패턴", "정적 공간 패턴"], "cnn.class_names"),
    (("cnn", "class_names"), ["안전", "줄무늬"], "cnn"),
    (("cnn", "sample_fps"), -5, "cnn.sample_fps"),
    (("cnn",), DELETE, "cnn"),                                # cnn으로 판정하는 유형이 있는데 설정이 없음
    (("detector_sources", "적색 연장"), DELETE, "detector_sources"),
    (("detector_sources", "정적 공간 패턴"), "gemini", "detector_sources"),
    (("detector_sources", "안전"), "cnn", "detector_sources"),
    (("evidence", "keyframes", "count"), 0, "evidence.keyframes.count"),
    (("evidence", "keyframes", "saturation_level"), 1.2, "evidence.keyframes.saturation_level"),
    (("evidence", "measurement", "sample_fps"), 0, "evidence.measurement.sample_fps"),
    (("evidence", "gradcam", "region_threshold"), 0, "evidence.gradcam.region_threshold"),
    (("evidence", "gradcam"), DELETE, "evidence.gradcam"),
    (("vlm", "backend"), "claude", "vlm.backend"),
    (("vlm", "timeout_seconds"), 0, "vlm.timeout_seconds"),
    (("vlm", "image_detail"), "medium", "vlm.image_detail"),
    (("vlm", "openai_model"), "", "vlm.openai_model"),
    (("uncertainty_gate", "enabled"), ["SCORE_MARGIN", "UNKNOWN"], "uncertainty_gate.enabled"),
    (("uncertainty_gate", "enabled"), ["SCORE_MARGIN", "SCORE_MARGIN"], "uncertainty_gate.enabled"),
    (("uncertainty_gate", "SCORE_MARGIN"), DELETE, "SCORE_MARGIN"),   # 켠 트리거의 설정이 없음
    (("uncertainty_gate", "OOD", "percentile"), 0, "uncertainty_gate.OOD.percentile"),
    (("uncertainty_gate", "VLM_LOW_INFO"), DELETE, "uncertainty_gate.VLM_LOW_INFO"),
    (("uncertainty_gate", "VLM_LOW_INFO", "keywords"), [], "uncertainty_gate.VLM_LOW_INFO.keywords"),
    (("uncertainty_gate", "NEAR_CRITERIA"), DELETE, "NEAR_CRITERIA"),        # 켠 트리거의 설정이 없음
    (("uncertainty_gate", "NEAR_CRITERIA", "relative_margin"), -0.1, "uncertainty_gate.NEAR_CRITERIA.relative_margin"),
    (("uncertainty_gate", "NEAR_CRITERIA", "relative_margin"), 1.5, "uncertainty_gate.NEAR_CRITERIA.relative_margin"),
    (("uncertainty_gate", "NEAR_CRITERIA", "types"), [], "uncertainty_gate.NEAR_CRITERIA.types"),
    (("uncertainty_gate", "NEAR_CRITERIA", "types"), ["정적 공간 패턴", "정적 공간 패턴"],
     "uncertainty_gate.NEAR_CRITERIA.types"),
    (("uncertainty_gate", "NEAR_CRITERIA", "types"), ["휘도 플래시"],          # 측정값 이름이 확인되지 않은 유형
     "uncertainty_gate.NEAR_CRITERIA.types"),
    (("uncertainty_gate", "NEAR_CRITERIA", "types"), ["줄무늬"], "uncertainty_gate.NEAR_CRITERIA.types"),
    (("agent", "priorities", "NEAR_CRITERIA"), ["measure_pattern", "measure_pattern"], "agent.priorities"),
    (("subtitles", "warning_max_chars"), 40, "subtitles.warning_max_chars"),
    (("subtitles", "area_phrases"), [], "subtitles.area_phrases"),
    (("subtitles", "area_phrases"), [{"min_pct": 40, "text": "절반"}, {"min_pct": 70, "text": "대부분"},
                                     {"min_pct": 0, "text": "일부"}], "subtitles.area_phrases"),   # 큰 기준부터
    (("subtitles", "area_phrases"), [{"min_pct": 40, "text": "절반"}], "subtitles.area_phrases"),  # 0%까지 덮어야 함
    (("subtitles", "area_phrases"), [{"min_pct": 0, "text": " "}], "subtitles.area_phrases"),
    (("agent", "max_tool_calls"), True, "agent.max_tool_calls"),  # bool을 정수로 받지 않는다
    (("agent", "priorities", "OOD"), [], "agent.priorities"),
    (("cnn", "thresold"), 0.5, "cnn.thresold"),                    # 오타 키
    (("pipline_version",), "gated-v1", "pipline_version"),
    (("pipeline_version",), "  ", "pipeline_version"),
])
def test_invalid_values_stop_at_startup(tmp_path, keys, value, where):
    path = write_config(tmp_path, changed(keys, value, cnn_data()))
    with pytest.raises(ConfigError, match="설정 값이 올바르지 않습니다") as info:
        load_config(path)
    assert where in str(info.value)


def test_invalid_profile_values_stop_at_startup(tmp_path):
    profile = tmp_path / "bad.cnn.yaml"
    profile.write_text("cnn:\n  threshold: 1.5\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="설정 값이 올바르지 않습니다") as info:
        load_config(profiles=[profile])
    assert "bad.cnn.yaml" in str(info.value)     # 어느 파일을 합친 결과인지 알려 준다


def test_only_score_class_can_be_routed_to_cnn(tmp_path):
    assert load_config().cnn_hazard_types() == []
    with pytest.raises(ConfigError, match="휘도 플래시"):
        load_config(write_config(tmp_path, changed(("detector_sources", "휘도 플래시"), "cnn", cnn_data())))
    with pytest.raises(ConfigError, match="동적 공간 패턴"):
        load_config(write_config(tmp_path, changed(("detector_sources", "동적 공간 패턴"), "cnn", cnn_data()),
                                 "dynamic.yaml"))
    assert load_config(profiles=[CNN_PROFILE_PATH]).cnn_hazard_types() == ["정적 공간 패턴"]


def test_eight_hazard_types_need_a_source(tmp_path):
    assert len(HAZARD_TYPES) == 8 and HAZARD_TYPES[-1] == "동적 공간 패턴"
    with pytest.raises(ConfigError, match="동적 공간 패턴"):
        load_config(write_config(tmp_path, changed(("detector_sources", "동적 공간 패턴"), DELETE)))


def test_duplicate_keys_are_rejected(tmp_path):
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").replace(
        "pipeline_version: gated-v1\n", "pipeline_version: gated-v1\npipeline_version: gated-v2\n")
    path = tmp_path / "dup.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="중복된 키"):
        load_config(path)
    profile = tmp_path / "dup.cnn.yaml"
    profile.write_text(CNN_PROFILE_PATH.read_text(encoding="utf-8").replace(
        "  threshold: 0.5\n", "  threshold: 0.5\n  threshold: 0.9\n"), encoding="utf-8")
    with pytest.raises(ConfigError, match="중복된 키"):
        load_config(profiles=[profile])


@pytest.mark.parametrize("content", [b"- just\n- a list\n", b"cnn: [unclosed\n", b"\xff\xfe broken", b""])
def test_malformed_files_raise_config_error(tmp_path, content):
    path = tmp_path / "bad.yaml"
    path.write_bytes(content)
    with pytest.raises(ConfigError):
        load_config(path)
    with pytest.raises(ConfigError, match="프로필"):
        load_config(profiles=[path])


def test_missing_file_raises_config_error(tmp_path):
    with pytest.raises(ConfigError, match="읽을 수 없습니다"):
        load_config(tmp_path / "nope.yaml")
    with pytest.raises(ConfigError, match="프로필 파일을 읽을 수 없습니다"):
        load_config(profiles=[tmp_path / "nope.cnn.yaml"])
    assert issubclass(ConfigError, ValueError)
