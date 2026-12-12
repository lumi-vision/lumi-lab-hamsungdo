"""Job lifecycle, filesystem policy and durable cache tests."""
import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

import apps.mcp_server.jobs as jobs_module
from apps.mcp_server.jobs import JobManager, JobStore
from shared.config import Settings
from shared.schemas import AnalysisOptions, CaptionSegment, FrameSample, MediaMetadata


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "videos" / "sample.mp4"
    path.parent.mkdir()
    path.write_bytes(b"synthetic-placeholder")
    return path


@pytest.fixture
def settings(tmp_path, video):
    return Settings(data_dir=tmp_path / "data", allowed_dirs=(video.parent,),
                    max_concurrent_jobs=1)


@pytest.fixture
def fake_probe(monkeypatch):
    calls = []

    async def probe(path, *args):
        calls.append(path)
        await asyncio.sleep(0)
        return MediaMetadata(duration_ms=12000, width=320, height=180, fps=24)

    monkeypatch.setattr(jobs_module, "probe_video", probe)
    return calls


async def terminal(manager, job_id):
    for _ in range(200):
        state = await manager.status(job_id)
        if state.status in {"completed", "failed", "cancelled"}:
            return state
        await asyncio.sleep(0.01)
    raise AssertionError("Analysis did not finish")


@pytest.mark.asyncio
async def test_lifecycle_cache_and_settings_partition(settings, video, fake_probe):
    manager = JobManager(settings)
    options = AnalysisOptions(extract_frames=False)
    try:
        queued = await manager.start(str(video), options=options)
        assert queued.status == "queued" and queued.job_id and not queued.cached
        done = await terminal(manager, queued.job_id)
        assert done.status == "completed" and done.progress == 100
        result = await manager.result(queued.job_id)
        assert result.media_id == queued.media_id
        assert result.is_mock and result.results
        assert all("MOCK" in item.text for item in result.results)
        cached = await manager.start(str(video), options=options)
        assert cached.cached and cached.job_id == queued.job_id
        changed_options = await manager.start(
            str(video), options=AnalysisOptions(extract_frames=False, segment_ms=1000),
        )
        assert changed_options.job_id != queued.job_id and not changed_options.cached
        assert (await terminal(manager, changed_options.job_id)).status == "completed"
        assert len(fake_probe) == 2
        assert list((settings.data_dir / "results").glob("*.json"))
    finally:
        await manager.close()
    # Results and cache survive process/manager recreation.
    restarted = JobManager(settings)
    try:
        cached = await restarted.start(str(video), options=options)
        assert cached.cached and cached.job_id == queued.job_id
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_changed_file_invalidates_cache(settings, video, fake_probe):
    manager = JobManager(settings)
    options = AnalysisOptions(extract_frames=False)
    try:
        first = await manager.start(str(video), options=options)
        await terminal(manager, first.job_id)
        video.write_bytes(video.read_bytes() + b"-changed")
        second = await manager.start(str(video), options=options)
        assert first.media_id != second.media_id
        assert not second.cached
        await terminal(manager, second.job_id)
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_path_policy_and_unsupported_feature(settings, video, tmp_path):
    manager = JobManager(settings)
    outside = tmp_path / "videos-other" / "outside.mp4"
    outside.parent.mkdir()
    outside.write_bytes(b"outside")
    try:
        with pytest.raises(ValueError, match="outside LUMI_ALLOWED_DIRS"):
            await manager.start(str(outside))
        with pytest.raises(ValueError, match="does not exist"):
            await manager.start(str(video.parent / "missing.mp4"))
        with pytest.raises(ValueError, match="Unsupported feature"):
            await manager.start(str(video), feature="pse_risk")
        with pytest.raises(ValueError, match="Unknown analysis job"):
            await manager.status("not-a-job")
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_cancel_running_and_queued_jobs(settings, video, monkeypatch):
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def blocking_probe(*args):
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()

    monkeypatch.setattr(jobs_module, "probe_video", blocking_probe)
    manager = JobManager(settings)
    try:
        first = await manager.start(str(video), options=AnalysisOptions(extract_frames=False))
        await asyncio.wait_for(started.wait(), 2)
        assert (await manager.status(first.job_id)).status == "running"
        second = await manager.start(
            str(video), options=AnalysisOptions(segment_ms=1000, extract_frames=False),
        )
        assert (await manager.status(second.job_id)).status == "queued"
        assert (await manager.cancel(second.job_id)).cancelled
        assert (await manager.cancel(first.job_id)).cancelled
        assert stopped.is_set()
        assert (await manager.status(first.job_id)).status == "cancelled"
        with pytest.raises(ValueError, match="unavailable"):
            await manager.result(first.job_id)
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_cancel_before_worker_first_instruction(settings, video, fake_probe):
    manager = JobManager(settings)
    options = AnalysisOptions(extract_frames=False)
    try:
        first = await manager.start(str(video), options=options)
        # No intervening await: the newly scheduled worker has not entered _run.
        worker = manager._tasks[first.job_id]
        worker.cancel()
        assert (await manager.cancel(first.job_id)).cancelled
        assert (await manager.status(first.job_id)).status == "cancelled"
        assert first.job_id not in manager._tasks
        retry = await manager.start(str(video), options=options)
        assert retry.job_id != first.job_id and not retry.cached
        assert (await terminal(manager, retry.job_id)).status == "completed"
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_provider_error_is_persisted(settings, video, monkeypatch):
    async def bad_probe(*args):
        raise ValueError("Video metadata is invalid")

    monkeypatch.setattr(jobs_module, "probe_video", bad_probe)
    manager = JobManager(settings)
    try:
        job = await manager.start(str(video))
        state = await terminal(manager, job.job_id)
        assert state.status == "failed"
        assert state.error_message == "Video metadata is invalid"
        again = await manager.start(str(video))
        assert again.job_id != job.job_id and not again.cached
        await terminal(manager, again.job_id)
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_provider_version_partitions_cache(settings, video, fake_probe):
    class NewProvider:
        model_version = "test-provider-v2"

        async def generate(self, metadata, frames, options):
            return [CaptionSegment(start_ms=0, end_ms=metadata.duration_ms, text="test result")]

    first_manager = JobManager(settings)
    try:
        first = await first_manager.start(str(video), options=AnalysisOptions(extract_frames=False))
        await terminal(first_manager, first.job_id)
    finally:
        await first_manager.close()
    second_manager = JobManager(replace(settings, model_version="test-provider-v2"), NewProvider())
    try:
        second = await second_manager.start(str(video), options=AnalysisOptions(extract_frames=False))
        assert second.job_id != first.job_id and not second.cached
        assert (await terminal(second_manager, second.job_id)).status == "completed"
        assert not (await second_manager.result(second.job_id)).is_mock
    finally:
        await second_manager.close()


