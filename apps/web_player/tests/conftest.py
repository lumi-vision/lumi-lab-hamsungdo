"""웹 테스트도 저장소의 공용 엔진 패키지(core/engine)를 쓴다(apps/web_player/backend/engine_link.py)."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

# 웹 백엔드 main은 import할 때 기본 앱(app = create_app())을 만들고 데이터 폴더를 준비한다.
# 저장소 data/web_player에 테스트 흔적(SQLite, 엔진 잠금)을 남기지 않도록 테스트 동안은 임시 폴더를 쓴다.
if "LUMI_DATA_DIR" not in os.environ:
    _DATA = tempfile.mkdtemp(prefix="lumi-web-test-")
    os.environ["LUMI_DATA_DIR"] = _DATA
    atexit.register(shutil.rmtree, _DATA, True)

import apps.web_player.backend.engine_link  # noqa: E402,F401
from core.engine import cache as _engine_cache  # noqa: E402

# 캐시를 주지 않은 엔진 실행(run_engine)은 기본 엔진 잠금(data/web_player/engine-cache/engine.lock)을 쓴다.
# LUMI_ENGINE_CACHE_DIR로 바꾸면 "웹 데이터 폴더의 engine-cache" 기본값을 확인하는 테스트가 달라지므로, 기본 폴더만 임시 폴더로 둔다.
if "LUMI_ENGINE_CACHE_DIR" not in os.environ:
    _engine_cache.DEFAULT_CACHE_DIR = Path(os.environ["LUMI_DATA_DIR"]) / "engine-cache"
