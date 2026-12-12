"""명세 12 P3: MCP 서버의 루미 검출 Tool(lumi_engine)과 웹·MCP 사이 엔진 작업 잠금.

실제 엔진 없이 가짜 실행기(같은 인자·같은 출력 형식의 작은 스크립트)로 확인한다.
- E01x: 같은 영상·model_id·유형을 웹(lumi_engine 직접 호출)과 MCP(start_detection)에서 분석하면 구간·엔진 버전이 같고
  엔진은 한 번만 돈다.
- T03x: 다른 프로세스가 엔진 작업 잠금을 잡고 있으면 start_detection은 기다렸다가 끝난다.
"""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from core import engine as lumi_engine
from core.engine import run as engine_run
from core.engine.lock import WAITING, EngineLock
from apps.mcp_server.detection import DetectionService
from apps.mcp_server.main import create_server
from shared.config import Settings

FAKE_RUNNER = textwrap.dedent('''
    import json, os, sys, time
    from pathlib import Path
    source, destination, version, mode = sys.argv[1:5]
    hazard_types = json.loads(sys.argv[5]) if len(sys.argv) > 5 else None
    destination = Path(destination)
    with open(os.environ["LUMI_FAKE_RUNS"], "a", encoding="utf-8") as runs:
        runs.write(Path(source).name + "\\n")
    time.sleep(float(os.environ.get("LUMI_FAKE_SLEEP", "0")))
    print("LUMI_PROGRESS " + json.dumps({"percent": 40, "stage": "원본 검사"}), file=sys.stderr, flush=True)
    model_id = {"1.0": "lumi-partial-b2", "1.1": "lumi-partial-1-1"}[version]
    checked = hazard_types or ["휘도 플래시", "정적 공간 패턴"]
    clean = os.environ.get("LUMI_FAKE_CLEAN") == "1"    # 위험 구간을 찾지 못한 영상(E02x)
    segments = [] if clean else [{"start": 1.0, "end": 2.0004, "hazard_type": "휘도 플래시",
                                  "peak_risk": {"calibrated": 0.7}}]
    record = {"format": "lumi-measurements/1", "status": "completed",
              "engine": {"model_id": model_id, "name": "lumi-" + version, "version": "abc123def456"},
              "hazard_types_checked": checked, "segments": segments,
              "measurements": {"frame_ms": [0, 1000, 2000]}, "criteria": {}}
    (destination.parent / "lumi-measurements.json").write_text(json.dumps(record), encoding="utf-8")
    danger = [] if clean else [{"start": 1.0, "end": 2.0004, "risk": "휘도 플래시"}]
    payload = {"kind": "detection", "danger_segments": danger, "verified_strengths": [], "hazard_types": hazard_types}
    if mode == "verify":
        destination.write_bytes(b"video")
        payload = {**payload, "kind": "video", "output_path": str(destination), "processed_danger_segments": [],
                   "verified_strengths": [{"reduction_percent": 30, "output_path": str(destination)}]}
    print(json.dumps(payload))
''')

HOLD_LOCK = textwrap.dedent('''
    import sys
    from core.engine.lock import EngineLock
    fd = EngineLock(sys.argv[1]).try_acquire()
    print("locked" if fd is not None else "busy", flush=True)
    sys.stdin.readline()
''')


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """가짜 실행기 + 이 테스트만의 엔진 결과 캐시 폴더. runs()는 엔진이 실제로 돈 횟수."""
    script = tmp_path / "fake_runner.py"
    script.write_text(FAKE_RUNNER, encoding="utf-8")
    runs = tmp_path / "runs.txt"
    runs.write_text("", encoding="utf-8")
    monkeypatch.setattr(engine_run, "RUNNER", script)
    monkeypatch.setenv("LUMI_B2_PYTHON", sys.executable)
    monkeypatch.setenv("LUMI_FAKE_RUNS", str(runs))
    monkeypatch.setenv("LUMI_ENGINE_CACHE_DIR", str(tmp_path / "engine-cache"))
    return lambda: len(runs.read_text(encoding="utf-8").splitlines())


@pytest.fixture
def media(tmp_path):
    folder = tmp_path / "media"
    folder.mkdir()
    (folder / "clip.mp4").write_bytes(b"fake video bytes")
    return folder


def server_for(tmp_path, media, *, corrected=True):
    folder = tmp_path / "lumi-corrected"
    allowed = (media, folder) if corrected else (media,)
    return create_server(Settings(data_dir=tmp_path / "data", allowed_dirs=allowed, corrected_dir=folder,
                                  model_version=""))


async def call(server, name, arguments):
    return (await server.call_tool(name, arguments)).structured_content


