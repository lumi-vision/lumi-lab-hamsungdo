"""외부 AI처럼 공개 MCP(/mcp/public)에 붙어 공개 Tool을 차례로 불러 보는 확인 스크립트(명세 12 P4·P5, 13 K-6).

LUMI 서버(python -m server.main)가 켜져 있어야 한다. 서버를 띄우거나 설정을 바꾸지 않는다.

    python scripts/try_public_mcp.py                       # Tool 목록, 모델, 지식그래프, 내부 Tool 거부 확인
    python scripts/try_public_mcp.py --video "<허용 폴더 안 영상>"   # + 루미 검출(start_detection → 결과)
    python scripts/try_public_mcp.py --video "<영상>" --pipeline     # + 설명 파이프라인(장면 설명에 OpenAI를 쓸 수 있음)
    python scripts/try_public_mcp.py --ask                  # + 유형 질문(답변 생성에 OpenAI를 쓸 수 있음)

--pipeline·--ask는 서버 설정에 따라 OpenAI를 부르고 일일 한도(LUMI_HAZARD_CHAT_DAILY_REQUESTS)를 쓴다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from mcp import Client

DEFAULT_URL = "http://127.0.0.1:8000/mcp/public"


def show(title: str, value, limit: int) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2)
    if len(text) > limit:
        text = text[:limit] + f"\n… ({len(text) - limit}자 생략, --limit로 늘릴 수 있음)"
    fields = f"필드: {', '.join(value)}\n" if isinstance(value, dict) else ""
    print(f"\n▶ {title}\n{fields}{text}")


async def call(client: Client, name: str, arguments: dict, limit: int):
    result = await client.call_tool(name, arguments)
    if result.is_error:
        message = " ".join(getattr(item, "text", "") for item in result.content)
        print(f"\n▶ {name}({json.dumps(arguments, ensure_ascii=False)})\n거부·오류: {message}")
        return None
    show(f"{name}({json.dumps(arguments, ensure_ascii=False)})", result.structured_content, limit)
    return result.structured_content


async def wait(client: Client, status_tool: str, job_id: str, timeout: float) -> dict:
    async with asyncio.timeout(timeout):
        while True:
            status = (await client.call_tool(status_tool, {"job_id": job_id})).structured_content
            print(f"  {status['status']} · {status.get('stage')} · {status.get('progress')}%")
            if status["status"] not in ("queued", "running"):
                return status
            await asyncio.sleep(2)


async def main(args) -> None:
    async with Client(args.url) as client:
        names = sorted(tool.name for tool in (await client.list_tools()).tools)
        print(f"공개 Tool {len(names)}개: {', '.join(names)}")
        await call(client, "list_models", {}, args.limit)
        await call(client, "kg_trace", {"hazard_type": "정적 공간 패턴", "engine": args.engine}, args.limit)
        await call(client, "kg_compare_versions", {"hazard_type": "정적 공간 패턴", "a": "lumi-1.0", "b": "lumi-1.1"},
                   args.limit)
        await call(client, "kg_get_sources", {"item_id": "W79-7"}, args.limit)
        # 공개 엔드포인트에 없는 내부 Tool은 거부된다(T01x).
        await call(client, "reinforce_uncertain_segment", {"job_id": "0" * 64, "segment_id": "x"}, args.limit)
        if args.ask:
            await call(client, "ask_hazard_question", {"question": "정적 공간 패턴은 왜 위험해?"}, args.limit)
        if not args.video:
            return
        started = await call(client, "start_detection", {"video_path": args.video, "model_id": args.model},
                             args.limit)
        if started:
            await wait(client, "get_detection_status", started["job_id"], args.timeout)
            await call(client, "get_detection_result", {"job_id": started["job_id"]}, args.limit)
        if args.pipeline:
            started = await call(client, "start_pipeline_analysis", {"video_path": args.video, "model_id": args.model},
                                 args.limit)
            if started:
                await wait(client, "get_pipeline_status", started["job_id"], args.timeout)
                await call(client, "get_pipeline_result", {"job_id": started["job_id"], "format": "danger_segments"},
                           args.limit)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="공개 MCP(/mcp/public) 확인")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--video", help="서버의 허용 폴더(LUMI_ALLOWED_DIRS) 안 영상 경로")
    parser.add_argument("--model", default="lumi-partial-1-1", help="list_models의 model_id")
    parser.add_argument("--engine", default="lumi-1.1", help="kg_trace 엔진 버전 이름")
    parser.add_argument("--pipeline", action="store_true", help="설명 파이프라인도 실행(OpenAI를 쓸 수 있음)")
    parser.add_argument("--ask", action="store_true", help="유형 질문도 해 보기(OpenAI를 쓸 수 있음)")
    parser.add_argument("--timeout", type=float, default=1800, help="작업 하나를 기다리는 최대 초")
    parser.add_argument("--limit", type=int, default=1500, help="Tool 결과를 출력할 최대 글자 수")
    asyncio.run(main(parser.parse_args()))
