"""Exercise the real SDK over a TCP Streamable HTTP server subprocess."""
import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from mcp import Client

from player.mcp_client import MCPClient, MCPConnectionError
from server.media import _run, resolve_ffmpeg
from server.public import NOTICE, PUBLIC_TOOLS
from shared.config import PROJECT_ROOT
from shared.schemas import AnalysisOptions, AnalysisResult


@pytest.fixture(scope="module")
def http_server(tmp_path_factory):
    folder = tmp_path_factory.mktemp("http-server")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    environment = {
        **os.environ,
        "LUMI_HOST": "127.0.0.1", "LUMI_PORT": str(port),
        "LUMI_MCP_URL": f"http://127.0.0.1:{port}/mcp",
        "LUMI_DATA_DIR": str(folder / "data"),
        "LUMI_ALLOWED_DIRS": str(folder),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LUMI_CAPTION_BACKEND": "mock", "LUMI_MODEL_VERSION": "mock-v1",
        "LUMI_SCENE_DETECTION": "false",
        "LUMI_GEMINI_FREE_PROJECT_CONFIRMED": "false",
        # 서버가 로컬 .env의 OpenAI 키를 읽지 않게 빈 값으로 둔다(load_dotenv는 이미 있는 값을 덮지 않는다).
        "OPENAI_API_KEY": "", "LUMI_OPENAI_ENV_FILE": "",
    }
    with (folder / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "server.main"], cwd=PROJECT_ROOT,
            env=environment, stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail((folder / "server.log").read_text(encoding="utf-8"))
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                pytest.fail("MCP HTTP server did not start in 20 seconds")
            yield environment["LUMI_MCP_URL"], folder
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


async def make_video(path: Path, duration: int = 2):
    code, _, stderr = await _run([
        resolve_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25",
        "-t", str(duration), "-c:v", "mpeg4", str(path),
    ])
    assert code == 0, stderr