async def finished(server, job_id, *, seen=None):
    async with asyncio.timeout(60):
        while (status := await call(server, "get_detection_status", {"job_id": job_id}))["status"] in {
                "queued", "running"}:
            if seen is not None:
                seen.append(status)
            await asyncio.sleep(0.05)
    return status


async def test_list_models_offers_only_judging_engines(tmp_path, media, engine):
    server = server_for(tmp_path, media)
    models = (await call(server, "list_models", {}))["models"]
    assert [model["model_id"] for model in models] == ["lumi-partial-b2", "lumi-partial-1-1"]
    assert all(model["decision_authority"] for model in models)
    assert models[1]["engine"] == "lumi-1.1" and "동적 공간 패턴" in models[1]["hazard_types"]
    assert "동적 공간 패턴" not in models[0]["hazard_types"]
    # 내부 이름은 그대로, 유형마다 표시 이름(config/hazard_display.json)을 display로 함께 준다.
    for model in models:
        assert list(model["display"]) == model["hazard_types"]
    assert models[1]["display"]["교집합"] == "휘도 플래시 + 빠른 장면 전환"
    assert models[1]["display"]["정적 공간 패턴"] == "공간 패턴" and models[1]["display"]["휘도 플래시"] == "휘도 플래시"


async def test_detection_result_has_ms_segments_engine_version_and_no_correction(tmp_path, media, engine):
    server = server_for(tmp_path, media)
    started = await call(server, "start_detection", {"video_path": str(media / "clip.mp4"),
                                                     "model_id": "lumi-partial-1-1"})
    assert started["status"] == "queued" and len(started["media_id"]) == 64
    status = await finished(server, started["job_id"])
    assert status["status"] == "completed", status["error_message"]
    result = await call(server, "get_detection_result", {"job_id": started["job_id"]})
    assert result["segments"] == [{"start_ms": 1000, "end_ms": 2000, "hazard_type": "휘도 플래시",
                                   "display": "휘도 플래시"}]
    assert result["engine_version"] == "lumi-1.1@abc123def456" and result["engine"]["model_id"] == "lumi-partial-1-1"
    assert result["hazard_types_checked"] == ["휘도 플래시", "정적 공간 패턴"]
    assert result["display"] == {"휘도 플래시": "휘도 플래시", "정적 공간 패턴": "공간 패턴"}
    assert result["correction"] == {"status": "not_requested", "videos": []} and result["cached"] is False
    assert result["decision_authority"] == "lumi-1.1"                    # P5: 판정 소스
    assert engine() == 1


async def test_verify_mode_writes_corrected_video_in_the_dedicated_allowed_folder(tmp_path, media, engine):
    server = server_for(tmp_path, media)
    started = await call(server, "start_detection", {"video_path": str(media / "clip.mp4"),
                                                     "model_id": "lumi-partial-b2", "analysis_mode": "verify",
                                                     "hazard_types": ["휘도 플래시"]})
    assert (await finished(server, started["job_id"]))["status"] == "completed"
    result = await call(server, "get_detection_result", {"job_id": started["job_id"]})
    assert result["correction"]["status"] == "verified"
    [video] = result["correction"]["videos"]
    path = Path(video["path"])
    assert video["reduction_percent"] == 30 and path.is_file()
    assert path.parent == (tmp_path / "lumi-corrected").resolve() / started["job_id"]   # 업로드 폴더와 섞지 않는다
    assert not (media / "lumi-corrected").exists()
    assert result["hazard_types_checked"] == ["휘도 플래시"]
    # 보정본 폴더가 허용 폴더가 아니면 verify 작업을 시작하지 않는다.
    with pytest.raises(ToolError, match="LUMI_ALLOWED_DIRS"):
        await server_for(tmp_path, media, corrected=False).call_tool(
            "start_detection", {"video_path": str(media / "clip.mp4"), "analysis_mode": "verify"})


async def test_bad_requests_are_refused_before_a_job_starts(tmp_path, media, engine):
    server = server_for(tmp_path, media)
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"x")
    for arguments, message in [
        ({"video_path": str(outside)}, "허용 폴더"),
        ({"video_path": str(media / "clip.mp4"), "model_id": "lumi-grid-1-2"}, "판정 권한"),
        ({"video_path": str(media / "clip.mp4"), "model_id": "lumi-partial-b2",
          "hazard_types": ["동적 공간 패턴"]}, "위험 유형"),
        ({"video_path": str(media / "clip.mp4"), "analysis_mode": "fix"}, "분석 모드"),
    ]:
        with pytest.raises(ToolError, match=message):
            await server.call_tool("start_detection", arguments)
    with pytest.raises(ToolError, match="작업 ID"):
        await server.call_tool("get_detection_status", {"job_id": "../../etc"})
    assert engine() == 0


