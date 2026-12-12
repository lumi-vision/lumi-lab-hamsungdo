"""Phase 6 MCP 통합 테스트: 실제 apps.mcp_server.main 서브프로세스(Streamable HTTP)에서 파이프라인 도구를 호출한다.

탐지기는 실제 경로(검출 전용 Python의 CNN 워커 + vendor 엔진)를 쓰고, VLM만 설정 파일에서 fake로 바꾼다.
CNN 가중치는 무작위 초기화 체크포인트라서 정적 패턴 구간 수는 확인하지 않는다.
"""

import asyncio
import os
import socket
import subprocess
import sys
import time

import pytest
from mcp import Client

from core.explanation.config import DEFAULT_CONFIG_PATH
from core.explanation.contracts import HAZARD_TYPES, PipelineResult
from shared.mcp_client import MCPClient
from shared.config import PROJECT_ROOT

PIPELINE_TOOLS = {
    "start_pipeline_analysis", "get_pipeline_status", "get_pipeline_result", "cancel_pipeline_analysis",
    "get_segment_evidence", "select_keyframes", "measure_pattern", "get_gradcam", "analyze_scene",
    "get_adjacent_scenes", "reinforce_uncertain_segment", "get_pipeline_capabilities",
}


@pytest.fixture(scope="module")
def flash_video(make_video):
    # 흰 화면을 5프레임 중 2프레임씩 반전 → vendor 엔진이 플래시 계열 구간을 만든다.
    return make_video("섬광 MCP.mp4", "color=c=white:s=160x90:r=30:d=2", "negate=enable='lt(mod(n,5),2)'")


