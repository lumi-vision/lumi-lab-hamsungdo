"""게이트형 파이프라인 건너뛰기 자막의 플레이어 표시 (기존 경고 자막 흐름과 분리)."""

import asyncio
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from lumi_pipeline.subtitles import MISSING_SCENE_LINE
from player.mcp_client import MCPClient, MCPToolError
from player.skip_subtitles import MISSING_LINE, SkipTimeline, parse_pipeline_result
from player.ui import NetworkWorker, PlayerWindow
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import CancelAnalysisResponse, CapabilitiesResponse, JobStatusResponse, StartAnalysisResponse

MEDIA = "a" * 64


def record(start, end, hazard, *, scene="무대 위에서 가수가 노래함", reason="밝기가 빠르게 바뀌어 건너뛰었어요.",
           uncertain=False, subtitle=True):
    return {
        "segment": {"segment_id": f"{MEDIA[:12]}-s001", "start_ms": start, "end_ms": end, "hazard_type": hazard},
        "gate": {"uncertain": uncertain, "reasons": ["SCORE_MARGIN"] if uncertain else []},
        "subtitle": {"scene_line": scene, "reason_line": reason, "warning_line": "가수"} if subtitle else None,
    }


def payload(media_id=MEDIA):
    return {"media_id": media_id, "segments": [
        record(1000, 2000, "휘도 플래시"),
        record(1000, 2000, "교집합"),                                    # 같은 문장은 한 번만 표시
        record(2500, 3000, "정적 공간 패턴", scene="줄무늬 옷을 입은 사람", reason="반복 무늬가 있어 건너뛰었어요.",
               uncertain=True),
        record(4000, 4500, "적색 플래시", subtitle=False),
    ]}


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


def test_missing_line_matches_pipeline_wording():
    assert MISSING_LINE == MISSING_SCENE_LINE


def test_timeline_shows_server_lines_in_half_open_intervals():
    result = parse_pipeline_result(payload())
    assert len(result.cues) == 4 and result.uncertain_count == 1
    timeline = SkipTimeline()
    timeline.load(result)
    expected = {
        999: "", 1000: "무대 위에서 가수가 노래함\n밝기가 빠르게 바뀌어 건너뛰었어요.", 1999: "무대 위에서 가수가 노래함\n밝기가 빠르게 바뀌어 건너뛰었어요.",
        2000: "", 2500: "줄무늬 옷을 입은 사람\n반복 무늬가 있어 건너뛰었어요.", 3000: "",
        4000: f"[적색 플래시] {MISSING_LINE}",                            # 실패는 지어내지 않고 그대로 알린다
    }
    for position, text in expected.items():
        assert timeline.text_at(position, MEDIA) == text, position
    assert timeline.text_at(1500, "b" * 64) == ""
    timeline.clear()
    assert timeline.text_at(1500, MEDIA) == ""


@pytest.mark.parametrize("broken", [
    None, {"media_id": MEDIA}, {"media_id": "", "segments": []},
    {"media_id": MEDIA, "segments": [record(2000, 2000, "휘도 플래시")]},
    {"media_id": MEDIA, "segments": [record(1.5, 2000, "휘도 플래시")]},
    {"media_id": MEDIA, "segments": [record(1000, 2000, "휘도 플래시", scene="  ")]},
    {"media_id": MEDIA, "segments": [record(1000, 2000, "휘도 플래시")] * 101},
])
def test_parse_rejects_malformed_results(broken):
    with pytest.raises((ValueError, KeyError, TypeError, AttributeError)):
        parse_pipeline_result(broken)


