"""V2.5 M3: the web backend starts and follows the explanation pipeline over MCP without ever failing a job."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from server import b2_runtime, pipeline_adapter
from server.contracts import B2_ENGINE_NAMES, B2_HAZARD_TYPES
from server.db import Store
from server.main import create_app

LUMI10, LUMI11 = "lumi-partial-b2", "lumi-partial-1-1"
PIPELINE_JOB = "a" * 64  # the pipeline job of a LUMI 1.1 analysis
PIPELINE_JOBS = {"lumi-1.1": PIPELINE_JOB, "lumi-1.0": "b" * 64}
MEDIA_ID = "0123456789ab" + "0" * 52
SEGMENTS = [{"start": 1 / 30, "end": 0.1, "risk": "휘도 플래시"}]
SCENE = "무대 위에서 가수가 노래하고 있어요."
REASON = "화면이 밝아졌다 어두워지는 깜박임이 빠르게 반복돼 건너뛰었어요."
CLEARED_ENV = ("LUMI_PASSWORD", "LUMI_PUBLIC", "LUMI_B2_REMOTE", "COLAB_API_URL", "COLAB_CUSTOM_READY",
               "SUBTITLE_HANDLER", "SUBTITLE_MCP_URL", "LUMI_PIPELINE_MCP_URL", "LUMI_PIPELINE_TIMEOUT")


def segment_id(index=1):
    return f"{MEDIA_ID[:12]}-s{index:03d}"


def pipeline_record(start_ms=33, end_ms=100, hazard="휘도 플래시", *, index=1, engine="lumi-1.1", scene=SCENE,
                    reason=REASON, low_info=False, subtitle=True, vlm_text="무대 위 가수"):
    """One `SegmentRecord` as `get_pipeline_result`/`get_segment_evidence` return it (lumi_pipeline.contracts)."""
    return {
        "media_id": MEDIA_ID,
        "segment": {"segment_id": segment_id(index), "start_ms": start_ms, "end_ms": end_ms, "hazard_type": hazard,
                    "source": "vendor", "model": {"name": engine, "version": "34631c2836f5"},
                    "score": None, "score_max": None, "threshold": None, "model_extra": {}},
        "evidence": {"keyframes_ms": [start_ms], "scene": {"text": vlm_text, "backend": "fake", "model": "fake",
                                                           "low_info": low_info}},
        "gate": {"uncertain": low_info, "reasons": ["VLM_LOW_INFO"] if low_info else [], "config_hash": "0" * 12},
        # warning_line is the pipeline's hazard-type template (no scene content); the web never shows it.
        "subtitle": {"scene_line": scene, "reason_line": reason, "warning_line": "섬광이 빠르게 반복돼요",
                     "source": "pipeline", "low_info": low_info} if subtitle else None,
        "errors": {} if subtitle else {"subtitle": "가짜 LLM 실패"},
        "pipeline_version": "test", "created_at": "2026-12-07T00:00:00Z",
    }


def measurement_record(model_id=LUMI11, status="completed", segments=SEGMENTS):
    name = B2_ENGINE_NAMES[model_id]
    if status != "completed":
        return {"format": "lumi-measurements/1", "status": status, "error": "ValueError: 프레임 측정 오류"}
    return {
        "format": "lumi-measurements/1", "status": "completed",
        "engine": {"model_id": model_id, "name": name, "version": "34631c2836f5",
                   "hazard_types_supported": list(B2_HAZARD_TYPES[model_id]),
                   "viewing": {"profile": "laptop", "l_max_cd_m2": 200.0, "analysis_max_width": 640}},
        "engine_source": "test", "hazard_types_checked": list(B2_HAZARD_TYPES[model_id]),
        "device": "cpu", "fps": 30.0, "frames": 3,
        "criteria": {"pattern_area_min": 0.4, "pattern_min_pairs": 6},
        "measurements": {"frame_ms": [0, 33, 67], "hazard_labels": ["안전"] * 3, "is_dangerous": [False] * 3,
                         "lum_step_area": [0.0, 0.3, 0.3], "pattern_area": [0.41, 0.44, None],
                         "pattern_pairs": [6, 9, None], "pattern_cpd": [2.1, 2.3, None],
                         "pattern_is_dynamic": [False] * 3},
        "unmeasured": [], "masks": None,
        "segments": [{"hazard_type": item["risk"], "start": item["start"], "end": item["end"],
                      "start_frame": 1, "end_frame": 3, "peak_risk": {"calibrated": 0.71}, "mask": None}
                     for item in segments],
    }


class FakeMcp:
    """Scripted pipeline server: the statuses are returned in order, the last one repeats.

    `records` maps a pipeline job id to its segment records; each LUMI version gets its own pipeline job.
    """

    def __init__(self, statuses=("queued", "running", "completed"), *, start_status="queued", error_message=None,
                 records=None):
        self.statuses = list(statuses)
        self.start_status = start_status
        self.error_message = error_message
        self.records = records if records is not None else {PIPELINE_JOB: [pipeline_record()]}
        self.down = False          # every call: connection refused
        self.silent = False        # every call: no answer (hangs)
        self.lost = set()          # segment ids whose evidence call loses the connection
        self.calls = []
        self.started = threading.Event()
        self.notice = None         # get_pipeline_capabilities: privacy_notice (M7)

    def names(self):
        return [name for name, _ in self.calls]

    async def call(self, name, arguments, timeout=30.0):
        self.calls.append((name, arguments))
        if self.down or arguments.get("segment_id") in self.lost:
            raise httpx.ConnectError("MCP 서버가 꺼져 있음")
        if self.silent:
            await asyncio.sleep(3600)
        if name == "start_pipeline_analysis":
            self.started.set()
            job_id = PIPELINE_JOBS[arguments["detections"]["engine"]["name"]]
            return {"job_id": job_id, "media_id": MEDIA_ID, "status": self.start_status, "cached": False}
        if name == "get_pipeline_status":
            state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return {"job_id": arguments["job_id"], "status": state, "stage": "subtitles", "progress": 50,
                    "error_message": self.error_message if state == "failed" else None}
        if name == "get_pipeline_result":
            return {"media_id": MEDIA_ID, "segments": self.records.get(arguments["job_id"], [])}
        if name == "get_segment_evidence":
            for record in self.records.get(arguments["job_id"], []):
                if record["segment"]["segment_id"] == arguments["segment_id"]:
                    return record
            raise pipeline_adapter.PipelineError("이 작업에서 해당 구간을 찾을 수 없습니다.")
        if name == "get_pipeline_capabilities":
            return {"ready": True, "vlm_backend": "openai", "vlm_model": "gpt-4.1-mini",
                    "privacy_notice": self.notice, "daily_request_limit": 30, "daily_requests_used": 0}
        if name == "cancel_pipeline_analysis":
            return {"job_id": arguments["job_id"], "status": "cancelled", "cancelled": True}
        raise AssertionError(name)


@pytest.fixture()
def environment(monkeypatch):
    for name in CLEARED_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LUMI_PIPELINE_POLL_SECONDS", "0.01")
    monkeypatch.setattr(b2_runtime, "local_python", lambda: "test-python")
    return monkeypatch


def connect(environment, fake, url="http://127.0.0.1:8000/mcp"):
    environment.setenv("LUMI_PIPELINE_MCP_URL", url)
    if fake is not None:
        environment.setattr(pipeline_adapter, "McpPipeline", lambda address: fake)


def lumi_run(environment, record=None, *, before_finish=None, segments=SEGMENTS):
    """Stand in for the LUMI subprocess: save the original check's measurements, then finish."""
    async def infer(source, destination, model_id, *, analysis_mode, hazard_types, on_progress):
        if record is not False:
            data = record or measurement_record(model_id)
            (destination.parent / pipeline_adapter.MEASUREMENTS_FILE).write_text(json.dumps(data), encoding="utf-8")
        if before_finish is not None:
            await before_finish()
        return {"kind": "detection", "verified_strengths": [], "danger_segments": segments}

    environment.setattr(b2_runtime, "infer", infer)


