import asyncio
import os
import subprocess
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest

from player.mcp_client import MCPClient, MCPConnectionError, MCPToolError
from player.ui import NetworkWorker, PlayerWindow
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import AnalysisResult, CapabilitiesResponse, CaptionSegment, MediaMetadata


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
    assert not widget.worker.isRunning(), "Network thread failed to stop"


def example_result(media_id):
    return AnalysisResult(
        media_id=media_id,
        model_version="mock-v1",
        metadata=MediaMetadata(duration_ms=10_000, width=320, height=180, fps=25),
        results=[CaptionSegment(start_ms=0, end_ms=5000, text="[MOCK · 테스트 데이터] 구간 1")],
    )


def test_volume_captions_toggle_and_stale_result_guard(window):
    window.volume_slider.setValue(25)
    assert window.audio_output.volume() == pytest.approx(0.25)
    window.media_id = "media-a"
    window._result_ready(window.generation, example_result("media-a"))
    assert "테스트 데이터" in window.caption_label.text()
    assert window.caption_list.count() == 1
    window.caption_toggle.setChecked(False)
    assert window.caption_label.text() == ""
    window.caption_toggle.setChecked(True)
    assert "테스트 데이터" in window.caption_label.text()
    window._result_ready(window.generation, example_result("other-video"))
    assert window.timeline.media_id == "media-a"
    window._result_ready(window.generation - 1, example_result("media-a"))
    assert window.caption_list.count() == 1


def test_loading_new_video_clears_previous_timeline(window, tmp_path):
    window.media_id = "media-a"
    window._result_ready(window.generation, example_result("media-a"))
    path = tmp_path / "new-video.mp4"
    path.write_bytes(b"not a real video")
    old_generation = window.generation
    window.open_video(path)
    assert window.generation == old_generation + 1
    assert window.caption_label.text() == ""
    assert window.caption_list.count() == 0
    assert window.timeline.media_id is None
    window._result_ready(old_generation, example_result("media-a"))
    assert window.timeline.media_id is None
    assert window.play_button.isEnabled()  # playback remains independent of MCP


def test_job_progress_uses_percent_contract(window):
    window._job_changed(window.generation, {"status": "running", "progress": 42})
    assert window.progress_bar.value() == 42


def test_unconfigured_real_provider_disables_analysis_but_keeps_playback(window, tmp_path):
    capabilities = CapabilitiesResponse(
        model_version="gemini-test", provider="gemini", caption_backend="gemini",
        ready=False, configuration_message="Gemini API 키 설정이 필요합니다 (.env).",
    )
    window._capabilities_ready(capabilities)
    window._connection_changed(True, "MCP 연결됨")
    path = tmp_path / "video.mp4"
    path.write_bytes(b"placeholder")
    window.open_video(path)
    assert "연결됨" in window.connection_label.text()
    assert window.play_button.isEnabled() and window.stop_button.isEnabled()
    assert not window.analyze_button.isEnabled()
    assert "API 키" in window.analysis_label.text()
    assert "MOCK" not in window.analysis_label.text()
    window._analysis_finished(window.generation)
    assert not window.analyze_button.isEnabled()
    window.start_analysis()
    assert not window._analyzing


def test_scene_controls_are_sent_as_validated_analysis_options(window, monkeypatch):
    window._capabilities_ready(CapabilitiesResponse(
        model_version="gemini-test", provider="gemini", caption_backend="gemini", ready=True,
    ))
    window.video_path = "video.mp4"
    window.scene_detection_toggle.setChecked(True)
    window.max_scene_seconds.setValue(1.5)
    window.max_frames_spin.setValue(321)
    submitted = []
    with monkeypatch.context() as patch:
        patch.setattr(window.worker, "submit", lambda *args: submitted.append(args))
        window.start_analysis()
    command, generation, path, options = submitted[0]
    assert (command, generation, path) == ("analyze", window.generation, "video.mp4")
    assert options.scene_detection
    assert options.segment_ms == options.max_scene_ms == 1500
    assert options.max_frames == 321
    assert "MOCK" not in window.analysis_label.text()
    assert "MOCK" not in window.analyze_button.text()


