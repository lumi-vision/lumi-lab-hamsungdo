import os

import pytest
from pydantic import ValidationError

from shared.media_identity import identify_media
from shared.schemas import AnalysisOptions, AnalysisResult, CaptionSegment, MediaMetadata


@pytest.mark.parametrize("start,end", [(-1, 10), (0, 0), (10, 10), (20, 10)])
def test_invalid_caption_ranges(start, end):
    with pytest.raises(ValidationError):
        CaptionSegment(start_ms=start, end_ms=end, text="test")


def test_result_sorts_and_validates_timeline():
    result = AnalysisResult(
        media_id="a", model_version="mock-v1",
        metadata=MediaMetadata(duration_ms=10000, width=160, height=90, fps=25),
        results=[CaptionSegment(start_ms=5000, end_ms=10000, text="b"),
                 CaptionSegment(start_ms=0, end_ms=5000, text="a")],
    )
    assert result.results[0].text == "a"
    assert AnalysisResult.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError, match="Overlapping"):
        AnalysisResult(**{**result.model_dump(), "results": [
            {"start_ms": 0, "end_ms": 6000, "text": "a"},
            {"start_ms": 5000, "end_ms": 9000, "text": "b"}]})


def test_cache_identity_changes_on_replacement(tmp_path):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"first")
    first = identify_media(path)
    assert identify_media(path) == first
    path.write_bytes(b"replacement")
    assert identify_media(path).media_id != first.media_id
    identity = identify_media(path)
    # Backlog 15: the id is the content's sha256, so touching the file keeps it (the identity's mtime still moves).
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 1000000))
    touched = identify_media(path)
    assert touched.media_id == identity.media_id and touched != identity


def test_unknown_analysis_options_are_rejected():
    with pytest.raises(ValidationError):
        AnalysisOptions(fake_ai=True)