async def wait_completed(client, job_id):
    observed = []
    async with asyncio.timeout(20):
        while True:
            status = await client.get_job_status(job_id)
            observed.append(status.status)
            if status.status in {"completed", "failed", "cancelled"}:
                assert status.status == "completed", status.error_message
                return observed
            await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_real_streamable_http_tools_schemas_result_cache_and_cancel(http_server):
    url, folder = http_server
    video = folder / "HTTP 영상.mp4"
    await make_video(video, duration=4)
    client = MCPClient(url, timeout=8)
    assert set(await client.list_tools()) == {
        "get_capabilities", "start_analysis", "get_job_status", "get_analysis_result", "cancel_analysis", "list_agent_tools",
        "get_hazard_subtitle_capabilities", "start_hazard_subtitle_analysis",
        "get_hazard_subtitle_status", "get_hazard_subtitle_result", "cancel_hazard_subtitle_analysis",
        "get_hazard_type_explanations",
        "generate_hazard_type_explanations", "get_hazard_rag_trace", "ask_hazard_question",
        # 게이트형 파이프라인 (기존 15개는 그대로 유지)
        "get_pipeline_capabilities",   # M7: 백엔드·모델, 외부 전송 안내, 일일 한도
        "start_pipeline_analysis", "get_pipeline_status", "get_pipeline_result", "cancel_pipeline_analysis",
        "get_segment_evidence", "select_keyframes", "measure_pattern", "get_gradcam", "analyze_scene",
        "get_adjacent_scenes", "reinforce_uncertain_segment",
        # 명세 12 P3: 루미 검출(lumi_engine)
        "list_models", "start_detection", "get_detection_status", "get_detection_result",
        # 명세 13 K-6: 지식그래프 고정 질의
        "kg_trace", "kg_compare_versions", "kg_get_sources",
    }
    answer = await client.ask_hazard_question({"question": "적색 플래시는 뭔가요?"})
    assert answer["topic"] == "적색 플래시" and answer["sources"]
    assert (await client.get_capabilities()).features == ["scene_caption"]
    # Inspect the actual generated MCP schemas, not a parallel REST API.
    async with Client(url) as official_client:
        tools = await official_client.list_tools()
        for tool in tools.tools:
            assert tool.input_schema["type"] == "object"
            assert tool.output_schema["type"] == "object"
        question_tool = next(tool for tool in tools.tools if tool.name == "ask_hazard_question")
        assert {"question", "job_id", "event_id", "event_ids"} <= set(question_tool.input_schema["properties"])
    # 명세 12 P4 (T01x): 같은 프로세스의 /mcp/public은 공개 Tool만 있고, /mcp가 그 경로를 가로채지 않는다.
    async with Client(url + "/public") as public_client:
        public_tools = {tool.name for tool in (await public_client.list_tools()).tools}
        assert public_tools == set(PUBLIC_TOOLS)
        refused = await public_client.call_tool("reinforce_uncertain_segment", {"job_id": "0" * 64, "segment_id": "x"})
        assert refused.is_error
        outside = await public_client.call_tool("start_detection", {"video_path": str(PROJECT_ROOT / "README.md")})
        assert outside.is_error and "허용 폴더" in str(outside.content)                  # T02x
        answer = await public_client.call_tool("ask_hazard_question", {"question": "적색 플래시는 뭔가요?"})
        assert answer.structured_content["notice"] == NOTICE
    started = await client.start_analysis(str(video), options=AnalysisOptions(segment_ms=500, max_frames=2))
    assert started.job_id and started.media_id and started.status == "queued"
    await wait_completed(client, started.job_id)
    result = await client.get_analysis_result(started.job_id)
    assert AnalysisResult.model_validate_json(result.model_dump_json()) == result
    assert result.media_id == started.media_id and result.is_mock
    assert result.metadata.duration_ms == pytest.approx(4000, abs=100)
    assert len(result.frames) == 2 and all(Path(f.path).is_file() for f in result.frames)
    assert all("MOCK" in caption.text for caption in result.results)
    cached = await client.start_analysis(str(video), options=AnalysisOptions(segment_ms=500, max_frames=2))
    assert cached.cached and cached.job_id == started.job_id
    different = await client.start_analysis(str(video), options=AnalysisOptions(segment_ms=501, max_frames=8))
    assert different.job_id != started.job_id
    cancelled = await client.cancel_analysis(different.job_id)
    assert cancelled.cancelled and cancelled.status == "cancelled"
    assert (await client.get_job_status(different.job_id)).status == "cancelled"
    with pytest.raises(MCPConnectionError, match="outside"):
        await client.start_analysis(str(PROJECT_ROOT / "requirements.txt"))
    with pytest.raises(MCPConnectionError, match="Unsupported feature"):
        await client.start_analysis(str(video), feature="pse_risk")
    with pytest.raises(MCPConnectionError, match="Unknown"):
        await client.get_job_status("missing-job")


