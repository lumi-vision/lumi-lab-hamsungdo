"""실행 전 점검(scripts/setup/preflight.py)과 설치 파일(setup.cmd, requirements-engine.txt). 실제 엔진·설치는 돌리지 않는다."""
import importlib.util
import re
import socket
import sys

import pytest

from shared.config import PROJECT_ROOT

spec = importlib.util.spec_from_file_location("preflight", PROJECT_ROOT / "scripts" / "setup" / "preflight.py")
preflight = importlib.util.module_from_spec(spec)
sys.modules["preflight"] = preflight   # dataclass가 모듈을 찾는다
spec.loader.exec_module(preflight)

SECRET = "sk-test-not-a-real-key-preflight"
HEALTHY = {"version": [3, 13], "conda": False, "iomp": 1, "import": "ok"}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def project(tmp_path, *, root_engine, web_engine, key=SECRET, extra=""):
    (tmp_path / "apps" / "web_player").mkdir(parents=True)
    (tmp_path / ".env").write_text(f'# 주석\nOPENAI_API_KEY="{key}"\nLUMI_B2_PYTHON={root_engine}\n'
                                   f"LUMI_PORT={free_port()}\n{extra}", encoding="utf-8")
    (tmp_path / "apps" / "web_player" / ".env").write_text(
        f"LUMI_B2_PYTHON={web_engine}  # 엔진\nLUMI_PIPELINE_MCP_URL=http://127.0.0.1:8000/mcp\n", encoding="utf-8")
    return tmp_path


def run(root, probe=lambda path: HEALTHY):
    items = preflight.run_checks(root, {"UVICORN_PORT": str(free_port())}, probe)
    return {item.name: item for item in items}, preflight.report(items)


