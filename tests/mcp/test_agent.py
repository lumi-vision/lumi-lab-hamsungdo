"""Agent integration with real preprocessing and a clearly synthetic API response."""
import asyncio
import json

import httpx2
import pytest

from apps.mcp_server.agent import UnconfiguredProvider
from apps.mcp_server.features.vlm import GeminiCaptionProvider
from apps.mcp_server.jobs import JobManager
from apps.mcp_server.main import create_server
from shared.media import _run, resolve_ffmpeg
from shared.config import Settings
from shared.schemas import AnalysisOptions, CaptionSegment


async def finished(manager, job_id):
    async with asyncio.timeout(20):
        while True:
            status = await manager.status(job_id)
            if status.status in {"completed", "failed", "cancelled"}:
                return status
            await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_agent_real_frames_gemini_transport_timeline_and_cache(tmp_path):
    video = tmp_path / "agent.mp4"
    code, _, error = await _run([
        resolve_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "lavfi", "-i", "color=c=red:s=160x90:r=25:d=1",
        "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=25:d=1",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
        "-c:v", "mpeg4", str(video),
    ])
    assert code == 0, error
    calls = []

    def synthetic_api(request):
        body = json.loads(request.content)
        calls.append(body)
        parts = body["contents"][0]["parts"]
        assert "agent.mp4" not in request.content.decode()
        assert all(parts[i]["inlineData"]["data"] for i in range(1, len(parts), 2))
        ids = [int(parts[i]["text"].split(":")[1]) for i in range(0, len(parts), 2)]
        payload = {"captions": [{"scene_index": i, "text": f"명시적 테스트 API 응답 {i}"} for i in ids]}
        return httpx2.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {
            "parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}}]})

    provider = GeminiCaptionProvider("test-model", "test-key", transport=httpx2.MockTransport(synthetic_api))
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,),
                        caption_backend="gemini", model_version="", scene_detection=True)
    manager = JobManager(settings, provider)
    try:
        options = AnalysisOptions(scene_detection=True, max_scene_ms=3000)
        queued = await manager.start(str(video), options=options)
        state = await finished(manager, queued.job_id)
        assert state.status == "completed", state.error_message
        result = await manager.result(queued.job_id)
        assert len(result.scenes) == len(result.results) == len(result.frames) == 2
        assert result.scenes[0].end_ms == pytest.approx(1000, abs=50)
        assert not result.is_mock
        assert [step.stage for step in result.agent_trace] == [
            "probe", "scene_detection", "frame_extraction", "caption_generation", "validation",
        ]
        assert result.agent_trace[3].tool == "gemini::describe_frames"
        assert state.stage == "validation"
        assert (await manager.start(str(video), options=options)).cached
        assert len(calls) == 1
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_missing_gemini_key_is_reported_without_mock_fallback(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,),
                        caption_backend="gemini", model_version="", gemini_api_key="")
    manager = JobManager(settings)
    try:
        assert isinstance(manager.provider, UnconfiguredProvider)
        assert manager.provider.ready is False
        with pytest.raises(ValueError, match="GEMINI_API_KEY"):
            await manager.start(str(tmp_path / "video.mp4"))
        assert not manager._tasks
    finally:
        await manager.close()
    server = create_server(settings)
    capabilities = (await server.call_tool("get_capabilities", {})).structured_content
    assert capabilities["provider"] == "gemini" and capabilities["ready"] is False
    tools = (await server.call_tool("list_agent_tools", {})).structured_content
    assert tools["planning"] == "configured-route" and tools["external_tools"] == []
    assert tools["plan"][3]["tool"] == "gemini::describe_frames"


@pytest.mark.asyncio
async def test_agent_rejects_provider_rewriting_local_scene_times(tmp_path):
    video = tmp_path / "small.mp4"
    code, _, error = await _run([
        resolve_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "lavfi", "-i", "color=c=black:s=160x90:r=25:d=1", "-c:v", "mpeg4", str(video),
    ])
    assert code == 0, error

    class InvalidProvider:
        provider_name = "custom"
        model_version = "invalid-test"

        async def generate(self, metadata, frames, options):
            return [CaptionSegment(start_ms=100, end_ms=999, text="잘못된 타임스탬프")]

    settings = Settings(data_dir=tmp_path / "data", allowed_dirs=(tmp_path,), model_version="")
    manager = JobManager(settings, InvalidProvider())
    try:
        job = await manager.start(str(video), options=AnalysisOptions(scene_detection=True))
        state = await finished(manager, job.job_id)
        assert state.status == "failed" and "시간축" in state.error_message
        assert not list((settings.data_dir / "results").glob("*.json"))
    finally:
        await manager.close()