@pytest.fixture(scope="module")
def pipeline_server(tmp_path_factory, detector_env, random_checkpoint, flash_video):
    folder = tmp_path_factory.mktemp("pipeline-server")
    config = folder / "pipeline_fake_vlm.yaml"
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    assert "backend: openai" in text
    config.write_text(text.replace("backend: openai", "backend: fake", 1), encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    environment = {
        **os.environ,
        "LUMI_HOST": "127.0.0.1", "LUMI_PORT": str(port),
        "LUMI_MCP_URL": f"http://127.0.0.1:{port}/mcp",
        "LUMI_DATA_DIR": str(folder / "data"),
        "LUMI_ALLOWED_DIRS": str(flash_video.parent),
        "LUMI_PIPELINE_CONFIG": str(config),
        "LUMI_CNN_WEIGHTS": str(random_checkpoint),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LUMI_CAPTION_BACKEND": "mock", "LUMI_MODEL_VERSION": "mock-v1",
        "LUMI_SCENE_DETECTION": "false",
        "LUMI_GEMINI_FREE_PROJECT_CONFIRMED": "false",
        "OPENAI_API_KEY": "", "LUMI_OPENAI_ENV_FILE": "",   # 로컬 .env의 OpenAI 키를 읽지 않는다
    }
    with (folder / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "apps.mcp_server.main"], cwd=PROJECT_ROOT,
            env=environment, stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail((folder / "server.log").read_text(encoding="utf-8"))
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                pytest.fail("MCP HTTP 서버가 30초 안에 시작되지 않았습니다.")
            yield environment["LUMI_MCP_URL"], folder
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


async def call(client, name, arguments):
    response = await client.call_tool(name, arguments)
    assert not response.is_error, response.content
    return response.structured_content


@pytest.mark.integration
@pytest.mark.engine
async def test_pipeline_tools_over_streamable_http(pipeline_server, flash_video):
    url, folder = pipeline_server
    async with Client(url) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert PIPELINE_TOOLS <= set(tools)
        for name in PIPELINE_TOOLS:
            assert tools[name].input_schema["type"] == "object" and tools[name].output_schema["type"] == "object"
        assert {"job_id", "segment_id"} <= set(tools["get_gradcam"].input_schema["properties"])
        assert {"pipeline_job_id", "segment_id"} <= set(tools["ask_hazard_question"].input_schema["properties"])
        capabilities = await call(client, "get_pipeline_capabilities", {})
        # 이 서버는 테스트용 fake 백엔드라 외부로 보내는 것이 없다(openai면 전송 안내 문구가 온다, M7).
        assert capabilities["vlm_backend"] == "fake" and capabilities["privacy_notice"] is None
        assert capabilities["ready"] is True and capabilities["daily_request_limit"] is None

        started = await call(client, "start_pipeline_analysis", {"video_path": str(flash_video), "model_id": "a1-dev"})
        job_id = started["job_id"]
        assert started["status"] == "queued" and started["cached"] is False
        async with asyncio.timeout(600):
            while (status := await call(client, "get_pipeline_status", {"job_id": job_id}))["status"] in {
                    "queued", "running"}:
                await asyncio.sleep(0.2)
        assert status["status"] == "completed", (status, (folder / "server.log").read_text(encoding="utf-8"))

        result = PipelineResult.model_validate(await call(client, "get_pipeline_result", {"job_id": job_id}))
        flashes = [record for record in result.segments if record.segment.source == "vendor"]
        assert flashes, result.segments                               # 실제 vendor 엔진이 섬광 구간을 찾았다
        assert result.media_id == started["media_id"]
        assert len({record.gate.config_hash for record in result.segments}) == 1
        for record in result.segments:
            assert record.subtitle is not None and record.subtitle.scene_line == "[가짜 LLM] 구간 장면 문장"
        exported = await call(client, "get_pipeline_result", {"job_id": job_id, "format": "danger_segments"})
        assert len(exported["danger_segments"]) == len(result.segments)

        segment_id = flashes[0].segment.segment_id
        evidence = await call(client, "get_segment_evidence", {"job_id": job_id, "segment_id": segment_id})
        assert evidence["segment"]["segment_id"] == segment_id and evidence["errors"] == {}
        keyframes = await call(client, "select_keyframes", {"job_id": job_id, "segment_id": segment_id})
        assert keyframes["cached"] is True and keyframes["keyframes_ms"] == flashes[0].evidence.keyframes_ms
        # vendor 구간에는 CNN Grad-CAM이 없다 → 도구 오류로 돌려준다(지어내지 않는다).
        refused = await client.call_tool("get_gradcam", {"job_id": job_id, "segment_id": segment_id})
        assert refused.is_error and "CNN" in str(refused.content)

        # Phase 8: 파이프라인 구간 질의응답과 불확실 구간 보강.
        answer = await call(client, "ask_hazard_question", {"question": "이 구간은 왜 검출됐나요?",
                                                            "pipeline_job_id": job_id, "segment_id": segment_id})
        assert answer["pipeline"]["segment_id"] == segment_id and "규칙 엔진(LUMI)" in answer["text"]
        # M8: 판정한 엔진 이름·버전을 밝힌다(다른 버전 기준으로 설명하지 않는다).
        engine = flashes[0].segment.model
        assert answer["pipeline"]["engine"]["name"] == engine.name and f"{engine.name}@{engine.version}" in answer["text"]
        half = await client.call_tool("ask_hazard_question", {"question": "왜요?", "segment_id": segment_id})
        assert half.is_error and "pipeline_job_id" in str(half.content)
        # M8 (A01): pipeline_job_id만 주면 영상 전체 질문. 집계는 실제 구간 기록 기준이고 안전을 단정하지 않는다.
        whole = await call(client, "ask_hazard_question", {"question": "이 영상 안전해? 위험 구간이 몇 개야?",
                                                           "pipeline_job_id": job_id})
        assert whole["pipeline"]["scope"] == "video" and whole["pipeline"]["segment_count"] == len(result.segments)
        assert f"위험 구간 {len(result.segments)}개" in whole["text"] and "안전이 보장되지는 않" in whole["text"]
        # 파이프라인 구간 질문에 유형 지정을 섞을 수 없다. 유형 설명 질문은 hazard_types로 유형을 넘긴다(웹 M8).
        mixed = await client.call_tool("ask_hazard_question", {"question": "왜요?", "pipeline_job_id": job_id,
                                                               "hazard_types": ["휘도 플래시"]})
        assert mixed.is_error and "함께 고를 수 없습니다" in str(mixed.content)
        typed = await call(client, "ask_hazard_question", {"question": "이 구간 설명해줘", "hazard_types": ["휘도 플래시"]})
        assert typed["topic"] == "휘도 플래시" and typed["sources"] and "pipeline" not in typed
        reinforced = await client.call_tool("reinforce_uncertain_segment", {"job_id": job_id, "segment_id": segment_id})
        if flashes[0].gate.uncertain:
            assert not reinforced.is_error, reinforced.content
            assert reinforced.structured_content["agent"]["budget"] >= 1
            assert reinforced.structured_content["gate"]["reasons"] == flashes[0].gate.reasons
        else:
            assert reinforced.is_error and "불확실" in str(reinforced.content)

        cached = await call(client, "start_pipeline_analysis", {"video_path": str(flash_video), "model_id": "a1-dev"})
        assert cached["job_id"] == job_id and cached["cached"] is True
        # 플레이어 클라이언트가 실제 응답을 건너뛰기 자막 큐로 읽는다.
        skip = await MCPClient(url, timeout=8).get_pipeline_result(job_id)
        assert skip.media_id == result.media_id and len(skip.cues) == len(result.segments)
        outside = await client.call_tool("start_pipeline_analysis", {"video_path": str(PROJECT_ROOT / "README.md")})
        assert outside.is_error


@pytest.mark.integration
@pytest.mark.engine
async def test_detections_input_over_streamable_http(pipeline_server, flash_video):
    """V2.5 M2: 웹 백엔드처럼 detections를 넘기면 그 판정 구간을 쓰고, 같은 입력이면 캐시를 돌려준다."""
    url, folder = pipeline_server
    detections = {
        "engine": {"model_id": "lumi-partial-1-1", "name": "lumi-1.1", "version": "d7b1e87",
                   "hazard_types_supported": list(HAZARD_TYPES)},
        "hazard_types_checked": ["휘도 플래시"],
        "segments": [{"start_ms": 200, "end_ms": 1200, "hazard_type": "휘도 플래시"}],
    }
    async with Client(url) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert "detections" in tools["start_pipeline_analysis"].input_schema["properties"]
        arguments = {"video_path": str(flash_video), "detections": detections}
        started = await call(client, "start_pipeline_analysis", arguments)
        async with asyncio.timeout(600):
            while (status := await call(client, "get_pipeline_status", {"job_id": started["job_id"]}))["status"] in {
                    "queued", "running"}:
                await asyncio.sleep(0.2)
        assert status["status"] == "completed", (status, (folder / "server.log").read_text(encoding="utf-8"))
        result = PipelineResult.model_validate(await call(client, "get_pipeline_result", {"job_id": started["job_id"]}))
        assert [(r.segment.model.name, r.segment.start_ms, r.segment.end_ms, r.segment.hazard_type)
                for r in result.segments] == [("lumi-1.1", 200, 1200, "휘도 플래시")]
        again = await call(client, "start_pipeline_analysis", arguments)
        assert again["job_id"] == started["job_id"] and again["cached"] is True
        plain = await call(client, "start_pipeline_analysis", {"video_path": str(flash_video), "model_id": "a1-dev"})
        assert plain["job_id"] != started["job_id"]                   # 내장 엔진 결과와 섞이지 않는다
        experimental = {**detections, "engine": {**detections["engine"], "model_id": "lumi-spectral-roi-1-2"}}
        refused = await client.call_tool("start_pipeline_analysis",
                                         {"video_path": str(flash_video), "detections": experimental})
        assert refused.is_error
