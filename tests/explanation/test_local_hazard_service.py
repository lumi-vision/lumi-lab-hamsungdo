"""Local file safety, actual still extraction, subtitles and no-cost orchestration."""

import asyncio
import json
import subprocess

import cv2
import httpx2 as httpx
import numpy as np
import pytest

from shared.config import Settings
from shared.media_identity import identify_media
from shared.media import resolve_ffmpeg
from core.explanation.hazard_subtitles.contracts import Hazard
from core.explanation.hazard_subtitles.gemini import CaptionError, GeminiCaptioner
from core.explanation.hazard_subtitles.service import LocalSubtitleService


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "media" / "red-blue.mp4"
    path.parent.mkdir()
    subprocess.run(
        [resolve_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=3",
         "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=3", "-filter_complex",
         "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(path)],
        stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return path


class FakeCaptioner:
    def __init__(self):
        self.calls = []
        self.block = None
        self.entered = asyncio.Event()
        self.fail = False

    async def describe(self, image, risk_types):
        self.calls.append((image, risk_types))
        self.entered.set()
        if self.block is not None:
            await self.block.wait()
        if self.fail:
            raise CaptionError("Gemini 사용 한도에 도달했습니다. 자동 재시도하지 않습니다.")
        frame = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert frame is not None and frame.shape[0] <= 360 and frame.shape[1] <= 640
        pixel = frame[10, 10]
        return "붉은 화면이 보임" if pixel[2] > pixel[0] else "푸른 화면이 보임"


@pytest.fixture
def settings(tmp_path, video):
    return Settings(data_dir=tmp_path / "data", allowed_dirs=(video.parent,), gemini_api_key="")


def hazard(start=4000, end=5500, label="적색 플래시"):
    return Hazard(start_ms=start, end_ms=end, risk_types=[label])


async def terminal(service, started):
    for _ in range(300):
        status = service.status(started["job_id"])
        if status["status"] in {"completed", "failed", "cancelled"}:
            return status
        await asyncio.sleep(0.01)
    raise AssertionError("subtitle job did not finish")


@pytest.mark.asyncio
async def test_real_video_to_jpeg_json_srt_and_persistent_cache(settings, video):
    original = video.read_bytes()
    fake = FakeCaptioner()
    service = LocalSubtitleService(settings, captioner=fake, free_project_confirmed=True)
    try:
        assert service.capabilities()["uploads_required"] is False
        started = await service.start(str(video), [hazard(), hazard(500, 1000, "휘도 플래시")])
        assert started["media_id"] == identify_media(video).media_id
        assert (await terminal(service, started))["status"] == "completed"
        result = service.result(started["job_id"])
        assert result["metadata"]["duration_ms"] == result["duration_ms"] == 6000
        assert [(e["start_ms"], e["end_ms"]) for e in result["events"]] == [(500, 1000), (4000, 5500)]
        assert [e["description"] for e in result["events"]] == ["붉은 화면이 보임", "푸른 화면이 보임"]
        assert result["events"][1]["warning_start_ms"] == 1000
        assert result["events"][1]["representative_ms"] == 4750
        from core.explanation.hazard_subtitles.chat import answer_question
        reply = await answer_question(service, "왜?", started["job_id"], "event-2")
        assert "적색 플래시" in reply["text"] and "측정값은 확인할 수 없어요" in reply["text"]
        assert len(fake.calls) == 2
        assert "00:00:01,000 --> 00:00:02,000" in service.result(started["job_id"], "srt")["text"]
        duplicate = await service.start(str(video), [hazard(500, 1000, "휘도 플래시"), hazard(), hazard()])
        assert duplicate["cached"] and duplicate["job_id"] == started["job_id"]
        assert video.read_bytes() == original
    finally:
        await service.close()
    restarted_fake = FakeCaptioner()
    restarted = LocalSubtitleService(settings, captioner=restarted_fake, free_project_confirmed=True)
    try:
        reused = await restarted.start(str(video), [hazard(), hazard(500, 1000, "휘도 플래시")])
        assert reused["cached"] and restarted_fake.calls == []
        assert restarted.result(reused["job_id"])["media_id"] == identify_media(video).media_id
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_allowed_paths_extensions_and_changed_source(settings, video, tmp_path):
    service = LocalSubtitleService(settings, captioner=FakeCaptioner(), free_project_confirmed=True)
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(video.read_bytes())
    bad = video.with_suffix(".txt")
    bad.write_text("not a video")
    try:
        for path in (outside, bad, video.parent / "missing.mp4"):
            with pytest.raises(ValueError):
                await service.start(str(path), [hazard()])
        started = await service.start(str(video), [hazard()])
        assert (await terminal(service, started))["status"] == "completed"
        video.write_bytes(video.read_bytes() + b"changed")
        with pytest.raises(ValueError, match="바뀌었거나"):
            service.result(started["job_id"])
        assert video.exists()
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_symlink_escape_is_rejected(settings, video, tmp_path):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(video.read_bytes())
    link = video.parent / "linked.mp4"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Windows account cannot create symlinks")
    service = LocalSubtitleService(settings, captioner=FakeCaptioner(), free_project_confirmed=True)
    try:
        with pytest.raises(ValueError, match="허용 폴더"):
            await service.start(str(link), [hazard()])
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_empty_hazards_without_api_and_out_of_range(settings, video):
    service = LocalSubtitleService(settings, free_project_confirmed=False)
    try:
        assert not service.capabilities()["ready"]
        started = await service.start(str(video), [])
        assert (await terminal(service, started))["status"] == "completed"
        assert service.result(started["job_id"])["subtitles"] == []
        with pytest.raises(ValueError, match="무료"):
            await service.start(str(video), [hazard()])
    finally:
        await service.close()
    fake = FakeCaptioner()
    service = LocalSubtitleService(settings, captioner=fake, free_project_confirmed=True)
    try:
        started = await service.start(str(video), [hazard(5900, 7000)])
        done = await terminal(service, started)
        assert done["status"] == "failed" and "길이" in done["error_message"]
        assert fake.calls == []
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_daily_limit_and_failed_jobs_do_not_retry(settings, video):
    fake = FakeCaptioner()
    service = LocalSubtitleService(settings, captioner=fake, free_project_confirmed=True, daily_requests=1)
    try:
        first = await service.start(str(video), [hazard(500, 1000)])
        assert (await terminal(service, first))["status"] == "completed"
        second = await service.start(str(video), [hazard()])
        done = await terminal(service, second)
        assert done["status"] == "failed" and "일일" in done["error_message"]
        same = await service.start(str(video), [hazard()])
        assert same["status"] == "failed" and len(fake.calls) == 1
        assert service.capabilities()["daily_requests_used"] == 1
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_cancellation_keeps_original(settings, video):
    original = video.read_bytes()
    fake = FakeCaptioner()
    fake.block = asyncio.Event()
    service = LocalSubtitleService(settings, captioner=fake, free_project_confirmed=True)
    try:
        started = await service.start(str(video), [hazard()])
        await asyncio.wait_for(fake.entered.wait(), 10)
        queued = await service.start(str(video), [hazard(500, 1000)])
        assert (await service.cancel(queued["job_id"]))["status"] == "cancelled"
        assert (await service.cancel(started["job_id"]))["status"] == "cancelled"
        assert video.read_bytes() == original and len(fake.calls) == 1
        with pytest.raises(ValueError):
            service.result(started["job_id"])
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_file_change_during_caption_does_not_cache_or_publish(settings, video):
    class MutatingCaptioner(FakeCaptioner):
        async def describe(self, image, risk_types):
            description = await super().describe(image, risk_types)
            video.write_bytes(video.read_bytes() + b"changed")
            return description

    service = LocalSubtitleService(settings, captioner=MutatingCaptioner(), free_project_confirmed=True)
    try:
        started = await service.start(str(video), [hazard()])
        assert (await terminal(service, started))["status"] == "failed"
        assert service._row("SELECT COUNT(*) AS n FROM captions")["n"] == 0
    finally:
        await service.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("model,thinking", [
    ("gemini-2.5-flash-lite", {"thinkingBudget": 0}),
    ("gemini-3.5-flash-lite", {"thinkingLevel": "minimal"}),
])
async def test_gemini_light_request_and_no_retry(model, thinking):
    calls = []

    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        assert body["generationConfig"] == {"temperature": 0.1, "maxOutputTokens": 128,
                                            "thinkingConfig": thinking}
        assert len(body["contents"][0]["parts"]) == 2
        return httpx.Response(429, text="secret-key")

    provider = GeminiCaptioner("secret-key", model, httpx.MockTransport(handler))
    with pytest.raises(CaptionError, match="한도") as error:
        await provider.describe(b"jpeg", ["적색 플래시"])
    assert "secret-key" not in str(error.value) and len(calls) == 1


def test_contracts_validate_boundaries_and_overlap():
    from core.explanation.hazard_subtitles.contracts import DescribedHazard, build_cues, clean_description
    a = DescribedHazard(start_ms=4050, end_ms=5100, risk_types=["적색 플래시"],
                        warning_start_ms=1050, representative_ms=4500, event_id="a", description="경광등이 보임")
    b = DescribedHazard(start_ms=4500, end_ms=5500, risk_types=["휘도 플래시"],
                        warning_start_ms=1500, representative_ms=4700, event_id="b", description="밝은 화면이 보임")
    cues = build_cues([a, b])
    assert cues[0].start_ms == 1050 and "3초 뒤" in cues[0].text
    assert any("\n" in cue.text for cue in cues)
    assert all(left.end_ms <= right.start_ms for left, right in zip(cues, cues[1:]))
    assert cues[-1].end_ms == 5500
    with pytest.raises(ValueError):
        clean_description("가" * 31)
    with pytest.raises(ValueError):
        DescribedHazard(**{**a.model_dump(), "warning_start_ms": 0})
