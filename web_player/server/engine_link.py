"""웹 가상환경에서 저장소 최상위 `lumi_engine` 패키지를 불러온다(명세 12 §2.1 P1).

저장소 루트를 sys.path에 넣지 않는다: 루트와 웹플레이어에 같은 이름의 `server` 패키지가 있어 충돌한다.
그래서 `lumi_engine` 폴더 하나만 이름으로 불러온다. 다른 위치는 `LUMI_ENGINE_DIR`로 준다.
"""
import importlib
import importlib.util
import os
from pathlib import Path
import sys

DEFAULT_FOLDER = Path(__file__).resolve().parents[2] / "lumi_engine"


def load():
    if "lumi_engine" in sys.modules:
        return sys.modules["lumi_engine"]
    folder = Path(os.getenv("LUMI_ENGINE_DIR") or DEFAULT_FOLDER)
    init = folder / "__init__.py"
    if not init.is_file():
        return importlib.import_module("lumi_engine")  # 설치된 사본(예: 컨테이너)이 있으면 그것을 쓴다
    spec = importlib.util.spec_from_file_location("lumi_engine", init, submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["lumi_engine"] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop("lumi_engine", None)
        raise
    return module


lumi_engine = load()
