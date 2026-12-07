"""CNN 경로 테스트용 설정.

V2.5 기본 설정(pipeline.yaml)은 8종 모두 규칙 엔진(vendor)으로 판정하고 CNN 트리거를 꺼 둔다.
CNN 코드는 확장(V3)을 위해 남아 있으므로, 그 경로는 기본 설정에서 아래 두 값만 바꾼 설정으로 검사한다.
- detector_sources: 정적 공간 패턴 → cnn
- uncertainty_gate.enabled: [SCORE_MARGIN, VLM_LOW_INFO]
"""

import functools
import tempfile
from pathlib import Path

import yaml

from lumi_pipeline.config import DEFAULT_CONFIG_PATH, PipelineConfig, load_config

CNN_ENABLED_TRIGGERS = ["SCORE_MARGIN", "VLM_LOW_INFO"]
_DIRECTORY = tempfile.TemporaryDirectory(prefix="lumi-cnn-profile-")


def cnn_profile_data() -> dict:
    data = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    data["detector_sources"]["정적 공간 패턴"] = "cnn"
    data["uncertainty_gate"]["enabled"] = list(CNN_ENABLED_TRIGGERS)
    return data


@functools.cache
def cnn_profile_path() -> Path:
    path = Path(_DIRECTORY.name) / "pipeline.cnn.yaml"
    path.write_text(yaml.safe_dump(cnn_profile_data(), allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def load_cnn_config() -> PipelineConfig:
    return load_config(cnn_profile_path())
