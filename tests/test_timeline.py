from player.timeline import CaptionTimeline, format_time
from shared.schemas import CaptionSegment


def test_caption_selection_boundaries_seek_gaps_and_media_identity():
    timeline = CaptionTimeline()
    timeline.load("video-a", [
        CaptionSegment(start_ms=2000, end_ms=3000, text="second"),
        CaptionSegment(start_ms=0, end_ms=1000, text="first"),
    ])
    assert timeline.caption_at(0, "video-a") == "first"
    assert timeline.caption_at(999, "video-a") == "first"
    assert timeline.caption_at(1000, "video-a") == ""
    assert timeline.caption_at(2000, "video-a") == "second"
    assert timeline.caption_at(3000, "video-a") == ""
    assert timeline.caption_at(10, "video-a") == "first"  # backwards seek
    assert timeline.caption_at(10, "video-b") == ""
    assert timeline.caption_at(10, None) == ""
    assert timeline.caption_at(-1, "video-a") == ""
    timeline.clear()
    assert timeline.caption_at(10, "video-a") == ""


def test_time_format_uses_milliseconds_and_supports_long_videos():
    assert format_time(999) == "00:00:00"
    assert format_time(3_661_999) == "01:01:01"
    assert format_time(-100) == "00:00:00"