def upload(client):
    response = client.post("/api/videos", files={"file": ("clip.mp4", b"test-video", "video/mp4")})
    assert response.status_code == 201
    return response.json()


def analyse(client, model_id=LUMI11, video=None):
    video = video or upload(client)
    response = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"], "model_id": model_id,
                                              "analysis_mode": "detect"})
    assert response.status_code == 202
    return video, response.json()["id"]


def job(client, job_id):
    return next(item for item in client.get("/api/jobs").json() if item["id"] == job_id)


def wait(client, job_id, condition, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        current = job(client, job_id)
        if condition(current):
            return current
        time.sleep(0.02)
    raise AssertionError(job(client, job_id))


def settled(item):
    return item["status"] in ("completed", "failed", "cancelled") and item.get("pipeline_status") not in pipeline_adapter.ACTIVE


# --- conversion ---------------------------------------------------------------------------------------

def test_detections_convert_seconds_to_ms_and_keep_numbers_only():
    detections = pipeline_adapter.detections_from_measurements(measurement_record(), LUMI11)
    assert detections["engine"]["name"] == "lumi-1.1" and detections["engine"]["version"] == "34631c2836f5"
    assert detections["segments"] == [{"start_ms": 33, "end_ms": 100, "hazard_type": "휘도 플래시",
                                       "peak_risk": {"calibrated": 0.71}}]
    # Judgment labels and flags stay in the file; the pipeline gets measured numbers (null = not measured).
    assert detections["measurements"] == {"frame_ms": [0, 33, 67], "lum_step_area": [0.0, 0.3, 0.3],
                                          "pattern_area": [0.41, 0.44, None], "pattern_pairs": [6, 9, None],
                                          "pattern_cpd": [2.1, 2.3, None]}
    assert detections["criteria"] == {"pattern_area_min": 0.4, "pattern_min_pairs": 6}
    assert detections["hazard_types_checked"] == list(B2_HAZARD_TYPES[LUMI11])


def test_unmeasured_judgment_flags_are_not_passed_as_numbers():
    # Patterns unchecked: the 1.1 flag column is all null in the file (M2b) but is still a verdict, not a measure.
    record = measurement_record()
    record["measurements"] |= {"pattern_is_dynamic": [None] * 3, "pattern_area": [None] * 3}
    measurements = pipeline_adapter.detections_from_measurements(record, LUMI11)["measurements"]
    assert "pattern_is_dynamic" not in measurements and measurements["pattern_area"] == [None] * 3


def test_rounding_never_empties_a_segment():
    record = measurement_record(segments=[{"start": 0.0004, "end": 0.0006, "risk": "휘도 플래시"}])
    assert pipeline_adapter.detections_from_measurements(record, LUMI11)["segments"] == [
        {"start_ms": 0, "end_ms": 1, "hazard_type": "휘도 플래시", "peak_risk": {"calibrated": 0.71}}]


@pytest.mark.parametrize(("record", "message"), [
    (measurement_record(status="failed"), "저장하지 못해"),
    (measurement_record("lumi-partial-b2"), "버전이 분석 작업과 달라"),
    ({"format": "other"}, "형식을 알 수 없어"),
    ({**measurement_record(), "segments": [{"start": 1}]}, "형식이 올바르지 않아"),
])
def test_unusable_measurements_are_refused(record, message):
    with pytest.raises(pipeline_adapter.PipelineError, match=message):
        pipeline_adapter.detections_from_measurements(record, LUMI11)


@pytest.mark.parametrize(("url", "accepted"), [
    ("http://127.0.0.1:8000/mcp", True), ("http://localhost:8000/mcp", True), ("http://[::1]:8000/mcp", True),
    ("https://127.0.0.1:8000/mcp", False), ("http://192.168.0.10:8000/mcp", False), ("http://example.com/mcp", False),
])
def test_pipeline_server_must_be_on_this_pc(monkeypatch, url, accepted):
    monkeypatch.setenv("LUMI_PIPELINE_MCP_URL", url)
    if accepted:
        assert pipeline_adapter.pipeline_url() == url
    else:
        with pytest.raises(ValueError, match="같은 PC"):
            pipeline_adapter.pipeline_url()


# --- MCP client against a real Streamable HTTP server ---------------------------------------------------

@pytest.fixture()
def tool_server():
    import uvicorn
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("pipeline-test", stateless_http=True)

    @server.tool()
    def echo(value: int) -> dict[str, int]:
        return {"value": value}

    @server.tool()
    def refuse() -> dict:
        raise ValueError("허용 폴더 밖의 영상이에요.")

    @server.tool()
    async def stall() -> dict:
        await asyncio.sleep(3)
        return {}

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    runner = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not runner.started:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}/mcp"
    runner.should_exit = True
    thread.join(10)


