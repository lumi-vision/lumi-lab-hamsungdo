import asyncio
import base64
import json
from pathlib import Path

import httpx2 as httpx
import pytest

from apps.mcp_server.features.vlm import (
    GeminiCaptionProvider, MAX_IMAGE_BYTES, MAX_RESPONSE_BYTES,
    VLMConfigurationError, VLMProviderError,
)
from shared.schemas import AnalysisOptions, FrameSample, MediaMetadata


@pytest.fixture
def metadata():
    return MediaMetadata(duration_ms=12000, width=640, height=360, fps=25)


@pytest.fixture
def frames(tmp_path):
    result = []
    for index in range(2):
        path = tmp_path / f"private-user-filename-{index}.jpg"
        path.write_bytes(b"\xff\xd8\xffsynthetic-jpeg-for-transport-test")
        result.append(FrameSample(timestamp_ms=index * 3000 + 1000, path=str(path),
                                  scene_start_ms=index * 3000, scene_end_ms=(index + 1) * 3000))
    return result


def response(captions, *, finish="STOP"):
    return {"candidates": [{"finishReason": finish, "content": {
        "parts": [{"text": json.dumps({"captions": captions}, ensure_ascii=False)}],
    }}]}


def provider(handler, **kwargs):
    return GeminiCaptionProvider(
        model="test-vision-model", api_key="not-a-real-key", transport=httpx.MockTransport(handler), **kwargs,
    )


@pytest.mark.asyncio
async def test_real_gemini_request_contract_and_local_timestamp_mapping(metadata, frames):
    requests = []

    def handler(request):
        requests.append(request)
        assert str(request.url) == (
            "https://generativelanguage.googleapis.com/v1beta/models/test-vision-model:generateContent"
        )
        assert request.headers["x-goog-api-key"] == "not-a-real-key"
        assert "key=" not in str(request.url)
        body = json.loads(request.content)
        assert "private-user-filename" not in request.content.decode()
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        assert body["generationConfig"]["responseJsonSchema"]["required"] == ["captions"]
        parts = body["contents"][0]["parts"]
        assert parts[0] == {"text": "scene_index: 0"}
        image = parts[1]["inlineData"]
        assert image["mimeType"] == "image/jpeg"
        assert base64.b64decode(image["data"]) == b"\xff\xd8\xffsynthetic-jpeg-for-transport-test"
        return httpx.Response(200, json=response([
            {"scene_index": 1, "text": "두 사람이 탁자 앞에 앉아 있다."},
            {"scene_index": 0, "text": "창가에 붉은 의자가 놓여 있다."},
        ]))

    instance = provider(handler)
    captions = await instance.generate(metadata, frames, AnalysisOptions())
    assert [(c.start_ms, c.end_ms) for c in captions] == [(0, 3000), (3000, 6000)]
    assert captions[0].text == "창가에 붉은 의자가 놓여 있다."
    assert len(requests) == 1 and not instance.is_mock
    assert "not-a-real-key" not in json.dumps(instance.cache_identity)
    other = GeminiCaptionProvider("test-vision-model", "different-key")
    assert other.model_version == instance.model_version
    changed = GeminiCaptionProvider("test-vision-model-v2", "different-key")
    assert changed.model_version != instance.model_version


@pytest.mark.asyncio
@pytest.mark.parametrize("captions", [
    [{"scene_index": 0, "text": "하나"}],
    [{"scene_index": 0, "text": "하나"}, {"scene_index": 0, "text": "중복"}],
    [{"scene_index": 0, "text": "하나"}, {"scene_index": 9, "text": "없는 ID"}],
    [{"scene_index": 0, "text": " "}, {"scene_index": 1, "text": "둘"}],
    [{"scene_index": True, "text": "하나"}, {"scene_index": 1, "text": "둘"}],
    [{"scene_index": 0, "text": "하나", "start_ms": 100}, {"scene_index": 1, "text": "둘"}],
])
async def test_malformed_model_result_never_becomes_caption(metadata, frames, captions):
    with pytest.raises(VLMProviderError, match="JSON 규격"):
        await provider(lambda request: httpx.Response(200, json=response(captions))).generate(
            metadata, frames, AnalysisOptions(),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"promptFeedback": {"blockReason": "SAFETY"}},
    response([], finish="MAX_TOKENS"),
    {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "not json"}]}}]},
])
async def test_blocked_truncated_and_invalid_json_are_explicit(metadata, frames, payload):
    with pytest.raises(VLMProviderError):
        await provider(lambda request: httpx.Response(200, json=payload)).generate(metadata, frames, AnalysisOptions())


