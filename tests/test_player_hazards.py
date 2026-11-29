"""Local hazard workflow uses MCP results and the original video timeline."""

import asyncio
import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from player.mcp_client import MCPClient, MCPToolError
from player.ui import NetworkWorker, PlayerWindow
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import AnalysisResult, CapabilitiesResponse, JobStatusResponse, StartAnalysisResponse


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    return application


@pytest.fixture
def window(app):
    widget = PlayerWindow(Settings(), connect_on_start=False)
    yield widget
    widget.close()
    deadline = time.monotonic() + 4
    while widget.worker.isRunning() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert not widget.worker.isRunning()


def result_payload(media_id="media-a"):
    return {
        "media_id": media_id, "model": "gemini-2.5-flash-lite", "time_unit": "ms", "lead_ms": 3000,
        "duration_ms": 6000, "metadata": {"duration_ms": 6000, "width": 160, "height": 90, "fps": 10},
        "events": [{"start_ms": 4000, "end_ms": 5500, "risk_types": ["적색 플래시"]}],
        "subtitles": [
            {"start_ms": 1000, "end_ms": 2000, "text": "[적색 플래시 · 3초 뒤] 경찰차가 보임"},
            {"start_ms": 2000, "end_ms": 3000, "text": "[적색 플래시 · 2초 뒤] 경찰차가 보임"},
            {"start_ms": 3000, "end_ms": 4000, "text": "[적색 플래시 · 1초 뒤] 경찰차가 보임"},
            {"start_ms": 4000, "end_ms": 5500, "text": "[적색 플래시 · 현재] 경찰차가 보임"},
        ],
    }


def analysis_result(media_id="media-a"):
    payload = result_payload(media_id)
    return AnalysisResult(
        media_id=media_id, feature="hazard_subtitles", model_version="gemini:gemini-2.5-flash-lite",
        metadata=payload["metadata"], results=payload["subtitles"], is_mock=False,
    )


@pytest.mark.asyncio
async def test_client_maps_hazard_result_into_validated_player_timeline(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        return result_payload()

    monkeypatch.setattr(client, "_call", call)
    result = await client.get_hazard_subtitle_result("job")
    assert calls == [("get_hazard_subtitle_result", {"job_id": "job"})]
    assert result.feature == "hazard_subtitles" and not result.is_mock
    assert result.results[0].start_ms == 1000
    assert "3초 뒤" in result.results[0].text


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [("lead_ms", 0), ("time_unit", "seconds"), ("duration_ms", 10)])
async def test_client_rejects_wrong_hazard_time_contract(monkeypatch, field, value):
    client = MCPClient("http://127.0.0.1:8000/mcp")

    async def call(*args):
        return {**result_payload(), field: value}

    monkeypatch.setattr(client, "_call", call)
    with pytest.raises(MCPToolError):
        await client.get_hazard_subtitle_result("job")