def test_mcp_client_returns_structured_results_and_tool_errors(tool_server):
    client = pipeline_adapter.McpPipeline(tool_server)
    assert asyncio.run(client.call("echo", {"value": 3})) == {"value": 3}
    with pytest.raises(pipeline_adapter.PipelineError, match="^허용 폴더 밖의 영상이에요.$"):
        asyncio.run(client.call("refuse", {}))
    with pytest.raises(pipeline_adapter.PipelineError, match=pipeline_adapter.NO_RESPONSE):
        asyncio.run(client.call("stall", {}, timeout=0.3))


# --- web jobs -----------------------------------------------------------------------------------------

def test_pipeline_starts_right_after_the_original_check_and_saves_its_result(environment, tmp_path):
    fake = FakeMcp()
    connect(environment, fake)
    release = threading.Event()

    async def correction_still_running():
        # The analysis only finishes after the pipeline was started from the saved original check.
        assert await asyncio.to_thread(fake.started.wait, 5)
        release.set()

    lumi_run(environment, before_finish=correction_still_running)
    with TestClient(create_app(tmp_path)) as client:
        video, job_id = analyse(client)
        done = wait(client, job_id, settled)
    assert release.is_set()
    # The LUMI segment is unchanged; the pipeline only adds its id and saved subtitle (M4).
    assert done["status"] == "completed" and done["result"]["pipeline_job_id"] == PIPELINE_JOB
    assert done["result"]["pipeline_engine"] == "lumi-1.1"
    assert done["result"]["danger_segments"] == [{**SEGMENTS[0], "scene": SCENE, "reason": REASON,
                                                  "low_info": False, "segment_id": segment_id()}]
    assert (done["pipeline_status"], done["pipeline_job_id"], done["pipeline_progress"]) == ("completed", PIPELINE_JOB, 100)
    assert done["pipeline_error"] is None
    name, arguments = fake.calls[0]
    assert name == "start_pipeline_analysis" and arguments["retry_failed"] is True
    assert Path(arguments["video_path"]) == tmp_path.resolve() / "videos" / (video["id"] + ".mp4")
    assert arguments["detections"]["engine"]["model_id"] == LUMI11
    assert arguments["detections"]["segments"][0]["start_ms"] == 33
    assert fake.names()[1:] == ["get_pipeline_status"] * 3 + ["get_pipeline_result"]
    saved = json.loads((tmp_path / "results" / job_id / pipeline_adapter.RESULT_FILE).read_text(encoding="utf-8"))
    assert saved["segments"][0]["segment"]["segment_id"] == segment_id()