@pytest.mark.asyncio
async def test_client_uses_only_pipeline_tools(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        if name == "get_pipeline_result":
            return payload()
        if name == "cancel_pipeline_analysis":
            return {"job_id": "job", "media_id": MEDIA, "status": "cancelled", "stage": "cancelled", "progress": 0,
                    "error_message": None, "cancelled": True}
        return {"job_id": "job", "media_id": MEDIA, "status": "queued", "cached": False}

    monkeypatch.setattr(client, "_call", call)
    assert (await client.start_pipeline_analysis("video.mp4")).status == "queued"
    assert len((await client.get_pipeline_result("job")).cues) == 4
    assert (await client.cancel_pipeline_analysis("job")).cancelled is True
    assert [name for name, _ in calls] == ["start_pipeline_analysis", "get_pipeline_result", "cancel_pipeline_analysis"]
    assert calls[1][1] == {"job_id": "job", "format": "json"}

    async def broken(name, arguments):
        return {"media_id": MEDIA, "segments": [{"segment": {}}]}

    monkeypatch.setattr(client, "_call", broken)
    with pytest.raises(MCPToolError, match="건너뛰기 자막"):
        await client.get_pipeline_result("job")


@pytest.mark.parametrize("cancel", [False, True])
def test_worker_pipeline_path_emits_skip_subtitles_only(app, tmp_path, cancel):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"local video")
    identity = identify_media(video)
    worker = NetworkWorker("http://127.0.0.1:8000/mcp")
    cancellation = asyncio.Event()
    calls, skips, results, errors = [], [], [], []
    worker.skip_subtitles_ready.connect(lambda generation, result: skips.append(result))
    worker.result_ready.connect(lambda generation, result: results.append(result))
    worker.operation_error.connect(lambda generation, message: errors.append(message))

    class FakeClient:
        async def start_pipeline_analysis(self, path):
            calls.append(("start", path))
            if cancel:
                cancellation.set()
            return StartAnalysisResponse(job_id="job", media_id=identity.media_id, status="queued")

        async def get_pipeline_status(self, job_id):
            calls.append(("status", job_id))
            return JobStatusResponse(job_id=job_id, media_id=identity.media_id, status="completed", progress=100)

        async def get_pipeline_result(self, job_id):
            calls.append(("result", job_id))
            return parse_pipeline_result(payload(identity.media_id))

        async def cancel_pipeline_analysis(self, job_id):
            calls.append(("cancel", job_id))
            return CancelAnalysisResponse(job_id=job_id, status="cancelled", cancelled=True)

    worker.client = FakeClient()

    async def run():
        async def snapshot():
            return identity
        await worker._analyze(1, str(video), cancellation, asyncio.create_task(snapshot()), pipeline=True)

    asyncio.run(run())
    assert calls[0] == ("start", str(video)) and not errors and results == []
    if cancel:
        assert calls[-1] == ("cancel", "job") and skips == []
    else:
        assert calls[-1] == ("result", "job") and skips[0].media_id == identity.media_id


def test_worker_reports_pipeline_tool_availability(app):
    worker = NetworkWorker("http://127.0.0.1:8000/mcp")
    available = []
    worker.pipeline_available.connect(available.append)

    class FakeClient:
        tools = ["get_capabilities", "start_analysis", "get_job_status", "get_analysis_result", "cancel_analysis"]

        async def list_tools(self):
            return self.tools

        async def get_capabilities(self):
            return CapabilitiesResponse(model_version="scene", ready=False)

    worker.client = FakeClient()
    asyncio.run(worker._connect())
    worker.client.tools = worker.client.tools + ["start_pipeline_analysis", "get_pipeline_status",
                                                 "get_pipeline_result", "cancel_pipeline_analysis"]
    asyncio.run(worker._connect())
    assert available == [False, True]


def test_window_shows_skip_line_separately_from_warning_captions(window, tmp_path, monkeypatch):
    commands = []
    monkeypatch.setattr(window.worker, "submit", lambda *args: commands.append(args))   # 종료 전에 원래대로 돌린다
    assert window.pipeline_button.isEnabled() is False
    window._pipeline_available(True)
    assert window.pipeline_button.isEnabled() is False                # 영상이 없으면 시작할 수 없다
    video = tmp_path / "skip.mp4"
    video.write_bytes(b"local video")
    window.open_video(video)
    assert window.pipeline_button.isEnabled() is True
    window.media_id = MEDIA
    window.start_pipeline_analysis()
    assert commands[-1] == ("analyze_pipeline", window.generation, str(video.absolute()))
    assert window.pipeline_button.isEnabled() is False and window.hazard_button.isEnabled() is False

    window._skip_ready(window.generation, parse_pipeline_result(payload()))
    window._analysis_finished(window.generation)
    assert window.pipeline_button.isEnabled() is True
    assert "위험 구간 4개 · 불확실 1개" in window.analysis_label.text()
    window._refresh_skip(1500)
    assert window.skip_label.text() == "무대 위에서 가수가 노래함\n밝기가 빠르게 바뀌어 건너뛰었어요."
    assert window.skip_label.isVisibleTo(window)
    assert window.timeline.segments == [] and window.caption_label.text() == ""   # 경고 자막 흐름은 그대로
    window._refresh_skip(2000)
    assert window.skip_label.text() == "" and not window.skip_label.isVisibleTo(window)
    window.caption_toggle.setChecked(False)
    window._refresh_skip(1500)
    assert window.skip_label.text() == ""
    window.caption_toggle.setChecked(True)

    window._skip_ready(window.generation - 1, parse_pipeline_result(payload()))     # 이전 영상의 늦은 결과
    window._skip_ready(window.generation, parse_pipeline_result(payload("b" * 64)))  # 다른 영상 결과
    assert window.skip_timeline.result.media_id == MEDIA
    window.open_video(video)
    assert window.skip_timeline.result is None and window.skip_label.text() == ""
    window._connection_changed(False, "끊김")
    assert window.pipeline_button.isEnabled() is False
