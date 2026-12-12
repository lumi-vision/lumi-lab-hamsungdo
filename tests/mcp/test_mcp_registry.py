import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.mcp_server.mcp_registry import ExternalToolRegistry, MCPRegistryError, MCPSceneCaptionProvider
from shared.config import PROJECT_ROOT
from shared.schemas import AnalysisOptions, FrameSample, MediaMetadata


def config_file(tmp_path, servers):
    path = tmp_path / "servers.json"
    path.write_text(json.dumps({"servers": servers}), encoding="utf-8")
    return path


def server_config(name, **extra):
    return {"name": name, "url": "http://127.0.0.1:8100/mcp", "allowed_tools": ["echo"], **extra}


def tool(name="echo"):
    return SimpleNamespace(name=name, description="remote tool", input_schema={
        "type": "object", "properties": {"message": {"type": "string"}},
        "required": ["message"], "additionalProperties": False,
    }, output_schema={"type": "object", "required": ["echo"]})


class FakeClient:
    calls = None

    async def list_tools(self):
        return SimpleNamespace(tools=[tool(), tool("unapproved")])

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(is_error=False, structured_content={"echo": arguments["message"]}, content=[])


@pytest.mark.asyncio
async def test_namespaces_allowlist_and_schemas(tmp_path):
    calls = []

    @asynccontextmanager
    async def factory(server):
        client = FakeClient()
        client.calls = calls
        yield client

    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("alpha"), server_config("beta")]),
                                    client_factory=factory)
    entries = await registry.discover()
    assert {entry["name"] for entry in entries} == {"alpha::echo", "beta::echo"}
    assert await registry.call("alpha", "echo", {"message": "hello"}) == {"echo": "hello"}
    with pytest.raises(MCPRegistryError, match="not allowed"):
        await registry.call("alpha", "unapproved", {})
    with pytest.raises(MCPRegistryError, match="schema"):
        await registry.call("beta", "echo", {"message": 23})
    assert calls == [("echo", {"message": "hello"})]


@pytest.mark.asyncio
async def test_discovery_failure_isolated_and_secrets_not_echoed(tmp_path):
    @asynccontextmanager
    async def factory(server):
        if server.name == "bad":
            raise OSError("secret-token-123")
        yield FakeClient()

    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("bad"), server_config("good")]),
                                    client_factory=factory)
    entries = await registry.discover()
    assert {entry["status"] for entry in entries} == {"available", "error"}
    assert "secret-token-123" not in json.dumps(entries)
    assert "good::echo" in {entry["name"] for entry in entries}


@pytest.mark.asyncio
async def test_timeout_and_cancellation_are_bounded(tmp_path):
    @asynccontextmanager
    async def factory(server):
        await asyncio.sleep(60)
        yield FakeClient()

    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("slow", timeout_seconds=0.05)]),
                                    client_factory=factory)
    entries = await asyncio.wait_for(registry.discover(), 0.5)
    assert entries[0]["status"] == "error"
    task = asyncio.create_task(registry.discover())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_config_rejects_unscoped_or_ambiguous_servers(tmp_path):
    for servers in [
        [server_config("same"), server_config("same")],
        [server_config("stdio", url="stdio://command")],
        [server_config("credentials", url="https://user:password@example.com/mcp")],
        [server_config("empty", allowed_tools=[])],
        [server_config("plaintext", url="http://example.com/mcp")],
    ]:
        with pytest.raises(MCPRegistryError):
            ExternalToolRegistry(config_file(tmp_path, servers))


@pytest.mark.parametrize("url", ["http://localhost:8100/mcp", "http://127.0.0.1:8100/mcp",
                                 "http://[::1]:8100/mcp", "https://example.com/mcp"])
def test_transport_accepts_loopback_http_and_remote_https(tmp_path, url):
    assert ExternalToolRegistry(config_file(tmp_path, [server_config("safe", url=url)])).config.servers[0].url == url


def test_credentials_values_do_not_enter_fingerprint(tmp_path, monkeypatch):
    path = config_file(tmp_path, [server_config("auth", bearer_token_env="MY_TEST_TOKEN")])
    monkeypatch.setenv("MY_TEST_TOKEN", "first-secret")
    one = ExternalToolRegistry(path)
    monkeypatch.setenv("MY_TEST_TOKEN", "second-secret")
    assert ExternalToolRegistry(path).fingerprint == one.fingerprint
    assert "first-secret" not in one.config.model_dump_json()


@pytest.mark.asyncio
async def test_external_schema_refs_are_not_resolved(tmp_path):
    class UnsafeClient(FakeClient):
        async def list_tools(self):
            unsafe = tool()
            unsafe.input_schema = {"$ref": "https://example.com/schema"}
            return SimpleNamespace(tools=[unsafe])

    @asynccontextmanager
    async def factory(server):
        yield UnsafeClient()

    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("unsafe")]), client_factory=factory)
    assert (await registry.discover())[0]["status"] == "error"
    with pytest.raises(MCPRegistryError, match="unavailable"):
        await registry.call("unsafe", "echo", {})