def test_worker_reports_mcp_connected_even_if_model_not_configured(app):
    worker = NetworkWorker("http://127.0.0.1:1/mcp")
    capabilities = CapabilitiesResponse(
        model_version="gemini-test", provider="gemini", ready=False,
        configuration_message="API key required", caption_backend="gemini",
    )

    class ConfiguredServer:
        async def list_tools(self):
            return ["get_capabilities", "start_analysis", "get_job_status", "get_analysis_result", "cancel_analysis"]

        async def get_capabilities(self):
            return capabilities

    worker.client = ConfiguredServer()
    statuses, received = [], []
    worker.connection_changed.connect(lambda connected, message: statuses.append(connected))
    worker.capabilities_ready.connect(received.append)
    asyncio.run(worker._connect())
    assert statuses == [True]
    assert received == [capabilities]


def test_job_stage_and_real_result_use_actual_backend_labels(window):
    window._capabilities_ready(CapabilitiesResponse(
        model_version="gemini-test", provider="gemini", caption_backend="gemini",
    ))
    window._job_changed(window.generation, {"status": "running", "progress": 60, "stage": "caption"})
    assert "AI 장면 설명" in window.analysis_label.text()
    assert "gemini" in window.analysis_label.text() and "MOCK" not in window.analysis_label.text()
    result = example_result("media-a").model_copy(update={"is_mock": False, "model_version": "gemini-test"})
    window.media_id = result.media_id
    window._result_ready(window.generation, result)
    assert "gemini-test" in window.analysis_label.text() and "MOCK" not in window.analysis_label.text()


def test_unreachable_server_fails_with_bounded_clear_error():
    client = MCPClient("http://127.0.0.1:1/mcp", timeout=0.5)
    started = time.monotonic()
    with pytest.raises(MCPConnectionError):
        asyncio.run(client.get_capabilities())
    assert time.monotonic() - started < 3


def test_same_path_modified_before_analysis_rejected(tmp_path):
    path = tmp_path / "replaced.mp4"
    path.write_bytes(b"original")
    original = identify_media(path)
    path.write_bytes(b"replacement with different size")
    worker = NetworkWorker("http://127.0.0.1:1/mcp")
    errors = []
    worker.operation_error.connect(lambda generation, message: errors.append(message))

    async def run():
        async def snapshot():
            return original
        task = asyncio.create_task(snapshot())
        await worker._analyze(1, str(path), asyncio.Event(), task)

    asyncio.run(run())
    assert errors and "변경" in errors[0]


@pytest.mark.parametrize("error,marks_disconnected", [
    (MCPConnectionError("server stopped"), True),
    (MCPToolError("outside allowed directory"), False),
])
def test_worker_marks_transport_failure_without_mislabeling_tool_error(tmp_path, error, marks_disconnected):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"sample")
    original = identify_media(path)
    worker = NetworkWorker("http://127.0.0.1:1/mcp")
    connection_updates = []
    errors = []
    worker.connection_changed.connect(lambda connected, message: connection_updates.append(connected))
    worker.operation_error.connect(lambda generation, message: errors.append(message))

    class FailingClient:
        async def start_analysis(self, *args, **kwargs):
            raise error

    worker.client = FailingClient()

    async def run():
        async def snapshot():
            return original
        await worker._analyze(1, str(path), asyncio.Event(), asyncio.create_task(snapshot()))

    asyncio.run(run())
    assert bool(connection_updates and connection_updates[-1] is False) == marks_disconnected
    assert errors == [str(error)]


def test_actual_qt_video_play_pause_seek_and_time(window, tmp_path):
    import imageio_ffmpeg

    path = tmp_path / "playback.mp4"
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-f", "lavfi", "-i",
         "color=c=0x26364a:s=320x180:r=20", "-t", "3", "-c:v", "mpeg4", str(path)],
        capture_output=True, check=True, timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    window.open_video(path)
    deadline = time.monotonic() + 8
    while window.media_player.duration() == 0 and time.monotonic() < deadline:
        QTest.qWait(30)
    assert window.media_player.duration() == pytest.approx(3000, abs=100)
    window.toggle_playback()
    deadline = time.monotonic() + 5
    while window.media_player.position() < 150 and time.monotonic() < deadline:
        QTest.qWait(30)
    assert window.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
    assert window.media_player.position() >= 150
    window.toggle_playback()
    assert window.media_player.playbackState() == QMediaPlayer.PlaybackState.PausedState
    window.seek_to(1500)
    QTest.qWait(100)
    assert window.media_player.position() == pytest.approx(1500, abs=100)
    assert "00:00:03" in window.time_label.text()
    window.media_player.stop()
    assert window.media_player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
