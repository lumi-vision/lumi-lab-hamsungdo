"""루미 1.1 시간축 보정(core/engine/runner/lumi11/residual_correction.temporal_frames).

엔진 코드는 torch·cv2·pandas가 있는 엔진 환경(LUMI_B2_PYTHON)에서 돈다. 웹 환경에 torch를 넣지 않도록
(검출 엔진은 별도 Python 프로세스) 이 검사도 test_measurements.py의 실제 엔진 검사처럼 그 환경의 하위 프로세스로 돌린다.
"""

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

WEB_PLAYER = Path(__file__).resolve().parents[1]
REPO_ROOT = WEB_PLAYER.parents[1]   # apps/web_player → 저장소 루트(core.engine을 불러올 위치)
ENGINE_PYTHON = os.getenv("LUMI_B2_PYTHON", "")
CHECK = textwrap.dedent('''
    import sys
    sys.path.insert(0, sys.argv[1])
    import numpy as np
    from core.engine.runner.lumi11.residual_correction import temporal_frames

    frames = []
    for i in range(18):
        frame = np.full((24, 36, 3), 240 if i % 2 else 70, dtype=np.uint8)
        frame[:, i:i + 5] = 0
        frames.append(frame)

    class Capture:
        def __init__(self):
            self.frames = iter(frames)

        def read(self):
            return True, next(self.frames)

    for bounds in (None, np.cumsum([0.] + [.03, .05] * 9)):
        corrected = list(temporal_frames(Capture(), Capture(), len(frames), np.ones(len(frames)),
                                         25, 36, 24, False, bounds))
        assert np.all(corrected[9][:, 9:14] == 0), "neighbouring frames filled the moving black stripe"
        assert 0 < corrected[9][0, 0, 0] < frames[9][0, 0, 0]
        assert np.all(corrected[9][:, :9] == corrected[9][0, 0])
    print("ok")
''')


@pytest.mark.engine
@pytest.mark.skipif(not Path(ENGINE_PYTHON).is_file(), reason="LUMI_B2_PYTHON(루미 엔진 실행 환경)이 없습니다.")
def test_temporal_flashes_preserve_moving_edges(tmp_path):
    script = tmp_path / "temporal_check.py"
    script.write_text(CHECK, encoding="utf-8")
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", LUMI_B2_DEVICE="cpu")
    process = subprocess.run([ENGINE_PYTHON, str(script), str(REPO_ROOT)], capture_output=True, text=True,
                             encoding="utf-8", env=environment, timeout=300)
    assert process.returncode == 0, process.stderr[-2000:]
    assert process.stdout.strip().endswith("ok")