async def test_web_and_mcp_share_one_engine_run_e01x(tmp_path, media, engine, monkeypatch):
    """E01x: 웹(lumi_engine + 공용 캐시)과 MCP가 같은 요청을 거의 동시에 보내도 엔진은 한 번만 돌고 결과가 같다."""
    monkeypatch.setenv("LUMI_FAKE_SLEEP", "0.5")
    server = server_for(tmp_path, media)
    video = media / "clip.mp4"
    web_cache = lumi_engine.EngineCache(lumi_engine.default_cache_dir())   # 웹 백엔드와 같은 기본 폴더
    web = asyncio.create_task(lumi_engine.run_engine(
        video, "lumi-partial-1-1", "detect", ["휘도 플래시"], output_path=tmp_path / "web" / "processed.mp4",
        cache=web_cache))
    await asyncio.sleep(0.1)
    started = await call(server, "start_detection", {"video_path": str(video), "model_id": "lumi-partial-1-1",
                                                     "hazard_types": ["휘도 플래시"]})
    web_result = await web
    assert (await finished(server, started["job_id"]))["status"] == "completed"
    mcp_result = await call(server, "get_detection_result", {"job_id": started["job_id"]})
    web_detections = web_result.detections()
    assert [{key: item[key] for key in ("start_ms", "end_ms", "hazard_type")} for item in mcp_result["segments"]] == [
        {key: item[key] for key in ("start_ms", "end_ms", "hazard_type")} for item in web_detections["segments"]]
    assert mcp_result["engine"] == web_detections["engine"] and mcp_result["cached"] is True
    assert web_result.cached is False and engine() == 1


async def test_detection_waits_while_another_process_holds_the_engine_t03x(tmp_path, media, engine):
    """T03x: 웹이 분석 중이면(다른 프로세스가 엔진 작업 잠금을 잡음) start_detection은 기다렸다가 끝난다."""
    server = server_for(tmp_path, media)
    lock_path = lumi_engine.default_cache_dir() / "engine.lock"
    root = Path(__file__).resolve().parents[2]
    holder = subprocess.Popen([sys.executable, "-c", HOLD_LOCK, str(lock_path)], cwd=root,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        assert EngineLock(lock_path).try_acquire() is None
        started = await call(server, "start_detection", {"video_path": str(media / "clip.mp4")})
        async with asyncio.timeout(30):
            while (status := await call(server, "get_detection_status", {"job_id": started["job_id"]}))[
                    "stage"] != WAITING:
                await asyncio.sleep(0.05)
        await asyncio.sleep(1.2)
        status = await call(server, "get_detection_status", {"job_id": started["job_id"]})
        assert status["status"] == "queued" and status["stage"] == WAITING and engine() == 0
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(timeout=10)
        assert (await finished(server, started["job_id"]))["status"] == "completed" and engine() == 1
    finally:
        if holder.poll() is None:
            holder.kill()
        holder.wait(timeout=10)


async def test_pipeline_detections_come_from_the_shared_engine_cache(tmp_path, media, engine):
    """start_pipeline_analysis(model_id)가 쓰는 detections: 웹과 같은 엔진 결과 캐시에서 온다."""
    service = DetectionService(Settings(data_dir=tmp_path / "data", allowed_dirs=(media,), model_version=""))
    data = await service.pipeline_detections(media / "clip.mp4", "lumi-partial-1-1")
    assert data["engine"]["name"] == "lumi-1.1" and data["segments"][0]["start_ms"] == 1000
    assert await service.pipeline_detections(media / "clip.mp4", "lumi-partial-1-1") == data and engine() == 1
    with pytest.raises(ValueError, match="판정 권한"):
        await service.pipeline_detections(media / "clip.mp4", "lumi-grid-1-2")
    assert not [path for path in (tmp_path / "data" / "detections").iterdir()]   # 임시 출력 폴더를 남기지 않는다


def test_lock_is_exclusive_and_released():
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        lock = EngineLock(Path(folder) / "engine.lock")
        first = lock.try_acquire()
        assert first is not None and lock.try_acquire() is None
        EngineLock.release(first)
        second = lock.try_acquire()
        assert second is not None
        EngineLock.release(second)


def test_job_record_is_plain_json(tmp_path, media, engine):
    async def scenario():
        server = server_for(tmp_path, media)
        started = await call(server, "start_detection", {"video_path": str(media / "clip.mp4")})
        await finished(server, started["job_id"])
        return started["job_id"]

    job_id = asyncio.run(scenario())
    record = json.loads((tmp_path / "data" / "detections" / job_id / "job.json").read_text(encoding="utf-8"))
    assert record["status"] == "completed" and record["model_id"] == "lumi-partial-1-1", record["error"]
