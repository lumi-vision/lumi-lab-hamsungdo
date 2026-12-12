"""CNN 경로 테스트용 설정.

V2.5 기본 설정(pipeline.yaml)에는 CNN 관련 값이 없고 8종 모두 규칙 엔진(vendor)으로 판정한다.
CNN 코드는 확장(V3)을 위해 남아 있으므로, 그 경로는 CNN 확장 프로필(pipeline.cnn.yaml)을
기본 설정 위에 덮어쓴 설정으로 검사한다. 이 모듈은 그 프로필 파일을 그대로 읽는다.
"""

import yaml

from core.explanation.config import CNN_PROFILE_PATH, DEFAULT_CONFIG_PATH, PipelineConfig, apply_profile, load_config


def cnn_profile_data() -> dict:
    """기본 설정에 CNN 확장 프로필을 덮어쓴 설정 내용(테스트가 값을 바꿔 파일로 쓸 때 쓴다)."""
    base = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    profile = yaml.safe_load(CNN_PROFILE_PATH.read_text(encoding="utf-8"))
    return apply_profile(base, profile)


def load_cnn_config() -> PipelineConfig:
    return load_config(profiles=[CNN_PROFILE_PATH])