def test_read_env_handles_quotes_and_comments(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# c\nA=1\nB='two words'\nC=3 # 설명\nexport D=4\nE=\nnot a setting\n", encoding="utf-8")
    assert preflight.read_env(path) == {"A": "1", "B": "two words", "C": "3", "D": "4", "E": ""}
    assert preflight.read_env(tmp_path / "없음") is None


def test_healthy_setup_is_all_ok_and_never_prints_values(tmp_path):
    engine = tmp_path / "engine" / "python.exe"
    engine.parent.mkdir()
    engine.write_bytes(b"")
    root = project(tmp_path, root_engine=engine, web_engine=engine)
    items, text = run(root)
    engine_items = [item for name, item in items.items() if "엔진" in name or ".env" in name]
    assert engine_items and all(item.ok for item in engine_items), text
    assert items["두 .env의 엔진 경로"].detail == "같음"
    assert SECRET not in text and str(engine) not in text and str(tmp_path) not in text
    assert all(item.fix for item in items.values())                # 항목마다 고치는 방법 한 줄


def test_missing_key_different_engine_paths_and_engine_problems_are_reported(tmp_path):
    first, second = tmp_path / "a" / "python.exe", tmp_path / "b" / "python.exe"
    for path in (first, second):
        path.parent.mkdir()
        path.write_bytes(b"")
    root = project(tmp_path, root_engine=first, web_engine="b/python.exe", key="",
                   extra="LUMI_KG_BACKEND=neo4j\nNEO4J_URI=\n")
    broken = {"version": [3, 12], "conda": True, "iomp": 2, "import": "OMP Error #15"}
    items, text = run(root, lambda path: broken)
    assert not items["루트 .env OPENAI_API_KEY"].ok and items["루트 .env OPENAI_API_KEY"].detail == "비어 있음"
    assert not items["루트 .env Neo4j 접속 정보"].ok
    # V2.5 릴리스: 웹 백엔드도 저장소 루트에서 실행하므로 apps/web_player/.env의 상대 경로는 저장소 루트 기준이다.
    assert items["엔진 경로(apps/web_player/.env LUMI_B2_PYTHON)"].ok
    assert items["두 .env의 엔진 경로"].detail == "다름"
    assert not items["엔진 환경 파이썬"].ok and "Anaconda" in items["엔진 환경 파이썬"].detail
    assert not items[f"엔진 환경의 {preflight.DLL} 중복"].ok
    imports = next(item for name, item in items.items() if name.startswith("엔진 import"))
    assert not imports.ok and imports.fix == preflight.ENGINE_FIX
    assert "고치는 방법:" in text and text.endswith("개")
    (root / "apps" / "web_player" / ".env").write_text("LUMI_B2_PYTHON=apps/web_player/b/python.exe\n", encoding="utf-8")
    items, _ = run(root, lambda path: broken)
    assert items["엔진 경로(apps/web_player/.env LUMI_B2_PYTHON)"].detail == "그 경로에 파일이 없음"


def test_missing_env_files_and_engine_path(tmp_path):
    (tmp_path / "apps" / "web_player").mkdir(parents=True)
    items, _ = run(tmp_path)
    assert not items["루트 .env"].ok and not items["apps/web_player/.env"].ok
    assert items["루트 .env"].fix == preflight.ENV_FIX
    (tmp_path / ".env").write_text("OPENAI_API_KEY=x\n", encoding="utf-8")
    items, _ = run(tmp_path)
    assert items["엔진 경로(루트 .env LUMI_B2_PYTHON)"].detail == "없음"


def test_empty_pipeline_mcp_url_is_reported_with_the_fix(tmp_path):
    """웹 .env의 LUMI_PIPELINE_MCP_URL이 비면 웹이 루트 MCP 서버에 붙지 않아 챗봇·장면 설명이 꺼진다."""
    engine = tmp_path / "engine" / "python.exe"
    engine.parent.mkdir()
    engine.write_bytes(b"")
    root = project(tmp_path, root_engine=engine, web_engine=engine)
    name = "apps/web_player/.env LUMI_PIPELINE_MCP_URL"
    items, _ = run(root)
    assert items[name].ok and items[name].detail == "채워짐"
    (root / "apps" / "web_player" / ".env").write_text(f"LUMI_B2_PYTHON={engine}\nLUMI_PIPELINE_MCP_URL=\n",
                                                        encoding="utf-8")
    items, text = run(root)
    assert not items[name].ok and "챗봇·장면 설명이 꺼짐" in items[name].detail
    port = preflight.read_env(root / ".env")["LUMI_PORT"]           # 루트 MCP 서버 포트를 따른다
    assert items[name].fix == f"apps/web_player/.env에 LUMI_PIPELINE_MCP_URL=http://127.0.0.1:{port}/mcp를 넣으세요."
    assert f"[문제] {name} — 비어 있음 — 챗봇·장면 설명이 꺼짐" in text and "고치는 방법: " + items[name].fix in text


def test_web_env_template_connects_to_the_local_mcp_server_by_default():
    template = preflight.read_env(PROJECT_ROOT / "apps" / "web_player" / ".env.example")
    assert template["LUMI_PIPELINE_MCP_URL"] == "http://127.0.0.1:8000/mcp"


def test_busy_port_is_reported(tmp_path):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        assert preflight.port_in_use(port)
        (tmp_path / "apps" / "web_player").mkdir(parents=True)
        (tmp_path / ".env").write_text(f"LUMI_PORT={port}\n", encoding="utf-8")
        items, _ = run(tmp_path)
        assert items[f"MCP 서버 포트 {port}"].detail == "사용 중"
    assert not preflight.port_in_use(port)


def test_iomp_copies_counts_each_dll_once(tmp_path):
    prefix, base = tmp_path / "venv", tmp_path / "base"
    for folder in (prefix / "Lib" / "site-packages" / "torch" / "lib", base / "Library" / "bin"):
        folder.mkdir(parents=True)
        (folder / preflight.DLL).write_bytes(b"")
    assert preflight.iomp_copies(prefix, base, []) == 2
    assert preflight.iomp_copies(prefix, tmp_path / "없음", [str(base / "Library" / "bin"), ""]) == 2
    assert preflight.iomp_copies(tmp_path / "빈 환경", tmp_path / "없음", []) == 0


def test_probe_reports_a_python_that_cannot_run(tmp_path):
    assert "error" in preflight.probe_engine(tmp_path / "없는 python.exe")


def test_probe_reads_this_python(tmp_path):
    found = preflight.probe_engine(sys.executable)
    assert found["version"] == list(sys.version_info[:2]) and isinstance(found["iomp"], int)
    assert found["import"] != "ok"          # 루트 환경에는 torch를 넣지 않는다


def test_setup_and_engine_requirements_follow_the_install_rules():
    setup = (PROJECT_ROOT / "setup.cmd").read_text(encoding="utf-8")
    for guard in ('if exist "%ROOT_VENV%\\Scripts\\python.exe"', 'if exist "%ENGINE_VENV%\\Scripts\\python.exe"',
                  'if exist ".env"', 'if exist "apps\\web_player\\.env"'):
        assert guard in setup                                      # 있는 환경·.env는 덮어쓰지 않는다
    assert "copy /y" not in setup.lower() and "rmdir" not in setup.lower() and "del " not in setup.lower()
    assert "--index-url %TORCH_INDEX%" in setup and "download.pytorch.org/whl/cpu" in setup
    assert "scripts\\knowledge\\index-pdfs.cmd" in setup and "preflight.py" in setup and "web_player\\.venv" in setup
    # PATH에 System32가 없는 창(관리자 cmd)에서도: Windows 명령은 전체 경로로만 부른다.
    assert '"%SystemRoot%\\System32\\chcp.com" 65001' in setup and 'set "WHERE=%SystemRoot%\\System32\\where.exe"' in setup
    assert not re.search(r"^\s*(chcp|where)\b", setup, flags=re.M | re.I)
    assert "preflight.py --ffmpeg" in setup                       # PATH에 없으면 두 .env의 FFmpeg 폴더를 본 뒤 경고
    assert "data\\hazard_subtitles\\pdf_rag" in setup               # PDF 색인은 선택 단계
    assert "LUMI_PIPELINE_MCP_URL=http://127.0.0.1:8000/mcp" in setup  # 다음 순서 안내에 웹→MCP 연결 주소
    engine = (PROJECT_ROOT / "requirements-engine.txt").read_text(encoding="utf-8").splitlines()
    assert "Anaconda" in engine[0] and "OMP Error #15" in engine[0]
    pins = [line for line in engine if line and not line.startswith("#")]
    assert pins == ["torch==2.13.0", "numpy==2.4.6", "opencv-python-headless==5.0.0.93", "pandas==3.0.3",
                    "pillow==12.3.0"]
    root = [line.split("==")[0].strip() for line in
            (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if line and line[0] != "#"]
    assert "torch" not in root and "faster-whisper" not in root      # 루트 환경에는 엔진·선택 패키지를 넣지 않는다


@pytest.mark.parametrize("name", ["LUMI_B2_PYTHON", "LUMI_B2_FFMPEG_DIR"])
def test_both_env_templates_name_the_engine_path(name):
    for template in (PROJECT_ROOT / ".env.example", PROJECT_ROOT / "apps" / "web_player" / ".env.example"):
        assert preflight.read_env(template).get(name) == ""


def test_ffmpeg_only_mode_reads_the_folders_in_both_env_files(tmp_path, monkeypatch, capsys):
    """setup.cmd: ffmpeg가 PATH에 없을 때 두 .env의 LUMI_B2_FFMPEG_DIR을 본 뒤에만 경고한다."""
    monkeypatch.setattr(preflight.shutil, "which", lambda name: None)        # PATH에는 없음
    (tmp_path / "apps" / "web_player").mkdir(parents=True)
    (tmp_path / ".env").write_text("LUMI_B2_FFMPEG_DIR=\n", encoding="utf-8")
    assert preflight.main(["--ffmpeg"], tmp_path) == 1
    assert capsys.readouterr().out.startswith("[확인 필요] FFmpeg·ffprobe")
    tools = tmp_path / "ffmpeg bin"
    tools.mkdir()
    for name in ("ffmpeg", "ffprobe"):
        (tools / (name + (".exe" if preflight.os.name == "nt" else ""))).write_bytes(b"")
    (tmp_path / "apps" / "web_player" / ".env").write_text('LUMI_B2_FFMPEG_DIR="ffmpeg bin"\n', encoding="utf-8")
    assert preflight.main(["--ffmpeg"], tmp_path) == 0                       # apps/web_player/.env의 상대 경로(저장소 루트 기준)
    assert capsys.readouterr().out.startswith("[OK] FFmpeg·ffprobe")