@pytest.mark.asyncio
async def test_client_start_and_cancel_only_use_hazard_tools(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        if name.startswith("start"):
            return {"job_id": "job", "media_id": "media-a", "status": "queued", "cached": False}
        return {"job_id": "job", "status": "cancelled", "cancelled": True, "progress": 0, "stage": "cancelled"}

    monkeypatch.setattr(client, "_call", call)
    assert (await client.start_hazard_subtitle_analysis("original.mp4", [], retry_failed=True)).job_id == "job"
    assert (await client.cancel_hazard_subtitle_analysis("job")).cancelled
    assert calls == [
        ("start_hazard_subtitle_analysis", {"video_path": "original.mp4", "hazards": [], "retry_failed": True}),
        ("cancel_hazard_subtitle_analysis", {"job_id": "job"}),
    ]


def test_hazard_file_accepts_array_and_bound_identity_but_rejects_other_video(tmp_path):
    path = tmp_path / "hazards.json"
    hazards = [{"start_ms": 4000, "end_ms": 5500, "risk_types": ["적색 플래시"]}]
    for payload in (hazards, {"hazards": hazards, "media_id": "media-a"}):
        path.write_text(json.dumps(payload), encoding="utf-8-sig")
        assert NetworkWorker._read_hazards(str(path), "media-a") == hazards
    path.write_text(json.dumps({"hazards": hazards, "media_id": "other"}), encoding="utf-8")
    with pytest.raises(ValueError, match="일치"):
        NetworkWorker._read_hazards(str(path), "media-a")
    for payload in ({}, ["invalid"], hazards * 101):
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(ValueError, match="배열"):
            NetworkWorker._read_hazards(str(path), "media-a")
    path.write_text("{" * 256001, encoding="utf-8")
    with pytest.raises(ValueError, match="너무 큽"):
        NetworkWorker._read_hazards(str(path), "media-a")


def test_hazard_ready_state_independent_of_general_scene_model(window, monkeypatch):
    window.video_path = "original.mp4"
    window._capabilities_ready(CapabilitiesResponse(model_version="unconfigured", ready=False))
    window._hazard_capabilities_ready({"ready": False, "configuration_message": "무료 프로젝트 확인 필요"})
    assert not window.hazard_button.isEnabled()
    assert "무료 프로젝트" in window.hazard_label.text()
    window._hazard_capabilities_ready({"ready": True, "model": "gemini-2.5-flash-lite"})
    assert window.hazard_button.isEnabled() and not window.analyze_button.isEnabled()
    assert "로컬 루미 위험 검출" in window.hazard_label.text()
    submitted = []
    monkeypatch.setattr(window.worker, "submit", lambda *args: submitted.append(args))
    window.start_hazard_analysis("hazards.json")
    assert submitted == [("analyze_hazards", window.generation, "original.mp4", "hazards.json")]
    assert window._analyzing and window.cancel_button.isEnabled()
    assert not window.hazard_button.isEnabled()
    window._analysis_finished(window.generation)
    assert window.hazard_button.isEnabled() and not window.analyze_button.isEnabled()


def test_open_video_starts_local_lumi_after_identity_without_json(window, monkeypatch, tmp_path):
    commands = []
    monkeypatch.setattr(window.worker, "submit", lambda *args: commands.append(args))
    window._hazard_capabilities_ready({"ready": True, "auto_detection": True, "model": "gemini-2.5-flash-lite"})
    video = tmp_path / "selected.mp4"
    video.write_bytes(b"identity-fixture")
    window.open_video(video)
    assert not any(item[0] == "analyze_hazards" for item in commands)
    identity = identify_media(video)
    window._identity_ready(window.generation, identity.media_id)
    analysis = [item for item in commands if item[0] == "analyze_hazards"]
    assert analysis == [("analyze_hazards", window.generation, str(video), None)]
    window._identity_ready(window.generation, identity.media_id)
    assert len([item for item in commands if item[0] == "analyze_hazards"]) == 1


def test_hazard_results_follow_seek_and_stale_video_guards(window):
    window.media_id = "media-a"
    window._result_ready(window.generation, analysis_result())
    assert window.caption_list.count() == 4
    assert "위험 자막 완료" in window.analysis_label.text()
    for position, expected in ((0, ""), (1000, "3초 뒤"), (2000, "2초 뒤"), (3000, "1초 뒤"), (4000, "현재"), (5500, "")):
        text = window.timeline.caption_at(position, window.media_id)
        assert expected in text if expected else text == ""
    window._result_ready(window.generation, analysis_result("other-video"))
    assert window.timeline.media_id == "media-a"
    assert window.timeline.caption_at(4000, "other-video") == ""


@pytest.mark.parametrize("cancel", [False, True])
def test_worker_uses_local_hazard_path_and_correct_cancel(app, tmp_path, cancel):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"local video")
    identity = identify_media(video)
    hazards = tmp_path / "hazards.json"
    hazards.write_text("[]", encoding="utf-8")
    worker = NetworkWorker("http://127.0.0.1:8000/mcp")
    cancellation = asyncio.Event()
    calls, results, errors = [], [], []
    worker.result_ready.connect(lambda generation, result: results.append(result))
    worker.operation_error.connect(lambda generation, message: errors.append(message))

    class FakeClient:
        async def start_hazard_subtitle_analysis(self, path, detected):
            calls.append(("start", path, detected))
            if cancel:
                cancellation.set()
            return StartAnalysisResponse(job_id="job", media_id=identity.media_id, status="queued")

        async def get_hazard_subtitle_status(self, job_id):
            calls.append(("status", job_id))
            return JobStatusResponse(job_id=job_id, media_id=identity.media_id, status="completed", progress=100)

        async def get_hazard_subtitle_result(self, job_id):
            calls.append(("result", job_id))
            return analysis_result(identity.media_id)

        async def cancel_hazard_subtitle_analysis(self, job_id):
            from shared.schemas import CancelAnalysisResponse
            calls.append(("cancel", job_id))
            return CancelAnalysisResponse(job_id=job_id, status="cancelled", cancelled=True)

    worker.client = FakeClient()

    async def run():
        async def snapshot():
            return identity
        await worker._analyze(1, str(video), cancellation, asyncio.create_task(snapshot()), hazards_file=str(hazards))

    asyncio.run(run())
    assert calls[0] == ("start", str(video), [])
    assert not errors
    if cancel:
        assert calls[-1] == ("cancel", "job") and results == []
    else:
        assert calls[-1] == ("result", "job") and results[0].media_id == identity.media_id


def test_worker_discovers_hazard_configuration_without_live_inference(app):
    worker = NetworkWorker("http://127.0.0.1:8000/mcp")
    received, connections = [], []
    worker.hazard_capabilities_ready.connect(received.append)
    worker.connection_changed.connect(lambda connected, message: connections.append(connected))

    class FakeClient:
        async def list_tools(self):
            return ["get_capabilities", "start_analysis", "get_job_status", "get_analysis_result", "cancel_analysis",
                    "get_hazard_subtitle_capabilities", "start_hazard_subtitle_analysis", "get_hazard_subtitle_status",
                    "get_hazard_subtitle_result", "cancel_hazard_subtitle_analysis"]

        async def get_capabilities(self):
            return CapabilitiesResponse(model_version="scene", ready=False)

        async def get_hazard_subtitle_capabilities(self):
            return {"ready": False, "configuration_message": "Free Tier 프로젝트 확인 필요"}

    worker.client = FakeClient()
    asyncio.run(worker._connect())
    assert connections == [True]
    assert received == [{"ready": False, "configuration_message": "Free Tier 프로젝트 확인 필요"}]


def test_worker_shutdown_cancels_server_hazard_job(app, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"local video")
    identity = identify_media(video)
    hazards = tmp_path / "hazards.json"
    hazards.write_text("[]", encoding="utf-8")
    worker = NetworkWorker("http://127.0.0.1:8000/mcp")
    entered = asyncio.Event()
    cancelled = []

    class FakeClient:
        async def start_hazard_subtitle_analysis(self, path, detected):
            return StartAnalysisResponse(job_id="job", media_id=identity.media_id, status="queued")

        async def get_hazard_subtitle_status(self, job_id):
            entered.set()
            await asyncio.Event().wait()

        async def cancel_hazard_subtitle_analysis(self, job_id):
            cancelled.append(job_id)

    worker.client = FakeClient()

    async def run():
        async def snapshot():
            return identity
        task = asyncio.create_task(worker._analyze(
            1, str(video), asyncio.Event(), asyncio.create_task(snapshot()), hazards_file=str(hazards),
        ))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert cancelled == ["job"]