def test_w02_unreachable_mcp_server_never_fails_the_analysis(environment, tmp_path):
    with socket.socket() as sock:  # a free port with nothing listening: the MCP server is off
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    connect(environment, None, f"http://127.0.0.1:{port}/mcp")
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        done = wait(client, job_id, settled, seconds=60)
    assert (done["status"], done["result"]["danger_segments"]) == ("completed", SEGMENTS)
    assert done["stage"].startswith("원본 검사 완료")
    assert (done["pipeline_status"], done["pipeline_error"]) == ("failed", pipeline_adapter.UNREACHABLE)
    assert not (tmp_path / "results" / job_id / pipeline_adapter.RESULT_FILE).exists()


def test_f02_pipeline_failure_keeps_the_warnings(environment, tmp_path):
    fake = FakeMcp(("running", "failed"), error_message="장면 설명(VLM) 단계에서 오류가 발생했습니다.")
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        done = wait(client, job_id, settled)
        assert client.get(f"/api/results/{job_id}/{pipeline_adapter.RESULT_FILE}").status_code == 404
    assert (done["status"], done["result"]["danger_segments"]) == ("completed", SEGMENTS)
    assert (done["pipeline_status"], done["pipeline_error"]) == ("failed", "장면 설명(VLM) 단계에서 오류가 발생했습니다.")


