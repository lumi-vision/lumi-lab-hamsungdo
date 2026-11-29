"""In-memory caption lookup on the original media's millisecond time axis."""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable

from shared.schemas import CaptionSegment


class CaptionTimeline:
    def __init__(self) -> None:
        self.media_id: str | None = None
        self.segments: list[CaptionSegment] = []
        self._starts: list[int] = []

    def clear(self) -> None:
        self.media_id = None
        self.segments = []
        self._starts = []

    def load(self, media_id: str, segments: Iterable[CaptionSegment]) -> None:
        self.media_id = media_id
        self.segments = sorted(segments, key=lambda segment: segment.start_ms)
        self._starts = [segment.start_ms for segment in self.segments]

    def caption_at(self, position_ms: int, media_id: str | None) -> str:
        if not media_id or media_id != self.media_id or position_ms < 0:
            return ""
        index = bisect_right(self._starts, position_ms) - 1
        # The shared contract rejects overlaps. Binary lookup keeps playback
        # inexpensive even for a long media file with many captions.
        if index >= 0 and position_ms < self.segments[index].end_ms:
            return self.segments[index].text
        return ""


def format_time(milliseconds: int) -> str:
    seconds = max(0, milliseconds) // 1000
    hours, remaining = divmod(seconds, 3600)
    minutes, seconds = divmod(remaining, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"
