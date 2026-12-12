"""설명 파이프라인(core.explanation) 테스트 공용 픽스처: 검출 전용 Python 확인, 합성 영상, 무작위 초기화 체크포인트.

합성 영상은 ffmpeg lavfi로 임시 폴더(한글 경로)에 만든다. 원본 영상은 쓰지 않는다.
"""

import functools
import subprocess

import pytest

from core.explanation.hazard_subtitles.detector import detector_python
from shared.media import resolve_ffmpeg
from shared.config import PROJECT_ROOT

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@functools.lru_cache(maxsize=1)
def detector_env_ready() -> bool:
    python = detector_python()
    if not python.is_file():
        return False
    probe = subprocess.run([str(python), "-c", "import torch, torchvision, cv2"], capture_output=True,
                           timeout=180, creationflags=NO_WINDOW)
    return probe.returncode == 0


@pytest.fixture(scope="session")
def detector_env():
    if not detector_env_ready():
        pytest.skip("검출 전용 Python(torch, torchvision, cv2)이 없습니다.")


@pytest.fixture(scope="session")
def make_video(tmp_path_factory):
    """make_video(파일 이름, lavfi 입력, *필터) → 한글 경로에 만든 H.264 합성 영상."""
    root = tmp_path_factory.mktemp("한글 경로")

    def make(name: str, source: str, *filters: str):
        path = root / name
        command = [resolve_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", source]
        if filters:
            command += ["-vf", ",".join(filters)]
        command += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
        subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=60,
                       creationflags=NO_WINDOW)
        return path

    return make


@pytest.fixture(scope="session")
def synthetic_video(make_video):
    return make_video("정적 패턴 테스트.mp4", "color=c=gray:s=160x90:r=30:d=2", "drawgrid=w=8:h=90:t=4:c=white")


@pytest.fixture(scope="session")
def random_checkpoint(tmp_path_factory, detector_env):
    path = tmp_path_factory.mktemp("ckpt") / "random_8class.pt"
    script = (
        "import sys, torch\n"
        "from core.explanation.detectors.models_8class import CLASS_NAMES, ResNet18Truncated6\n"
        "torch.manual_seed(0)\n"
        "model = ResNet18Truncated6()\n"
        "torch.save({'model_name': 'resnet18_trunc6', 'num_classes': 8, 'class_names': list(CLASS_NAMES),\n"
        "            'class_columns': [], 'image_size': 384, 'pad_value': 128, 'dropout': 0.2,\n"
        "            'model_state_dict': model.state_dict(), 'val_summary': {'accuracy': 0.0}}, sys.argv[1])\n"
    )
    subprocess.run([str(detector_python()), "-B", "-c", script, str(path)], cwd=PROJECT_ROOT, check=True,
                   capture_output=True, timeout=180, creationflags=NO_WINDOW)
    return path