def test_failed_measurements_do_not_start_the_pipeline(environment, tmp_path):
    fake = FakeMcp()
    connect(environment, fake)
    lumi_run(environment, measurement_record(status="failed"))
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        done = wait(client, job_id, settled)
    assert done["status"] == "completed" and done["pipeline_status"] == "failed"
    assert "저장하지 못해" in done["pipeline_error"] and fake.calls == []


@pytest.mark.parametrize("shared", [False, True])
def test_cancelling_the_analysis_cancels_its_pipeline(environment, tmp_path, shared):
    fake = FakeMcp(("running",))
    connect(environment, fake)
    lumi_run(environment, before_finish=lambda: asyncio.sleep(60))
    with TestClient(create_app(tmp_path)) as client:
        video, job_id = analyse(client)
        wait(client, job_id, lambda item: item.get("pipeline_status") == "running")
        if shared:  # another finished analysis still follows the same (content-cached) pipeline job
            client.app.state.store.put("jobs", {"id": "other", "video_id": video["id"], "kind": "analysis",
                                                "status": "completed", "pipeline_job_id": PIPELINE_JOB,
                                                "pipeline_status": "running"})
        assert client.post(f"/api/jobs/{job_id}/cancel").json()["status"] == "cancelled"
        done = wait(client, job_id, settled)
    assert (done["status"], done["pipeline_status"]) == ("cancelled", "cancelled")
    assert ("cancel_pipeline_analysis" in fake.names()) is not shared


def test_pipeline_timeout_is_a_failed_explanation(environment, tmp_path):
    environment.setenv("LUMI_PIPELINE_TIMEOUT", "0.2")
    fake = FakeMcp(("running",))
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        done = wait(client, job_id, settled)
    assert done["status"] == "completed" and done["pipeline_status"] == "failed"
    assert "시간이 초과" in done["pipeline_error"] and fake.names()[-1] == "cancel_pipeline_analysis"


def test_pipeline_address_off_this_pc_is_reported_without_calling_it(environment, tmp_path):
    environment.setenv("LUMI_PIPELINE_MCP_URL", "http://192.168.0.10:8000/mcp")
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        done = wait(client, job_id, settled)
    assert done["status"] == "completed" and done["pipeline_status"] == "failed"
    assert "같은 PC" in done["pipeline_error"] and done["pipeline_job_id"] is None


