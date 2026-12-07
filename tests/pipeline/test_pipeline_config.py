import copy

import pytest
import yaml
from pydantic import ValidationError

from lumi_pipeline.config import DEFAULT_CONFIG_PATH, ConfigError, config_hash_of, load_config
from lumi_pipeline.contracts import HAZARD_TYPES

DELETE = object()


def default_data() -> dict:
    return yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))


def write_config(tmp_path, data: dict, name="pipeline.yaml"):
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def changed(keys: tuple, value) -> dict:
    data = copy.deepcopy(default_data())
    target = data
    for key in keys[:-1]:
        target = target[key]
    if value is DELETE:
        del target[keys[-1]]
    else:
        target[keys[-1]] = value
    return data


def test_default_config_loads_with_documented_values():
    config = load_config()
    assert config.pipeline_version == "gated-v1"
    assert set(config.detector_sources) == set(HAZARD_TYPES)
    # V2.5(docs/spec 02 §3, 08 §1): 8종 모두 규칙 엔진 판정, CNN 트리거는 꺼 둔다. CNN 설정 자체는 남긴다.
    assert set(config.detector_sources.values()) == {"vendor"} and config.cnn_hazard_types() == []
    assert config.cnn.score_class == "정적 공간 패턴" and config.cnn.gradcam_layer == "layer1"
    assert config.cnn.class_names[0] == "안전" and len(config.cnn.class_names) == 8
    assert config.uncertainty_gate.enabled == ["VLM_LOW_INFO"]
    assert config.uncertainty_gate.SCORE_MARGIN.margin == 0.1
    assert config.subtitles.warning_max_chars == 30
    assert config.agent.enabled is False
    assert config.config_hash == config_hash_of(DEFAULT_CONFIG_PATH.read_bytes())
    assert len(config.config_hash) == 12


def test_config_hash_ignores_line_endings_but_tracks_values(tmp_path):
    raw = DEFAULT_CONFIG_PATH.read_bytes().replace(b"\r\n", b"\n")
    lf, crlf = tmp_path / "lf.yaml", tmp_path / "crlf.yaml"
    lf.write_bytes(raw)
    crlf.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert load_config(lf).config_hash == load_config(crlf).config_hash == load_config().config_hash
    edited = tmp_path / "edited.yaml"
    edited.write_bytes(raw.replace(b"threshold: 0.5", b"threshold: 0.55"))
    assert load_config(edited).cnn.threshold == 0.55
    assert load_config(edited).config_hash != load_config().config_hash


def test_config_is_immutable():
    config = load_config()
    with pytest.raises(ValidationError):
        config.cnn.threshold = 0.9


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
    (("detector_sources", "적색 연장"), DELETE, "detector_sources"),
    (("detector_sources", "정적 공간 패턴"), "gemini", "detector_sources"),
    (("detector_sources", "안전"), "cnn", "detector_sources"),
    (("evidence", "keyframes", "count"), 0, "evidence.keyframes.count"),
    (("evidence", "keyframes", "saturation_level"), 1.2, "evidence.keyframes.saturation_level"),
    (("evidence", "measurement", "sample_fps"), 0, "evidence.measurement.sample_fps"),
    (("evidence", "gradcam", "region_threshold"), 0, "evidence.gradcam.region_threshold"),
    (("evidence", "gradcam"), DELETE, "evidence.gradcam"),
    (("vlm", "backend"), "openai", "vlm.backend"),
    (("uncertainty_gate", "enabled"), ["SCORE_MARGIN", "UNKNOWN"], "uncertainty_gate.enabled"),
    (("uncertainty_gate", "enabled"), ["SCORE_MARGIN", "SCORE_MARGIN"], "uncertainty_gate.enabled"),
    (("uncertainty_gate", "OOD"), DELETE, "uncertainty_gate.OOD"),
    (("uncertainty_gate", "VLM_LOW_INFO", "keywords"), [], "uncertainty_gate.VLM_LOW_INFO.keywords"),
    (("subtitles", "warning_max_chars"), 40, "subtitles.warning_max_chars"),
    (("subtitles", "area_phrases"), [], "subtitles.area_phrases"),
    (("subtitles", "area_phrases"), [{"min_pct": 40, "text": "절반"}, {"min_pct": 70, "text": "대부분"},
                                     {"min_pct": 0, "text": "일부"}], "subtitles.area_phrases"),   # 큰 기준부터
    (("subtitles", "area_phrases"), [{"min_pct": 40, "text": "절반"}], "subtitles.area_phrases"),  # 0%까지 덮어야 함
    (("subtitles", "area_phrases"), [{"min_pct": 0, "text": " "}], "subtitles.area_phrases"),
    (("agent", "max_tool_calls"), True, "agent.max_tool_calls"),  # bool을 정수로 받지 않는다
    (("cnn", "thresold"), 0.5, "cnn.thresold"),                    # 오타 키
    (("pipline_version",), "gated-v1", "pipline_version"),
    (("pipeline_version",), "  ", "pipeline_version"),
])
def test_invalid_values_stop_at_startup(tmp_path, keys, value, where):
    path = write_config(tmp_path, changed(keys, value))
    with pytest.raises(ConfigError, match="설정 값이 올바르지 않습니다") as info:
        load_config(path)
    assert where in str(info.value)


def test_only_score_class_can_be_routed_to_cnn(tmp_path):
    assert load_config().cnn_hazard_types() == []
    with pytest.raises(ConfigError, match="휘도 플래시"):
        load_config(write_config(tmp_path, changed(("detector_sources", "휘도 플래시"), "cnn")))
    with pytest.raises(ConfigError, match="동적 공간 패턴"):
        load_config(write_config(tmp_path, changed(("detector_sources", "동적 공간 패턴"), "cnn"), "dynamic.yaml"))
    cnn_static = load_config(write_config(tmp_path, changed(("detector_sources", "정적 공간 패턴"), "cnn"),
                                          "cnn-static.yaml"))
    assert cnn_static.cnn_hazard_types() == ["정적 공간 패턴"]


def test_eight_hazard_types_need_a_source(tmp_path):
    assert len(HAZARD_TYPES) == 8 and HAZARD_TYPES[-1] == "동적 공간 패턴"
    with pytest.raises(ConfigError, match="동적 공간 패턴"):
        load_config(write_config(tmp_path, changed(("detector_sources", "동적 공간 패턴"), DELETE)))


def test_duplicate_keys_are_rejected(tmp_path):
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").replace(
        "  threshold: 0.5\n", "  threshold: 0.5\n  threshold: 0.9\n")
    path = tmp_path / "dup.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="중복된 키"):
        load_config(path)


@pytest.mark.parametrize("content", [b"- just\n- a list\n", b"cnn: [unclosed\n", b"\xff\xfe broken", b""])
def test_malformed_files_raise_config_error(tmp_path, content):
    path = tmp_path / "bad.yaml"
    path.write_bytes(content)
    with pytest.raises(ConfigError):
        load_config(path)


def test_missing_file_raises_config_error(tmp_path):
    with pytest.raises(ConfigError, match="읽을 수 없습니다"):
        load_config(tmp_path / "nope.yaml")
    assert issubclass(ConfigError, ValueError)
