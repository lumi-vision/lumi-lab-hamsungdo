import asyncio
from pathlib import Path

import pytest

import server.scenes as scenes_module
from server.media import VideoProcessingError, _run, probe_video, resolve_ffmpeg
from server.scenes import _intervals_from_cuts, detect_scenes, extract_scene_frames
from shared.schemas import AnalysisOptions, MediaMetadata, SceneInterval


def options(**kwargs):
    return AnalysisOptions(scene_detection=True, **kwargs)


def test_short_shot_merging_static_splitting_and_complete_coverage():
    result = _intervals_from_cuts(7100, [0, 100, 2000, 2200, 7000], options(max_scene_ms=3000))
    assert [(s.start_ms, s.end_ms) for s in result] == [(0, 2000), (2000, 4550), (4550, 7100)]
    assert all(s.end_ms - s.start_ms <= 3000 for s in result)
    assert _intervals_from_cuts(80, [], options())[0].end_ms == 80


def test_scene_budget_never_silently_drops_later_scenes():
    with pytest.raises(VideoProcessingError, match="max_frames|한도"):
        _intervals_from_cuts(10000, [], options(max_frames=2, max_scene_ms=3000))


@pytest.mark.asyncio
async def test_actual_scene_cuts_and_correct_per_scene_frame_colors(tmp_path):
    binary = resolve_ffmpeg()
    path = tmp_path / "실제 장면 전환.mp4"
    code, _, stderr = await _run([
        binary, "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "lavfi", "-i", "color=c=black:s=160x90:r=25:d=1.2",
        "-f", "lavfi", "-i", "color=c=white:s=160x90:r=25:d=1.6",
        "-f", "lavfi", "-i", "color=c=red:s=160x90:r=25:d=1.2",
        "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[out]",
        "-map", "[out]", "-c:v", "mpeg4", str(path),
    ])
    assert code == 0, stderr
    metadata = await probe_video(path, binary)
    requested = options(max_scene_ms=6000)
    scenes = await detect_scenes(path, metadata, requested, binary)
    assert len(scenes) == 3
    assert scenes[0].start_ms == 0 and scenes[-1].end_ms == metadata.duration_ms
    assert scenes[0].end_ms == pytest.approx(1200, abs=50)
    assert scenes[1].end_ms == pytest.approx(2800, abs=50)
    samples = await extract_scene_frames(path, metadata, tmp_path / "frames", requested, scenes, binary)
    assert len(samples) == 3
    import cv2
    import numpy as np

    means = []
    for sample, scene in zip(samples, scenes):
        assert (sample.scene_start_ms, sample.scene_end_ms) == (scene.start_ms, scene.end_ms)
        assert scene.start_ms <= sample.timestamp_ms < scene.end_ms
        decoded = cv2.imdecode(np.fromfile(sample.path, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert decoded is not None
        means.append(decoded.mean(axis=(0, 1)))
    assert max(means[0]) < 15  # black
    assert min(means[1]) > 235  # white
    assert means[2][2] > 200 and means[2][0] < 30  # red, BGR order


@pytest.mark.asyncio
async def test_static_scene_duration_cap_and_one_frame_video(tmp_path):
    binary = resolve_ffmpeg()
    path = tmp_path / "one-frame.mp4"
    code, _, stderr = await _run([
        binary, "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "lavfi", "-i", "color=c=blue:s=16x16:r=1", "-frames:v", "1", "-c:v", "mpeg4", str(path),
    ])
    assert code == 0, stderr
    metadata = await probe_video(path, binary)
    scenes = await detect_scenes(path, metadata, options(), binary)
    assert len(scenes) == 1
    samples = await extract_scene_frames(path, metadata, tmp_path / "frames", options(), scenes, binary)
    assert len(samples) == 1 and samples[0].timestamp_ms == 0


@pytest.mark.asyncio
async def test_extraction_never_falls_back_to_another_scene(tmp_path, monkeypatch):
    attempts = []

    async def missing(command, *, timeout):
        attempts.append(float(command[command.index("-ss") + 1]))
        return 0, "", "no frame"

    monkeypatch.setattr(scenes_module, "_run", missing)
    with pytest.raises(VideoProcessingError, match="장면 1"):
        await extract_scene_frames(
            Path("movie.mp4"), MediaMetadata(duration_ms=6000, width=16, height=16, fps=0),
            tmp_path, options(), [SceneInterval(start_ms=3000, end_ms=4000)], "ffmpeg",
        )
    assert attempts == [3.5, 3.0]


@pytest.mark.asyncio
async def test_detection_timeout_budget_and_cancellation_propagate(monkeypatch):
    started = asyncio.Event()
    ended = asyncio.Event()

    async def waiting(command, *, timeout):
        assert timeout == 300
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            ended.set()

    monkeypatch.setattr(scenes_module, "_run", waiting)
    task = asyncio.create_task(detect_scenes(
        Path("movie.mp4"), MediaMetadata(duration_ms=6000, width=16, height=16, fps=25), options(), "ffmpeg",
    ))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ended.is_set()
