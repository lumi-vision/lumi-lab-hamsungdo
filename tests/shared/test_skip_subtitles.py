"""게이트형 파이프라인 건너뛰기 자막: 결과 해석(shared.skip_subtitles)과 MCP 클라이언트(shared.mcp_client).

삭제된 PySide6 플레이어 화면·작업 스레드 테스트(NetworkWorker·PlayerWindow)는 옮기지 않았다.
"""

import pytest

from core.explanation.subtitles import MISSING_SCENE_LINE
from shared.mcp_client import MCPClient, MCPToolError
from shared.skip_subtitles import MISSING_LINE, SkipTimeline, parse_pipeline_result
from shared.config import Settings
from shared.media_identity import identify_media
from shared.schemas import CancelAnalysisResponse, CapabilitiesResponse, JobStatusResponse, StartAnalysisResponse

MEDIA = "a" * 64


def record(start, end, hazard, *, scene="무대 위에서 가수가 노래함", reason="밝기가 빠르게 바뀌어 건너뛰었어요.",
           uncertain=False, subtitle=True):
    return {
        "segment": {"segment_id": f"{MEDIA[:12]}-s001", "start_ms": start, "end_ms": end, "hazard_type": hazard},
        "gate": {"uncertain": uncertain, "reasons": ["SCORE_MARGIN"] if uncertain else []},
        "subtitle": {"scene_line": scene, "reason_line": reason, "warning_line": "가수"} if subtitle else None,
    }


def payload(media_id=MEDIA):
    return {"media_id": media_id, "segments": [
        record(1000, 2000, "휘도 플래시"),
        record(1000, 2000, "교집합"),                                    # 같은 문장은 한 번만 표시
        record(2500, 3000, "정적 공간 패턴", scene="줄무늬 옷을 입은 사람", reason="반복 무늬가 있어 건너뛰었어요.",
               uncertain=True),
        record(4000, 4500, "적색 플래시", subtitle=False),
    ]}


def test_missing_line_matches_pipeline_wording():
    assert MISSING_LINE == MISSING_SCENE_LINE


def test_timeline_shows_server_lines_in_half_open_intervals():
    result = parse_pipeline_result(payload())
    assert len(result.cues) == 4 and result.uncertain_count == 1
    timeline = SkipTimeline()
    timeline.load(result)
    expected = {
        999: "", 1000: "무대 위에서 가수가 노래함\n밝기가 빠르게 바뀌어 건너뛰었어요.", 1999: "무대 위에서 가수가 노래함\n밝기가 빠르게 바뀌어 건너뛰었어요.",
        2000: "", 2500: "줄무늬 옷을 입은 사람\n반복 무늬가 있어 건너뛰었어요.", 3000: "",
        4000: f"[적색 플래시] {MISSING_LINE}",                            # 실패는 지어내지 않고 그대로 알린다
    }
    for position, text in expected.items():
        assert timeline.text_at(position, MEDIA) == text, position
    assert timeline.text_at(1500, "b" * 64) == ""
    timeline.clear()
    assert timeline.text_at(1500, MEDIA) == ""


@pytest.mark.parametrize("broken", [
    None, {"media_id": MEDIA}, {"media_id": "", "segments": []},
    {"media_id": MEDIA, "segments": [record(2000, 2000, "휘도 플래시")]},
    {"media_id": MEDIA, "segments": [record(1.5, 2000, "휘도 플래시")]},
    {"media_id": MEDIA, "segments": [record(1000, 2000, "휘도 플래시", scene="  ")]},
    {"media_id": MEDIA, "segments": [record(1000, 2000, "휘도 플래시")] * 101},
])
def test_parse_rejects_malformed_results(broken):
    with pytest.raises((ValueError, KeyError, TypeError, AttributeError)):
        parse_pipeline_result(broken)


@pytest.mark.asyncio
async def test_client_uses_only_pipeline_tools(monkeypatch):
    client = MCPClient("http://127.0.0.1:8000/mcp")
    calls = []

    async def call(name, arguments):
        calls.append((name, arguments))
        if name == "get_pipeline_result":
            return payload()
        if name == "cancel_pipeline_analysis":
            return {"job_id": "job", "media_id": MEDIA, "status": "cancelled", "stage": "cancelled", "progress": 0,
                    "error_message": None, "cancelled": True}
        return {"job_id": "job", "media_id": MEDIA, "status": "queued", "cached": False}

    monkeypatch.setattr(client, "_call", call)
    assert (await client.start_pipeline_analysis("video.mp4")).status == "queued"
    assert len((await client.get_pipeline_result("job")).cues) == 4
    assert (await client.cancel_pipeline_analysis("job")).cancelled is True
    assert [name for name, _ in calls] == ["start_pipeline_analysis", "get_pipeline_result", "cancel_pipeline_analysis"]
    assert calls[1][1] == {"job_id": "job", "format": "json"}

    async def broken(name, arguments):
        return {"media_id": MEDIA, "segments": [{"segment": {}}]}

    monkeypatch.setattr(client, "_call", broken)
    with pytest.raises(MCPToolError, match="건너뛰기 자막"):
        await client.get_pipeline_result("job")