def test_experimental_models_and_unconnected_pipeline_add_nothing(environment, tmp_path):
    lumi_run(environment)
    with TestClient(create_app(tmp_path / "unconnected")) as client:  # LUMI_PIPELINE_MCP_URL is not set
        _, job_id = analyse(client)
        done = wait(client, job_id, lambda item: item["status"] == "completed")
    assert not any(key.startswith("pipeline_") for key in done)

    fake = FakeMcp()
    connect(environment, fake)
    environment.setenv("COLAB_API_URL", "https://example.invalid")

    async def remote(payload, output):
        return {"kind": "detection", "verified_strengths": [], "danger_segments": SEGMENTS}

    from server import integrations
    environment.setattr(integrations, "infer", remote)
    with TestClient(create_app(tmp_path / "experimental")) as client:
        video = upload(client)
        model = client.post("/api/models", files={"file": ("m.onnx", b"weights")}, data={"name": "m"}).json()
        job_id = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"],
                                                "model_id": model["id"]}).json()["id"]
        done = wait(client, job_id, lambda item: item["status"] == "completed")
    assert not any(key.startswith("pipeline_") for key in done) and fake.calls == []


def test_restart_resumes_finished_jobs_and_closes_interrupted_ones(environment, tmp_path):
    store = Store(tmp_path / "lumi.sqlite3")
    for job_id, status in (("finished", "completed"), ("interrupted", "running")):
        store.put("jobs", {"id": job_id, "video_id": "v", "kind": "analysis", "model_id": LUMI11, "status": status,
                           "pipeline_job_id": PIPELINE_JOB, "pipeline_status": "running"})
    store.close()
    (tmp_path / "results" / "finished").mkdir(parents=True)
    fake = FakeMcp(("running", "completed"))
    connect(environment, fake)
    with TestClient(create_app(tmp_path)) as client:
        finished = wait(client, "finished", settled)
        interrupted = job(client, "interrupted")
    assert finished["pipeline_status"] == "completed"
    assert (tmp_path / "results" / "finished" / pipeline_adapter.RESULT_FILE).is_file()
    assert (interrupted["status"], interrupted["pipeline_status"]) == ("failed", "cancelled")
    assert "start_pipeline_analysis" not in fake.names()


def test_deleting_the_video_stops_following_its_pipeline(environment, tmp_path):
    fake = FakeMcp(("running",))
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        video, job_id = analyse(client)
        wait(client, job_id, lambda item: item["status"] == "completed" and item.get("pipeline_status") == "running")
        assert client.delete(f"/api/videos/{video['id']}").json() == {"deleted": True}
        assert client.get("/api/jobs").json() == []
    assert fake.names()[-1] == "cancel_pipeline_analysis"
    assert not (tmp_path / "results" / job_id).exists()


def test_server_shutdown_keeps_the_pipeline_running_for_a_restart(environment, tmp_path):
    fake = FakeMcp(("running",))
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        _, job_id = analyse(client)
        wait(client, job_id, lambda item: item["status"] == "completed" and item.get("pipeline_status") == "running")
    assert "cancel_pipeline_analysis" not in fake.names()
    store = Store(tmp_path / "lumi.sqlite3")
    assert store.get("jobs", job_id)["pipeline_status"] == "running"
    store.close()


# --- real LUMI MCP server (hamsungdo root, separate Python) ---------------------------------------------

ROOT = Path(__file__).resolve().parents[2]
SERVER_PYTHON = os.getenv("LUMI_PIPELINE_TEST_PYTHON", "")


needs_root = pytest.mark.skipif(not Path(SERVER_PYTHON).is_file(),
                                reason="LUMI_PIPELINE_TEST_PYTHON(루트 MCP 서버를 실행할 Python)이 없습니다.")
VALIDATE = ("import json, sys; from lumi_pipeline.contracts import Detections; "
            "print(Detections.model_validate(json.load(sys.stdin)).engine.name)")


@needs_root
@pytest.mark.skipif(not Path(os.getenv("LUMI_B2_PYTHON", "")).is_file(),
                    reason="LUMI_B2_PYTHON(루미 엔진 실행 환경)이 없습니다.")
