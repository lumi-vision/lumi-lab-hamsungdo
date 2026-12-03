"""Run with ``python -m server.main`` (Streamable HTTP only)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from shared.config import Settings
from shared.schemas import (
    AnalysisOptions, AnalysisResult, AgentToolsResponse, CancelAnalysisResponse, CapabilitiesResponse,
    JobStatusResponse, StartAnalysisResponse,
)
from server.jobs import JobManager
from server.hazard_subtitles.contracts import Hazard
from server.hazard_subtitles.service import LocalSubtitleService
from server.hazard_subtitles.knowledge import explain_types
from server.hazard_subtitles.chat import answer_question


def create_server(settings: Settings | None = None) -> MCPServer:
    settings = settings or Settings.from_env()
    manager = JobManager(settings)
    hazard_subtitles = LocalSubtitleService(settings)

    @asynccontextmanager
    async def lifespan(server: MCPServer) -> AsyncIterator[dict]:
        try:
            yield {"jobs": manager}
        finally:
            await hazard_subtitles.close()
            await manager.close()

    mcp = MCPServer("LUMI Local Media Analysis", lifespan=lifespan)

    @mcp.tool()
    async def get_capabilities() -> CapabilitiesResponse:
        """Return only the analysis features implemented by this server."""
        return CapabilitiesResponse(
            model_version=manager.provider.model_version,
            provider=getattr(manager.provider, "provider_name", "custom"),
            ready=getattr(manager.provider, "ready", True),
            configuration_message=getattr(manager.provider, "configuration_message", None),
            caption_backend=settings.caption_backend,
        )

    @mcp.tool()
    async def list_agent_tools() -> AgentToolsResponse:
        """Discover namespaced orchestration tools; unconfigured tools are never executed."""
        return AgentToolsResponse(
            agent="lumi-scene-caption-v2", planning="configured-route",
            plan=manager.agent.plan(),
            local_tools=["local::probe_video", "local::detect_scenes",
                         "local::extract_scene_frames", "local::validate_captions"],
            external_tools=await manager.registry.discover(),
        )

    @mcp.tool()
    async def start_analysis(video_path: str, feature: str = "scene_caption",
                             options: AnalysisOptions | None = None) -> StartAnalysisResponse:
        """Queue local video analysis and return immediately; all times use milliseconds."""
        try:
            return await manager.start(video_path, feature, options)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def get_job_status(job_id: str) -> JobStatusResponse:
        """Read a queued/running/completed/failed/cancelled job; progress is 0..100."""
        try:
            return await manager.status(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def get_analysis_result(job_id: str) -> AnalysisResult:
        """Read a completed caption timeline, metadata and extracted frame references."""
        try:
            return await manager.result(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def cancel_analysis(job_id: str) -> CancelAnalysisResponse:
        """Cancel a pending analysis and stop active FFmpeg work."""
        try:
            return await manager.cancel(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def get_hazard_subtitle_capabilities() -> dict[str, Any]:
        """위험 자막 모델 준비 상태와 로컬 영상 접근·일일 요청 한도를 조회합니다."""
        return hazard_subtitles.capabilities()

    @mcp.tool()
    async def get_hazard_type_explanations(risk_types: list[str] | None = None) -> dict[str, Any]:
        """JSON 지식그래프에서 위험 유형의 일반 설명과 출처를 조회합니다. 개별 구간 판정 이유는 제공하지 않습니다."""
        try:
            return explain_types(risk_types)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def generate_hazard_type_explanations(risk_types: list[str], retry_failed: bool = False) -> dict[str, Any]:
        """검색된 JSON 정의·출처를 Gemini에 전달해 유형 설명을 생성합니다. 최초 생성에는 API 요청이 발생하고 이후 캐시를 사용합니다."""
        try:
            return await hazard_subtitles.generate_type_explanations(risk_types, retry_failed)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def ask_hazard_question(question: str, job_id: str | None = None, event_id: str | None = None,
                                  previous_topic: str | None = None,
                                  event_ids: list[str] | None = None) -> dict[str, Any]:
        """위험 유형 또는 선택한 검출 구간에 대해 기록과 문헌을 조회해 답합니다."""
        try:
            return await answer_question(hazard_subtitles, question, job_id, event_id, previous_topic, event_ids)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def get_hazard_rag_trace(trace_id: str) -> dict[str, Any]:
        """RAG에서 실제 검색한 자료·모델 입력·검증된 생성 결과를 기록 ID로 확인합니다."""
        try:
            return hazard_subtitles.rag_trace(trace_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def start_hazard_subtitle_analysis(video_path: str, hazards: list[Hazard] | None = None, retry_failed: bool = False) -> dict[str, Any]:
        """로컬 루미를 실행해 위험을 검출하고 이미지 설명 및 3초 전 경고 자막을 생성합니다."""
        try:
            return await hazard_subtitles.start(video_path, hazards, retry_failed)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def get_hazard_subtitle_status(job_id: str) -> dict[str, Any]:
        """로컬 위험 자막 작업의 진행 상태와 오류를 조회합니다."""
        try:
            return hazard_subtitles.status(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def get_hazard_subtitle_result(job_id: str, format: str = "json") -> dict[str, Any]:
        """위험 정보·장면 설명·경고 자막을 JSON 또는 SRT 형식으로 반환합니다."""
        try:
            return hazard_subtitles.result(job_id, format)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    async def cancel_hazard_subtitle_analysis(job_id: str) -> dict[str, Any]:
        """대기 중 또는 실행 중인 위험 자막 분석을 취소합니다."""
        try:
            return await hazard_subtitles.cancel(job_id)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    return mcp


def main() -> None:
    settings = Settings.from_env()
    if settings.host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("LUMI MVP only supports a loopback MCP server host.")
    from server.startup import already_running

    try:
        if asyncio.run(already_running(settings)):
            print(f"LUMI 서버가 이미 실행 중입니다 ({settings.host}:{settings.port}). 플레이어를 사용하세요.")
            return
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    # Only the process that starts the server may recover interrupted job stores.
    server = create_server(settings)
    server.run(transport="streamable-http", host=settings.host, port=settings.port,
               streamable_http_path="/mcp", json_response=True)


if __name__ == "__main__":
    main()
