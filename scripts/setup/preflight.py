"""실행 전 점검(새 컴퓨터 설치 뒤, start.cmd 전에).

    %USERPROFILE%\\lumi-venv\\Scripts\\python.exe scripts\\setup\\preflight.py
    %USERPROFILE%\\lumi-venv\\Scripts\\python.exe scripts\\setup\\preflight.py --ffmpeg   # FFmpeg 항목만(setup.cmd가 쓴다)

항목마다 OK/문제와 고치는 방법 한 줄을 보여 준다. 키·엔진 경로 같은 .env 값은 출력하지 않는다(있음/없음, 같음/다름만).
P3부터 MCP 서버도 루미 엔진을 직접 돌리므로 루트 .env와 apps/web_player/.env 모두에 같은 엔진 경로(LUMI_B2_PYTHON)가 있어야 한다.
웹이 루트 MCP 서버에 붙는 주소(apps/web_player/.env의 LUMI_PIPELINE_MCP_URL)가 비면 챗봇·장면 설명이 꺼지므로 따로 알린다.
표준 라이브러리만 쓴다(루트 환경 설치가 덜 됐어도 돈다).
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

ROOT = Path(__file__).resolve().parents[2]   # 저장소 루트(scripts/<분류>/)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DLL = "libiomp5md.dll"
ENGINE_FIX = ("Anaconda가 아닌 python.org 파이썬 3.13으로 lumi-engine-venv를 새로 만들고 "
              "requirements-engine.txt 순서대로 설치하세요.")
ENV_FIX = "setup.cmd를 실행하거나 .env.example을 .env로 복사하세요."
ENGINE_PATH_FIX = ("루트 .env와 apps/web_player/.env의 LUMI_B2_PYTHON에 "
                   "lumi-engine-venv\\Scripts\\python.exe 경로를 같은 값으로 넣으세요.")
PROBE = ("import json, os, sys; print(json.dumps({'version': list(sys.version_info[:2]), "
         "'conda': os.path.isdir(os.path.join(sys.base_prefix, 'conda-meta')) or 'conda' in sys.version.lower(), "
         "'prefix': sys.prefix, 'base': sys.base_prefix}))")
IMPORTS = "import torch, numpy, cv2, pandas, PIL; import vdcoreps, partial_coreops_1112; print('ok')"


@dataclass
class Item:
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""


def read_env(path: Path) -> dict[str, str] | None:
    """KEY=값 줄만 읽는다(주석·따옴표 처리). 파일이 없으면 None."""
    if not path.is_file():
        return None
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip().removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].split("\t#", 1)[0].strip()
        values[key] = value
    return values


def engine_path(value: str, base: Path) -> Path | None:
    """엔진이 실제로 쓰는 것과 같게: 상대 경로는 그 .env를 읽는 프로그램의 실행 폴더 기준."""
    if not value:
        return None
    path = Path(value)
    return (path if path.is_absolute() else base / path).resolve()


def iomp_copies(prefix: Path, base: Path, path_dirs: list[str]) -> int:
    """엔진 환경이 올릴 수 있는 libiomp5md.dll 개수(가상환경 패키지, 기본 파이썬 DLL 폴더, PATH)."""
    found: set[Path] = set()
    site = prefix / "Lib" / "site-packages"
    if site.is_dir():
        found.update(item.resolve() for item in site.rglob(DLL))
    for folder in (base, base / "DLLs", base / "Library" / "bin", *map(Path, filter(None, path_dirs))):
        candidate = folder / DLL
        if candidate.is_file():
            found.add(candidate.resolve())
    return len(found)


def probe_engine(python: Path, root: Path = ROOT) -> dict:
    """엔진 환경의 버전·Anaconda 여부·DLL 개수·엔진 import 결과. 값(경로)은 돌려주지 않는다."""
    try:
        done = subprocess.run([str(python), "-c", PROBE], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        info = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"error": "엔진 환경 파이썬을 실행하지 못했습니다."}
    result = {"version": info["version"], "conda": info["conda"],
              "iomp": iomp_copies(Path(info["prefix"]), Path(info["base"]), os.getenv("PATH", "").split(os.pathsep))}
    try:
        done = subprocess.run([str(python), "-X", "utf8", "-c", IMPORTS], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL,
                              cwd=root / "core" / "engine" / "runner" / "lumi10", creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        result["import"] = "시간 안에 끝나지 않았습니다."
        return result
    if done.returncode == 0:
        result["import"] = "ok"
    elif "OMP: Error #15" in done.stderr + done.stdout:
        result["import"] = "OMP Error #15"
    else:
        lines = [line for line in done.stderr.splitlines() if line.strip()]
        result["import"] = (lines[-1] if lines else f"종료 코드 {done.returncode}")[:160]
    return result


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def filled(env: Mapping[str, str] | None, *names: str) -> bool:
    return env is not None and any(env.get(name, "").strip() for name in names)


def check_tools(envs: list[tuple[Mapping[str, str] | None, Path]]) -> Item:
    missing = []
    for tool in ("ffmpeg", "ffprobe"):
        exe = tool + (".exe" if os.name == "nt" else "")
        folders = [engine_path(env.get("LUMI_B2_FFMPEG_DIR", ""), base) for env, base in envs if env]
        if not any(folder and (folder / exe).is_file() for folder in folders) and shutil.which(tool) is None:
            missing.append(tool)
    return Item("FFmpeg·ffprobe", not missing, "없음: " + ", ".join(missing) if missing else "있음",
                "FFmpeg를 설치하고 bin 폴더를 PATH나 두 .env의 LUMI_B2_FFMPEG_DIR에 넣으세요.")


def run_checks(root: Path = ROOT, environ: Mapping[str, str] = os.environ,
               probe: Callable[[Path], dict] = probe_engine) -> list[Item]:
    items = [Item("파이썬(루트 환경)", sys.version_info >= (3, 11), f"{sys.version_info[0]}.{sys.version_info[1]}",
                  "python.org 파이썬 3.13으로 lumi-venv를 만드세요(setup.cmd).")]
    # 웹 백엔드도 저장소 루트에서 실행하므로 두 .env의 상대 경로는 모두 저장소 루트 기준이다.
    root_env, web_env = read_env(root / ".env"), read_env(root / "apps" / "web_player" / ".env")
    items.append(check_tools([(root_env, root), (web_env, root)]))
    items.append(Item("루트 .env", root_env is not None, "있음" if root_env is not None else "없음", ENV_FIX))
    items.append(Item("apps/web_player/.env", web_env is not None, "있음" if web_env is not None else "없음", ENV_FIX))
    if root_env is not None:
        items.append(Item("루트 .env OPENAI_API_KEY", filled(root_env, "OPENAI_API_KEY"),
                          "채워짐" if filled(root_env, "OPENAI_API_KEY") else "비어 있음",
                          "루트 .env에 OPENAI_API_KEY를 넣으세요(없으면 장면 설명·자막 문장·챗봇 답변 생성이 꺼집니다)."))
        if root_env.get("LUMI_KG_BACKEND", "").strip().lower() == "neo4j":
            ready = (filled(root_env, "NEO4J_URI") and filled(root_env, "NEO4J_PASSWORD")
                     and filled(root_env, "NEO4J_USERNAME", "NEO4J_USER"))
            items.append(Item("루트 .env Neo4j 접속 정보", ready, "채워짐" if ready else "비어 있는 값 있음",
                              "NEO4J_URI·NEO4J_USERNAME·NEO4J_PASSWORD를 채우거나 LUMI_KG_BACKEND를 json으로 두세요."))
    if web_env is not None:
        connected = filled(web_env, "LUMI_PIPELINE_MCP_URL")
        mcp_port = (root_env or {}).get("LUMI_PORT", "").strip() or "8000"
        items.append(Item("apps/web_player/.env LUMI_PIPELINE_MCP_URL", connected,
                          "채워짐" if connected else "비어 있음 — 챗봇·장면 설명이 꺼짐",
                          f"apps/web_player/.env에 LUMI_PIPELINE_MCP_URL=http://127.0.0.1:{mcp_port}/mcp를 넣으세요."))
    paths = {}
    for label, env, base in (("루트 .env", root_env, root), ("apps/web_player/.env", web_env, root)):
        if env is None:
            continue
        path = engine_path(env.get("LUMI_B2_PYTHON", "").strip(), base)
        paths[label] = path
        ok = path is not None and path.is_file()
        items.append(Item(f"엔진 경로({label} LUMI_B2_PYTHON)", ok,
                          "없음" if path is None else ("있음" if ok else "그 경로에 파일이 없음"), ENGINE_PATH_FIX))
    if len(paths) == 2:
        same = None not in paths.values() and len(set(paths.values())) == 1
        items.append(Item("두 .env의 엔진 경로", same, "같음" if same else "다름",
                          "루트 .env와 apps/web_player/.env의 LUMI_B2_PYTHON을 같은 경로로 맞추세요."))
    engine = next((path for path in paths.values() if path is not None and path.is_file()), None)
    if engine is not None:
        found = probe(engine)
        if "error" in found:
            items.append(Item("엔진 환경 파이썬", False, found["error"], ENGINE_FIX))
        else:
            version = ".".join(map(str, found["version"]))
            right = tuple(found["version"]) == (3, 13) and not found["conda"]
            items.append(Item("엔진 환경 파이썬", right, version + (" · Anaconda" if found["conda"] else ""), ENGINE_FIX))
            items.append(Item(f"엔진 환경의 {DLL} 중복", found["iomp"] <= 1, f"{found['iomp']}개", ENGINE_FIX))
            items.append(Item("엔진 import(torch·numpy·cv2·pandas·PIL·루미 1.0)", found["import"] == "ok",
                              "성공" if found["import"] == "ok" else found["import"],
                              ENGINE_FIX if found["import"] == "OMP Error #15"
                              else "엔진 환경에 requirements-engine.txt를 설치하세요."))
    for name, port in (("MCP 서버 포트", (root_env or {}).get("LUMI_PORT", "").strip() or "8000"),
                       ("웹플레이어 포트", environ.get("UVICORN_PORT", "").strip() or "8765")):
        try:
            number = int(port)
        except ValueError:
            items.append(Item(name, False, "숫자가 아님", "포트 값을 숫자로 고치세요."))
            continue
        busy = port_in_use(number)
        items.append(Item(f"{name} {number}", not busy, "사용 중" if busy else "비어 있음",
                          f"LUMI가 이미 켜져 있으면 그대로 쓰고, 아니면 그 프로그램을 끄세요(netstat -ano | findstr :{number})."))
    return items


def report(items: list[Item]) -> str:
    lines = ["LUMI 실행 전 점검"]
    for item in items:
        lines.append(f"[{'OK' if item.ok else '문제'}] {item.name} — {item.detail}")
        if not item.ok:
            lines.append(f"       고치는 방법: {item.fix}")
    problems = sum(not item.ok for item in items)
    lines.append("결과: 모두 OK" if not problems else f"결과: 문제 {problems}개")
    return "\n".join(lines)


def tools_only(root: Path = ROOT) -> Item:
    """setup.cmd용: ffmpeg·ffprobe가 PATH에 없을 때 두 .env의 LUMI_B2_FFMPEG_DIR까지 본다."""
    return check_tools([(read_env(root / ".env"), root), (read_env(root / "apps" / "web_player" / ".env"), root)])


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = sys.argv[1:] if argv is None else argv
    if args == ["--ffmpeg"]:
        item = tools_only(root)
        print(f"[{'OK' if item.ok else '확인 필요'}] {item.name} — {item.detail}"
              + ("" if item.ok else f"\n       고치는 방법: {item.fix}"))
        return 0 if item.ok else 1
    items = run_checks(root)
    print(report(items))
    return 0 if all(item.ok for item in items) else 1


if __name__ == "__main__":
    raise SystemExit(main())