@pytest.mark.asyncio
async def test_discovery_follows_bounded_tool_pages(tmp_path):
    class PagedClient(FakeClient):
        async def list_tools(self, cursor=None):
            if cursor is None:
                return SimpleNamespace(tools=[tool("other")], next_cursor="page-two")
            assert cursor == "page-two"
            return SimpleNamespace(tools=[tool()], next_cursor=None)

    @asynccontextmanager
    async def factory(server):
        yield PagedClient()

    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("paged")]), client_factory=factory)
    entries = await registry.discover()
    assert len(entries) == 1 and entries[0]["name"] == "paged::echo"


def scene_frame(tmp_path):
    path = tmp_path / "scene.jpg"
    path.write_bytes(b"\xff\xd8\xfffake-jpeg-data")
    return FrameSample(timestamp_ms=500, path=str(path), scene_start_ms=0, scene_end_ms=1000)


def test_prepare_bounds_actual_read_even_if_size_metadata_is_small(tmp_path, monkeypatch):
    frame = scene_frame(tmp_path)
    Path(frame.path).write_bytes(b"\xff\xd8\xff" + b"x" * 2_000_000)
    # Any pre-read stat would incorrectly claim this oversized file is small.
    original_stat = Path.stat

    def stale_stat(path, *args, **kwargs):
        if path == Path(frame.path):
            return SimpleNamespace(st_size=1)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stale_stat)
    with pytest.raises(MCPRegistryError, match="exceeds 2 MB"):
        MCPSceneCaptionProvider._prepare(MediaMetadata(duration_ms=1000, width=16, height=16, fps=1), [frame])


@pytest.mark.asyncio
@pytest.mark.parametrize("captions", [[], [{"scene_index": 9, "text": "bad"}],
                                     [{"scene_index": 0, "text": " "}],
                                     [{"scene_index": True, "text": "bad"}]])
async def test_caption_adapter_rejects_bad_remote_results(tmp_path, captions):
    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("vision", allowed_tools=["describe_frames"])]))

    async def call(*args):
        return {"captions": captions}

    registry.call = call
    provider = MCPSceneCaptionProvider(registry, "vision", "describe_frames", "vlm-v1")
    with pytest.raises(MCPRegistryError, match="caption|scene IDs"):
        await provider.generate(MediaMetadata(duration_ms=1000, width=16, height=16, fps=1),
                                [scene_frame(tmp_path)], AnalysisOptions())


@pytest.mark.asyncio
async def test_long_caption_work_batches_and_keeps_every_scene(tmp_path):
    registry = ExternalToolRegistry(config_file(tmp_path, [server_config("vision", allowed_tools=["describe_frames"])]))
    batches = []

    async def call(server_name, tool_name, args):
        batches.append(args["frames"])
        return {"captions": [{"scene_index": frame["scene_index"], "text": f"scene {frame['scene_index']}"}
                             for frame in reversed(args["frames"])]}

    registry.call = call
    first = scene_frame(tmp_path)
    frames = [first.model_copy(update={"timestamp_ms": i * 1000 + 500,
                                      "scene_start_ms": i * 1000, "scene_end_ms": (i + 1) * 1000})
              for i in range(130)]
    provider = MCPSceneCaptionProvider(registry, "vision", "describe_frames", "test-many-scenes")
    captions = await provider.generate(MediaMetadata(duration_ms=130000, width=16, height=16, fps=1),
                                       frames, AnalysisOptions())
    assert len(batches) == 22 and max(map(len, batches)) <= 6
    assert len(captions) == 130
    assert [caption.start_ms for caption in captions] == list(range(0, 130000, 1000))
    assert captions[-1].text == "scene 129"


@pytest.fixture
def caption_http_server(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    script = '''
import sys
from mcp.server import MCPServer
server = MCPServer("external-vision-test")
@server.tool()
def describe_frames(frames: list[dict], language: str) -> dict:
    assert language == "ko"
    assert all("path" not in frame and frame["image_base64"] for frame in frames)
    return {"captions": [{"scene_index": frame["scene_index"], "text": "실제 HTTP 테스트 응답", "start_ms": 99999} for frame in frames]}
server.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]), json_response=True)
'''
    with (tmp_path / "external.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-B", "-c", script, str(port)], cwd=PROJECT_ROOT,
                                   env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail((tmp_path / "external.log").read_text(encoding="utf-8"))
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                pytest.fail("External MCP server did not start")
            yield f"http://127.0.0.1:{port}/mcp"
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_caption_adapter_calls_real_http_and_preserves_local_time(tmp_path, caption_http_server):
    registry = ExternalToolRegistry(config_file(tmp_path, [server_config(
        "vision", url=caption_http_server, allowed_tools=["describe_frames"],
    )]))
    entries = await registry.discover()
    assert entries[0]["name"] == "vision::describe_frames" and entries[0]["status"] == "available"
    provider = MCPSceneCaptionProvider(registry, "vision", "describe_frames", "test-http-v1")
    captions = await provider.generate(MediaMetadata(duration_ms=1000, width=16, height=16, fps=1),
                                       [scene_frame(tmp_path)], AnalysisOptions())
    assert (captions[0].start_ms, captions[0].end_ms) == (0, 1000)
    assert captions[0].text == "실제 HTTP 테스트 응답"
    assert provider.provider_name == "mcp" and provider.cache_identity["registry"] == registry.fingerprint
