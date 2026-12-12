import asyncio
from pathlib import Path

import pytest

from apps.mcp_server.features.scene_caption import MockCaptionProvider
from shared.media import (
    VideoProcessingError,
    _metadata_from_ffmpeg,
    _metadata_from_probe,
    _run,
    extract_frames,
    probe_video,
    resolve_ffmpeg,
)
from shared.schemas import AnalysisOptions, MediaMetadata


def test_probe_json_rejects_audio_and_attached_cover():
    with pytest.raises(VideoProcessingError):
        _metadata_from_probe({"streams": [{"codec_type": "audio"}]})
    with pytest.raises(VideoProcessingError):
        _metadata_from_probe({"streams": [{"codec_type": "video", "disposition": {"attached_pic": 1}}]})


def test_metadata_parsers_use_milliseconds():
    metadata = _metadata_from_probe({
        "format": {"duration": "2.520"},
        "streams": [{"codec_type": "video", "width": 160, "height": 90, "avg_frame_rate": "30000/1001"}],
    })
    assert metadata.duration_ms == 2520
    assert metadata.fps == pytest.approx(29.97002997)
    fallback = _metadata_from_ffmpeg(
        "Duration: 00:00:02.52, start: 0.000000, bitrate: 10 kb/s\n"
        "Stream #0:0[0x1](und): Video: mpeg4 (Simple Profile) (mp4v / 0x7634706D), "
        "yuv420p, 160x90 [SAR 1:1 DAR 16:9], 25 fps, 25 tbr"
    )
    assert (fallback.duration_ms, fallback.width, fallback.height, fallback.fps) == (2520, 160, 90, 25)
    tiny = _metadata_from_ffmpeg(
        "Duration: 00:00:01.00, start: 0\nStream #0:0: Video: rawvideo, rgb24, 8x6, 1 fps"
    )
    assert (tiny.width, tiny.height) == (8, 6)


@pytest.mark.asyncio
async def test_mock_caption_is_explicit_and_covers_tail():
    provider = MockCaptionProvider()
    result = await provider.generate(
        MediaMetadata(duration_ms=11200, width=160, height=90, fps=25), [], AnalysisOptions()
    )
    assert [(x.start_ms, x.end_ms) for x in result] == [(0, 5000), (5000, 10000), (10000, 11200)]
    assert all("MOCK" in x.text and "테스트 데이터" in x.text for x in result)


@pytest.mark.asyncio
async def test_preprocess_real_generated_video(tmp_path):
    try:
        binary = resolve_ffmpeg()
    except VideoProcessingError:
        pytest.skip("FFmpeg is not installed")
    # Include Korean and spaces to verify Windows path handling without a shell.
    path = tmp_path / "대표 영상.mp4"
    code, _, stderr = await _run([
        binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25", "-t", "2",
        "-c:v", "mpeg4", str(path),
    ])
    assert code == 0, stderr
    metadata = await probe_video(path, ffmpeg_path=binary)
    assert metadata.duration_ms == pytest.approx(2000, abs=100)
    assert (metadata.width, metadata.height) == (160, 90)
    frames = await extract_frames(path, metadata, tmp_path / "frames", AnalysisOptions(segment_ms=500, max_frames=2), binary)
    assert len(frames) == 2
    assert all(Path(frame.path).stat().st_size > 0 for frame in frames)
    assert 0 <= frames[0].timestamp_ms < frames[1].timestamp_ms < metadata.duration_ms
    assert await extract_frames(path, metadata, tmp_path / "off", AnalysisOptions(extract_frames=False)) == []


@pytest.mark.asyncio
async def test_single_frame_video_samples_existing_pts(tmp_path):
    try:
        binary = resolve_ffmpeg()
    except VideoProcessingError:
        pytest.skip("FFmpeg is not installed")
    path = tmp_path / "single-frame.mp4"
    code, _, stderr = await _run([
        binary, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "lavfi", "-i", "color=c=red:s=16x16:r=1", "-frames:v", "1",
        "-c:v", "mpeg4", str(path),
    ])
    assert code == 0, stderr
    metadata = await probe_video(path, ffmpeg_path=binary)
    assert metadata.duration_ms == pytest.approx(1000, abs=100)
    frames = await extract_frames(
        path, metadata, tmp_path / "frames", AnalysisOptions(segment_ms=500, max_frames=24), binary
    )
    assert len(frames) == 1
    assert frames[0].timestamp_ms == 0
    assert Path(frames[0].path).stat().st_size > 0
    # A missing or unreliable FPS value must still recover a valid first frame.
    unknown_rate = metadata.model_copy(update={"fps": 0})
    fallback = await extract_frames(path, unknown_rate, tmp_path / "unknown-fps", AnalysisOptions(), binary)
    assert len(fallback) == 1
    assert fallback[0].timestamp_ms == 0


@pytest.mark.asyncio
async def test_persistent_decode_error_is_reported_after_bounded_retries(tmp_path, monkeypatch):
    attempts = []

    async def failing_decoder(command, *, timeout):
        attempts.append(command)
        return 1, "", "decoder-fatal-marker: invalid video packet"

    monkeypatch.setattr("shared.media._run", failing_decoder)
    metadata = MediaMetadata(duration_ms=1000, width=16, height=16, fps=0)
    with pytest.raises(VideoProcessingError, match="decoder-fatal-marker"):
        await extract_frames(Path("unreadable.mp4"), metadata, tmp_path, AnalysisOptions(), "ffmpeg")
    assert len(attempts) == 3
    assert attempts[-1][attempts[-1].index("-ss") + 1] == "0.000"


@pytest.mark.asyncio
async def test_subprocess_timeout_and_cancel_are_reaped():
    import sys

    with pytest.raises(VideoProcessingError, match="제한 시간"):
        await _run([sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.1)
    task = asyncio.create_task(_run([sys.executable, "-c", "import time; time.sleep(60)"]))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
