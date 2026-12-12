"""엔진 결과 캐시(명세 12 P2)와 영상 내용 기준 media_id(백로그 15).

- 같은 요청(영상 내용 sha256 + model_id + 검사 유형 + 모드)이면 엔진을 한 번만 돌린다. 동시에 와도 한 번이다.
- 하나라도 다르면 따로 돌린다. 실패·취소한 실행은 캐시에 남지 않는다.
- 큰 영상은 처음 한 번만 끝까지 읽고, 경로·크기·수정 시각이 같으면 저장된 값을 다시 쓴다.
- 옛 기록(경로 기준 media_id)은 옮기지 않고 "다시 분석"으로 안내한다.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil

import pytest

from core import engine as lumi_engine
from core.engine import digest as digest_module
from core.engine import run as engine_run
from core.engine.cache import EngineCache
from core.engine.digest import DigestMemo
from core.explanation.hazard_subtitles.service import MEDIA_CHANGED, resolve_media
from shared.media_identity import identify_media


@pytest.fixture
def engine(monkeypatch):
    """가짜 실행기: 부른 횟수를 세고, 실제 실행기처럼 결과 폴더에 측정 기록과 보정본을 쓴다."""
    calls = []

    async def run_runner(python, video_path, output_path, model_id, *, analysis_mode, hazard_types, progress):
        calls.append((Path(video_path).name, model_id, analysis_mode, hazard_types))
        await asyncio.sleep(0.01)
        output_path = Path(output_path)
        if Path(video_path).name == "broken.mp4":
            raise lumi_engine.EngineError("영상을 읽지 못했습니다.")
        record = {"format": "lumi-measurements/1", "status": "completed",
                  "engine": {"model_id": model_id, "name": lumi_engine.model_info(model_id).engine},
                  "hazard_types_checked": hazard_types or ["휘도 플래시"],
                  "segments": [{"start": 1.0, "end": 2.0, "hazard_type": "휘도 플래시"}],
                  "measurements": {"frame_ms": [0, 33]}, "criteria": {}}
        (output_path.parent / "lumi-measurements.json").write_text(json.dumps(record), encoding="utf-8")
        payload = {"kind": "detection", "danger_segments": [{"start": 1.0, "end": 2.0, "risk": "휘도 플래시"}],
                   "verified_strengths": [], "hazard_types": hazard_types}
        if analysis_mode == "verify":
            output_path.write_bytes(b"corrected")
            second = output_path.with_name("strength-60.mp4")
            second.write_bytes(b"stronger")
            payload.update(kind="video", output_path=str(output_path), verified_strengths=[
                {"reduction_percent": 30, "output_path": str(output_path)},
                {"reduction_percent": 60, "output_path": str(second)}])
        return payload

    monkeypatch.setattr(engine_run, "run_runner", run_runner)
    return calls


def video(folder: Path, name="clip.mp4", content=b"same video bytes") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(content)
    return path


def analyze(source, out: Path, cache, model_id="lumi-partial-1-1", mode="detect", types=None):
    return asyncio.run(lumi_engine.run_engine(source, model_id, mode, types, output_path=out / "processed.mp4",
                                              python="python", cache=cache))


def test_the_same_request_runs_the_engine_once_and_every_job_gets_the_result(engine, tmp_path):
    cache = EngineCache(tmp_path / "cache")
    source = video(tmp_path / "videos")
    first = analyze(source, tmp_path / "job1", cache, mode="verify")
    # Same content at another path (a moved or copied video) is the same request.
    copy = video(tmp_path / "elsewhere", "renamed.mp4")
    second = analyze(copy, tmp_path / "job2", cache, mode="verify")
    assert len(engine) == 1 and (first.cached, second.cached) == (False, True)
    for job, result in ((tmp_path / "job1", first), (tmp_path / "job2", second)):
        assert (job / "processed.mp4").read_bytes() == b"corrected"
        assert (job / "strength-60.mp4").read_bytes() == b"stronger"
        assert result.output_dir == job and result.detections()["segments"][0]["start_ms"] == 1000
        assert [choice["output_path"] for choice in result.verified_strengths] == [
            str(job / "processed.mp4"), str(job / "strength-60.mp4")]
        assert result.prediction()["output_path"] == str(job / "processed.mp4")
    assert first.danger_segments == second.danger_segments
    assert not list((tmp_path / "cache").glob("*.part-*"))


def test_a_different_model_types_mode_or_content_is_a_different_request(engine, tmp_path):
    cache = EngineCache(tmp_path / "cache")
    source = video(tmp_path / "videos")
    for model_id, mode, types in [("lumi-partial-1-1", "detect", None), ("lumi-partial-b2", "detect", None),
                                  ("lumi-partial-1-1", "verify", None), ("lumi-partial-1-1", "detect", ["휘도 플래시"]),
                                  ("lumi-partial-1-1", "detect", None)]:
        analyze(source, tmp_path / f"job-{len(engine)}", cache, model_id, mode, types)
    assert len(engine) == 4   # the last request repeats the first
    analyze(video(tmp_path / "other", content=b"another video"), tmp_path / "job-other", cache)
    assert len(engine) == 5
    key = EngineCache.key("a" * 64, "lumi-partial-1-1", None, "detect")
    assert len({key, EngineCache.key("b" * 64, "lumi-partial-1-1", None, "detect"),
                EngineCache.key("a" * 64, "lumi-partial-b2", None, "detect"),
                EngineCache.key("a" * 64, "lumi-partial-1-1", ["휘도 플래시"], "detect"),
                EngineCache.key("a" * 64, "lumi-partial-1-1", None, "verify")}) == 5


def test_requests_arriving_together_wait_for_one_run(engine, tmp_path):
    cache = EngineCache(tmp_path / "cache")
    source = video(tmp_path / "videos")

    async def both():
        return await asyncio.gather(*(lumi_engine.run_engine(
            source, "lumi-partial-1-1", output_path=tmp_path / f"job{index}" / "processed.mp4", python="python",
            cache=cache) for index in range(3)))

    results = asyncio.run(both())
    assert len(engine) == 1 and sorted(result.cached for result in results) == [False, True, True]
    assert all((tmp_path / f"job{index}" / "lumi-measurements.json").is_file() for index in range(3))


def test_failed_runs_and_broken_entries_are_not_reused(engine, tmp_path):
    cache = EngineCache(tmp_path / "cache")
    broken = video(tmp_path / "videos", "broken.mp4")
    for _ in range(2):
        with pytest.raises(lumi_engine.EngineError, match="읽지 못했습니다"):
            analyze(broken, tmp_path / "job", cache)
    assert len(engine) == 2 and not any((tmp_path / "cache").glob("*.part-*"))
    source = video(tmp_path / "videos")
    analyze(source, tmp_path / "job1", cache)
    for entry in (tmp_path / "cache").glob("*/entry.json"):
        (entry.parent / "lumi-measurements.json").unlink()   # a damaged entry runs the engine again
    analyze(source, tmp_path / "job2", cache)
    assert len(engine) == 4


def test_a_video_is_hashed_once_while_its_path_size_and_time_stay(tmp_path, monkeypatch):
    reads = []
    real = digest_module.hash_file
    monkeypatch.setattr(digest_module, "hash_file", lambda path: reads.append(path) or real(path))
    record = tmp_path / "digests.json"
    source = video(tmp_path / "videos")
    expected = hashlib.sha256(b"same video bytes").hexdigest()
    assert DigestMemo(record).sha256(source) == expected
    assert DigestMemo(record).sha256(source) == expected   # a new process reads the saved record
    assert len(reads) == 1
    source.write_bytes(b"edited video")
    assert DigestMemo(record).sha256(source) == hashlib.sha256(b"edited video").hexdigest()
    assert len(reads) == 2
    saved = json.loads(record.read_text(encoding="utf-8"))
    assert saved["format"] == "lumi-media-digests/1" and list(saved["files"]) == [str(source.resolve())]


def test_media_id_is_the_content_sha256_and_survives_a_move(tmp_path):
    source = video(tmp_path / "videos")
    identity = identify_media(source)
    assert identity.media_id == hashlib.sha256(b"same video bytes").hexdigest()
    moved = tmp_path / "moved" / "clip.mp4"
    moved.parent.mkdir()
    shutil.move(source, moved)
    assert identify_media(moved).media_id == identity.media_id
    record = json.loads(Path(os.environ["LUMI_MEDIA_DIGESTS"]).read_text(encoding="utf-8"))  # a test file, not data/
    assert record["files"][str(moved.resolve())]["sha256"] == identity.media_id


def test_an_old_path_based_record_asks_for_a_new_analysis(tmp_path):
    source = video(tmp_path / "videos")
    old_media_id = hashlib.sha256(json.dumps([str(source.resolve()), 16, source.stat().st_mtime_ns]).encode()).hexdigest()
    with pytest.raises(ValueError) as error:
        resolve_media(source, [tmp_path], old_media_id)
    assert str(error.value) == MEDIA_CHANGED and "다시 분석해 주세요" in MEDIA_CHANGED
    assert resolve_media(source, [tmp_path], identify_media(source).media_id).path == str(source.resolve())