@pytest.mark.parametrize("version", ["1.0", "1.1"])
@pytest.mark.parametrize("hazard_types", [None, ["적색 플래시"]])
def test_real_engine_measurements_pass_the_pipeline_contract(tmp_path, version, hazard_types):
    from tests.test_measurements import run_real_engine

    _, record = run_real_engine(tmp_path, version, "detect", hazard_types)
    model_id = {"1.0": "lumi-partial-b2", "1.1": LUMI11}[version]
    detections = pipeline_adapter.detections_from_measurements(record, model_id)
    checked = subprocess.run([SERVER_PYTHON, "-B", "-c", VALIDATE], cwd=ROOT, input=json.dumps(detections),
                             capture_output=True, text=True, encoding="utf-8")
    assert checked.returncode == 0, checked.stderr[-3000:]
    assert checked.stdout.strip() == f"lumi-{version}"
    assert {"pattern_is_dynamic", "hazard_labels", "is_dangerous"}.isdisjoint(detections["measurements"])


@needs_root
def test_real_mcp_server_explains_the_lumi_segments(environment, tmp_path):
    import imageio_ffmpeg

    clip = tmp_path / "clip.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=white:s=160x90:r=30:d=2", "-vf", "negate=enable='lt(mod(n,5),2)'",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    web = tmp_path / "web"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp_path / "pipeline_fake_vlm.yaml"
    text = (ROOT / "lumi_pipeline" / "config" / "pipeline.yaml").read_text(encoding="utf-8")
    assert "backend: openai" in text   # 기본 백엔드(M7). 테스트는 실제 OpenAI를 부르지 않도록 fake로 바꾼다
    config.write_text(text.replace("backend: openai", "backend: fake", 1), encoding="utf-8")
    server_env = {**os.environ, "LUMI_HOST": "127.0.0.1", "LUMI_PORT": str(port),
                  "LUMI_DATA_DIR": str(tmp_path / "mcp-data"), "LUMI_ALLOWED_DIRS": str(web / "videos"),
                  "OPENAI_API_KEY": "", "LUMI_OPENAI_ENV_FILE": "",   # 루트 .env의 OpenAI 키를 읽지 않는다
                  "LUMI_PIPELINE_CONFIG": str(config), "LUMI_CAPTION_BACKEND": "mock",
                  "LUMI_MODEL_VERSION": "mock-v1", "LUMI_SCENE_DETECTION": "false", "PYTHONDONTWRITEBYTECODE": "1"}
    segments = [{"start": 0.2, "end": 1.2, "risk": "휘도 플래시"}]
    record = measurement_record(segments=segments)
    record["measurements"] = {"frame_ms": [round(index * 1000 / 30) for index in range(60)],
                              "lum_step_area": [0.3] * 60, "pattern_area": [None] * 60,
                              "pattern_pairs": [None] * 60, "pattern_cpd": [None] * 60}
    connect(environment, None, f"http://127.0.0.1:{port}/mcp")
    lumi_run(environment, record, segments=segments)
    with (tmp_path / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([SERVER_PYTHON, "-B", "-m", "server.main"], cwd=ROOT, env=server_env,
                                  stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 60
            while True:
                assert server.poll() is None and time.monotonic() < deadline, (tmp_path / "server.log").read_text(encoding="utf-8")
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                    break
                except OSError:
                    time.sleep(0.2)
            with TestClient(create_app(web)) as client:
                video = client.post("/api/videos", files={"file": ("clip.mp4", clip.read_bytes(), "video/mp4")}).json()
                job_id = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"], "model_id": LUMI11,
                                                        "analysis_mode": "detect"}).json()["id"]
                done = wait(client, job_id, settled, seconds=300)
                skip = {"view": "original", "start": 0.2, "end": 1.2}
                skipped = client.post(f"/api/jobs/{job_id}/skip-scene", json=skip).json()
                # M7: the fake backend sends nothing outside, so the real server words no notice.
                notice = client.get("/api/config").json()["explanation_notice"]
                # M8: the chatbot asks this real root MCP server (fake backend: no OpenAI request).
                chat = {"video_id": video["id"], "model_id": LUMI11, "analysis_job_id": job_id}
                answers = {name: client.post("/api/hazard-chat", json={**chat, **body}).json() for name, body in {
                    "inside": {"question": "이 장면은 왜 위험해?", "at_seconds": 0.5},
                    "whole": {"question": "이 영상 안전해? 위험 구간이 몇 개야?"},
                    "outside": {"question": "여기는 왜 위험해?", "at_seconds": 1.5},
                    "typed": {"question": "적색 플래시 기준이 뭐야?"},
                }.items()}
        finally:
            server.terminate()
            server.wait(timeout=10)
    assert done["status"] == "completed", done
    assert notice is None
    pipeline = {key: value for key, value in done.items() if key.startswith("pipeline_")}
    log = (tmp_path / "server.log").read_text(encoding="utf-8")
    assert done["pipeline_status"] == "completed", f"{pipeline}\n{log[-3000:]}"
    result = json.loads((web / "results" / job_id / pipeline_adapter.RESULT_FILE).read_text(encoding="utf-8"))
    assert [(item["segment"]["model"]["name"], item["segment"]["start_ms"], item["segment"]["end_ms"],
             item["segment"]["hazard_type"]) for item in result["segments"]] == [("lumi-1.1", 200, 1200, "휘도 플래시")]
    subtitle = result["segments"][0]["subtitle"]
    assert subtitle["scene_line"]
    # The 3-second warning is the hazard-type template only, never the (fake) VLM scene text.
    scene_text = result["segments"][0]["evidence"]["scene"]["text"]
    assert subtitle["warning_line"] == "섬광이 빠르게 반복돼요"
    assert [event["description"] for event in result["warning"]["events"]] == ["섬광이 빠르게 반복돼요"]
    assert scene_text not in json.dumps(result["warning"], ensure_ascii=False)
    # M4 (C05, W03): the skip caption is the saved subtitle read back with get_segment_evidence.
    [segment] = done["result"]["danger_segments"]
    assert segment["segment_id"] == result["segments"][0]["segment"]["segment_id"]
    assert (segment["scene"], segment["reason"]) == (subtitle["scene_line"], subtitle["reason_line"])
    ready = {"status": "ready", "scene": subtitle["scene_line"], "reason": subtitle["reason_line"],
             "low_info": subtitle["low_info"]}
    assert skipped == ready
    # M8 (A01): answers come from this job's pipeline and its engine (루미 1.1), never called safe.
    inside, whole, outside, typed = answers["inside"], answers["whole"], answers["outside"], answers["typed"]
    assert all(answer["error"] is None for answer in answers.values()), answers
    assert (inside["scope"], inside["engine"], inside["segment"]["segment_id"]) == ("segment", "루미 1.1", segment["segment_id"])
    assert "루미 1.1 규칙 엔진(LUMI)(lumi-1.1@" in inside["text"] and "루미 1.0" not in inside["text"]
    assert inside["sources"] and all(source["title"] for source in inside["sources"])
    assert whole["scope"] == "video" and "위험 구간 1개" in whole["text"] and "안전이 보장되지는 않" in whole["text"]
    assert outside["scope"] == "type" and outside["notices"][0].startswith("1.5초 위치에는 루미 1.1이(가) 검출한 위험 구간이 없어요.")
    assert typed["topic"] == "적색 플래시" and typed["sources"]
    # The MCP server is off now: skipping still works and the copy saved in this job's result is shown.
    with TestClient(create_app(web)) as client:
        assert client.post(f"/api/jobs/{job_id}/skip-scene", json=skip).json() == ready
        off = client.post("/api/hazard-chat", json={**chat, "question": "이 장면은 왜 위험해?", "at_seconds": 0.5}).json()
    assert off["error"]["code"] == "unreachable" and off["text"].endswith("재생·건너뛰기·자막은 그대로 쓸 수 있어요.")