def test_try_public_mcp_script_walks_the_public_tools(http_server):
    """scripts/try_public_mcp.py(사용자 확인용)가 실제 공개 엔드포인트에서 끝까지 돈다(영상·OpenAI 없이)."""
    url = http_server[0] + "/public"
    done = subprocess.run([sys.executable, "-X", "utf8", str(PROJECT_ROOT / "scripts" / "try_public_mcp.py"), "--url", url],
                          cwd=PROJECT_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert f"공개 Tool {len(PUBLIC_TOOLS)}개" in done.stdout and "risk_reasons" in done.stdout
    assert "거부·오류" in done.stdout                                      # 내부 Tool(reinforce) 호출 거부


@pytest.mark.asyncio
async def test_connection_failure_is_bounded_and_typed():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    client = MCPClient(f"http://127.0.0.1:{port}/mcp", timeout=1)
    async with asyncio.timeout(3):
        with pytest.raises(MCPConnectionError):
            await client.get_capabilities()


@pytest.mark.asyncio
async def test_local_hazard_tools_over_http_without_inference(http_server):
    url, folder = http_server
    video = folder / "hazard-no-inference.mp4"
    await make_video(video, duration=2)
    client = MCPClient(url, timeout=8)
    capabilities = await client.get_hazard_subtitle_capabilities()
    assert capabilities["uploads_required"] is False
    assert capabilities["model"] == "gemini-3.5-flash-lite"
    start = await client.start_hazard_subtitle_analysis(str(video), [])
    async with asyncio.timeout(15):
        while True:
            status = await client.get_hazard_subtitle_status(start.job_id)
            if status.status in {"completed", "failed", "cancelled"}:
                assert status.status == "completed", status.error_message
                break
            await asyncio.sleep(0.05)
    result = await client.get_hazard_subtitle_result(start.job_id)
    assert result.feature == "hazard_subtitles" and result.media_id == start.media_id
    assert result.results == [] and not result.is_mock
    assert result.metadata.duration_ms == pytest.approx(2000, abs=100)
    answer = await client.ask_hazard_question({"question": "이 영상 전체에서 검출된 유형은?",
                                              "job_id": start.job_id, "event_ids": []})
    assert answer["mode"] == "retrieved" and "저장된 검출 구간이 없어요" in answer["text"]
    with pytest.raises(MCPConnectionError):
        await client.start_hazard_subtitle_analysis(str(PROJECT_ROOT / "requirements.txt"), [])


@pytest.mark.asyncio
async def test_type_meanings_are_available_without_generation_over_mcp(http_server):
    url, _ = http_server
    async with Client(url) as official:
        response = await official.call_tool("get_hazard_type_explanations", {
            "risk_types": ["적색 플래시", "교집합", "알 수 없는 유형", "동적 공간 패턴"],
        })
        assert not response.is_error
        data = response.structured_content
        assert data["scope"] == "type_meaning"
        assert data["knowledge_version"] == "lumi-hazard-types-v2"
        red, intersection, unknown, dynamic = data["explanations"]
        assert dynamic["found"] and dynamic["type_id"] == "hazard:dynamic_spatial_pattern"
        assert red["found"] and red["sources"] and "적색" in red["description"]
        assert "휘도 플래시" in intersection["description"]
        assert unknown["found"] is False and unknown["description"] == "등록된 설명이 없습니다."


def test_desktop_full_workflow_over_http(http_server):
    """Real Qt decoder + button interaction + real HTTP analysis, together."""
    from PySide6.QtCore import Qt
    from PySide6.QtMultimedia import QMediaPlayer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from player.ui import PlayerWindow
    from shared.config import Settings

    url, folder = http_server
    video = folder / "workflow.mp4"
    asyncio.run(make_video(video, duration=12))
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    window = PlayerWindow(Settings(server_url=url))

    def wait_until(predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            # Native Windows QTest.qWait can retain the Python GIL while the
            # platform event dispatcher is busy. Yield explicitly so the MCP
            # worker thread can run, just as QApplication.exec does in the app.
            application.processEvents()
            time.sleep(0.01)
        assert predicate(), window.analysis_label.text()

    try:
        window.show()
        window.open_video(video)
        wait_until(lambda: window.media_player.duration() > 0 and window.media_id is not None)
        wait_until(lambda: "연결됨" in window.connection_label.text())
        QTest.mouseClick(window.play_button, Qt.MouseButton.LeftButton)
        wait_until(lambda: window.media_player.position() >= 150)
        assert window.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        wait_until(lambda: window.video_widget.videoSink().videoFrame().isValid())
        QTest.mouseClick(window.play_button, Qt.MouseButton.LeftButton)
        assert window.media_player.playbackState() == QMediaPlayer.PlaybackState.PausedState
        QTest.mouseClick(window.analyze_button, Qt.MouseButton.LeftButton)
        wait_until(lambda: window.timeline.media_id is not None, seconds=25)
        assert window.progress_bar.value() == 100
        assert window.caption_list.count() == 4
        window.seek_to(6500)
        wait_until(lambda: "구간 3" in window.caption_label.text())
        window.caption_toggle.setChecked(False)
        assert window.caption_label.text() == ""
        window.caption_toggle.setChecked(True)
        assert "구간 3" in window.caption_label.text()
        window.volume_slider.setValue(35)
        assert window.audio_output.volume() == pytest.approx(0.35)
        screenshot = Path(os.getenv("LUMI_TEST_SCREENSHOT", str(folder / "player.png")))
        assert window.grab().save(str(screenshot))
        window.seek_to(1000)
        wait_until(lambda: "구간 1" in window.caption_label.text())
        QTest.mouseClick(window.stop_button, Qt.MouseButton.LeftButton)
        assert window.media_player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
    finally:
        window.close()
        wait_until(lambda: not window.worker.isRunning(), seconds=6)
        application.processEvents()
