"""Check the actual MCP handshake, required tools and capabilities over HTTP."""

import asyncio
import json

from player.mcp_client import MCPClient
from shared.config import Settings


async def check() -> dict:
    settings = Settings.from_env()
    client = MCPClient(settings.server_url)
    names = await client.list_tools()
    expected = {
        "get_capabilities", "start_analysis", "get_job_status",
        "get_analysis_result", "cancel_analysis",
    }
    if not expected.issubset(names):
        raise RuntimeError(f"Missing MCP tools: {sorted(expected - set(names))}")
    capabilities = await client.get_capabilities()
    if "scene_caption" not in capabilities.features:
        raise RuntimeError("Server does not support scene_caption")
    return {
        "connected": True, "url": settings.server_url,
        "tools": names, "capabilities": capabilities.model_dump(),
    }


def main() -> int:
    try:
        print(json.dumps(asyncio.run(check()), ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"MCP connection failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