def test_restart_marks_abandoned_jobs_failed(settings, video):
    from shared.media_identity import identify_media

    store = JobStore(settings.data_dir)
    job_id = store.add(identify_media(video), "scene_caption", "mock-v1", AnalysisOptions(), "cache")
    assert store.get(job_id)["status"] == "queued"
    restarted = JobStore(settings.data_dir)
    row = restarted.get(job_id)
    assert row["status"] == "failed"
    assert "restarted" in row["error_message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("corruption", ["invalid_json", "wrong_media", "wrong_version", "wrong_feature"])
async def test_corrupt_cache_is_invalidated_and_reanalyzed(settings, video, fake_probe, corruption):
    manager = JobManager(settings)
    options = AnalysisOptions(extract_frames=False)
    try:
        first = await manager.start(str(video), options=options)
        assert (await terminal(manager, first.job_id)).status == "completed"
        row = manager.store.get(first.job_id)
        payload = json.loads(row["result_json"])
        if corruption == "invalid_json":
            broken = "{not valid JSON"
        else:
            field, value = {
                "wrong_media": ("media_id", "another-video"),
                "wrong_version": ("model_version", "old-model"),
                "wrong_feature": ("feature", "pse_risk"),
            }[corruption]
            payload[field] = value
            broken = json.dumps(payload)
        with manager.store._connect() as conn:
            conn.execute("UPDATE jobs SET result_json=? WHERE job_id=?", (broken, first.job_id))
        retry = await manager.start(str(video), options=options)
        assert retry.job_id != first.job_id and not retry.cached
        assert (await manager.status(first.job_id)).status == "failed"
        assert (await terminal(manager, retry.job_id)).status == "completed"
        assert len(fake_probe) == 2
        cached = await manager.start(str(video), options=options)
        assert cached.cached and cached.job_id == retry.job_id
    finally:
        await manager.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["deleted", "empty", "outside", "no_frames"])
async def test_invalid_frame_artifacts_trigger_reanalysis(settings, video, fake_probe, monkeypatch, damage):
    extraction_calls = []

    async def fake_extract(path, metadata, output_dir, options, *args):
        extraction_calls.append(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        frame = output_dir / "frame.jpg"
        frame.write_bytes(b"sample-frame")
        return [FrameSample(timestamp_ms=0, path=str(frame.resolve()))]

    monkeypatch.setattr(jobs_module, "extract_frames", fake_extract)
    manager = JobManager(settings)
    try:
        first = await manager.start(str(video))
        assert (await terminal(manager, first.job_id)).status == "completed"
        result = await manager.result(first.job_id)
        frame = Path(result.frames[0].path)
        if damage == "deleted":
            frame.unlink()
        elif damage == "empty":
            frame.write_bytes(b"")
        else:
            payload = result.model_dump(mode="json")
            if damage == "outside":
                # A tampered reference must not permit reading outside artifacts.
                payload["frames"][0]["path"] = str(video)
            else:
                payload["frames"] = []
            with manager.store._connect() as conn:
                conn.execute("UPDATE jobs SET result_json=? WHERE job_id=?",
                             (json.dumps(payload), first.job_id))
        retry = await manager.start(str(video))
        assert retry.job_id != first.job_id and not retry.cached
        assert (await terminal(manager, retry.job_id)).status == "completed"
        assert len(extraction_calls) == 2
        restored = await manager.result(retry.job_id)
        assert Path(restored.frames[0].path).stat().st_size > 0
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_missing_json_export_is_restored_without_analysis(settings, video, fake_probe):
    manager = JobManager(settings)
    options = AnalysisOptions(extract_frames=False)
    try:
        first = await manager.start(str(video), options=options)
        assert (await terminal(manager, first.job_id)).status == "completed"
        exported = next((settings.data_dir / "results").glob("*.json"))
        exported.unlink()
        cached = await manager.start(str(video), options=options)
        assert cached.cached and cached.job_id == first.job_id
        assert len(fake_probe) == 1
        assert json.loads(exported.read_text(encoding="utf-8"))["media_id"] == first.media_id
    finally:
        await manager.close()


def test_store_connections_are_explicitly_closed(settings):
    import sqlite3

    store = JobStore(settings.data_dir)
    with store._connect() as connection:
        assert connection.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