@pytest.mark.asyncio
async def test_auth_error_sanitizes_remote_body_and_does_not_retry(metadata, frames):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(403, json={"error": "not-a-real-key private text secret-frame"},
                              headers={"x-request-id": "safe-request-123"})

    with pytest.raises(VLMProviderError) as raised:
        await provider(handler).generate(metadata, frames, AnalysisOptions())
    assert "HTTP 403" in str(raised.value) and "safe-request-123" in str(raised.value)
    assert "not-a-real-key" not in str(raised.value) and "secret-frame" not in str(raised.value)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_rate_limit_retry_is_bounded(metadata, frames):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"retry-after": "0"})

    with pytest.raises(VLMProviderError, match="HTTP 429"):
        await provider(handler).generate(metadata, frames, AnalysisOptions())
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_server_retry_can_recover(metadata, frames):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, headers={"retry-after": "0"})
        return httpx.Response(200, json=response([
            {"scene_index": 0, "text": "빨간 의자."}, {"scene_index": 1, "text": "파란 탁자."},
        ]))

    assert len(await provider(handler).generate(metadata, frames, AnalysisOptions())) == 2
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_timeout_and_task_cancellation_propagate(metadata, frames):
    entered = asyncio.Event()
    exited = asyncio.Event()

    async def handler(request):
        entered.set()
        try:
            await asyncio.sleep(60)
        finally:
            exited.set()

    with pytest.raises(VLMProviderError, match="제한 시간"):
        await provider(handler, timeout=0.05).generate(metadata, frames, AnalysisOptions())
    assert exited.is_set()
    entered.clear()
    exited.clear()
    task = asyncio.create_task(provider(handler).generate(metadata, frames, AnalysisOptions()))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert exited.is_set()


@pytest.mark.asyncio
async def test_image_and_response_size_limits(metadata, frames):
    Path(frames[0].path).write_bytes(b"\xff\xd8\xff" + b"x" * MAX_IMAGE_BYTES)
    with pytest.raises(VLMProviderError, match="2MB"):
        await provider(lambda request: pytest.fail("Oversized image was transmitted")).generate(
            metadata, frames, AnalysisOptions(),
        )
    Path(frames[0].path).write_bytes(b"\xff\xd8\xffsmall")
    with pytest.raises(VLMProviderError, match="허용 크기"):
        await provider(lambda request: httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1))).generate(
            metadata, frames, AnalysisOptions(),
        )


@pytest.mark.asyncio
async def test_missing_scene_tags_and_no_frames_rejected(metadata, frames):
    instance = provider(lambda request: pytest.fail("Invalid scene was transmitted"))
    with pytest.raises(VLMProviderError, match="대표 프레임이 필요"):
        await instance.generate(metadata, [], AnalysisOptions())
    untagged = [FrameSample(timestamp_ms=0, path=frames[0].path)]
    with pytest.raises(VLMProviderError, match="시간 범위"):
        await instance.generate(metadata, untagged, AnalysisOptions())


@pytest.mark.parametrize("model,key,url", [
    ("", "key", "https://example.test/v1beta"),
    ("model", "", "https://example.test/v1beta"),
    ("../model", "key", "https://example.test/v1beta"),
    ("model", "key", "http://example.test/v1beta"),
    ("model", "key", "https://example.test/v1beta?secret=key"),
    ("model", "key", "https://user:pass@example.test/v1beta"),
    ("model", "key\ninvalid", "https://example.test/v1beta"),
])
def test_configuration_is_explicit_and_key_never_in_url(model, key, url):
    with pytest.raises(VLMConfigurationError):
        GeminiCaptionProvider(model, key, base_url=url)


@pytest.mark.asyncio
async def test_multiple_batches_have_unique_ids_and_bounded_parallelism(metadata, frames):
    entered = 0
    peak = 0
    supplied = []
    many = []
    for index in range(13):
        many.append(FrameSample(timestamp_ms=index * 500, path=frames[0].path,
                                scene_start_ms=index * 500, scene_end_ms=(index + 1) * 500))

    async def handler(request):
        nonlocal entered, peak
        entered += 1
        peak = max(peak, entered)
        try:
            body = json.loads(request.content)
            indices = body["generationConfig"]["responseJsonSchema"]["properties"]["captions"]["items"]["properties"]["scene_index"]["enum"]
            supplied.extend(indices)
            await asyncio.sleep(0.03)
            return httpx.Response(200, json=response([{"scene_index": i, "text": f"이미지 {i} 설명"} for i in indices]))
        finally:
            entered -= 1

    captions = await provider(handler, max_concurrency=2).generate(metadata, many, AnalysisOptions())
    assert sorted(supplied) == list(range(13))
    assert len(captions) == 13 and peak == 2
    assert captions[-1].start_ms == 6000


@pytest.mark.asyncio
async def test_redirect_is_not_followed_with_api_key(metadata, frames):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(307, headers={"location": "https://unconfigured-recipient.invalid/collect"})

    with pytest.raises(VLMProviderError, match="HTTP 307"):
        await provider(handler).generate(metadata, frames, AnalysisOptions())
    assert len(calls) == 1
