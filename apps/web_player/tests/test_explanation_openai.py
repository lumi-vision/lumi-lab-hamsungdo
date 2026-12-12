"""V2.5 M7 (web side): OpenAI is the explanation pipeline's default backend, and the web only shows what it says.

The root MCP server makes every OpenAI request (scene description, skip subtitle, chat answer) and counts them
against one daily limit; the web never calls OpenAI itself. W05: without a key, over the limit or when OpenAI
fails, the LUMI analysis, correction, skip buttons and progress keep working, and the skip caption shows the
hazard types only. The privacy notice is worded by the MCP server from its own settings (`get_pipeline_capabilities`).
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from apps.web_player.backend import pipeline_adapter
from apps.web_player.backend.main import create_app
from test_pipeline_adapter import (  # noqa: F401  (environment is a fixture)
    PIPELINE_JOB, REASON, SCENE, SEGMENTS, FakeMcp, analyse, connect, environment, lumi_run, measurement_record,
    pipeline_record, segment_id, settled, wait,
)
from test_skip_scene import SKIP, TYPES_ONLY, analysed, skip_scene

# The root server's messages (server/hazard_subtitles/openai_client.py, lumi_pipeline/subtitles.py), as the
# web receives them. The web keeps its own `server` package, so it cannot import the root ones.
KEY_MISSING = "OpenAI API 키(OPENAI_API_KEY)를 루트 .env에 넣은 뒤 MCP 서버를 다시 시작하세요."
LIMIT_REACHED = "오늘의 OpenAI 요청 한도(2회)에 도달했습니다. 자동 재시도하지 않습니다."
NO_SCENE_SUBTITLE = "장면 설명 모델 호출이 실패해 건너뛰기 자막을 만들지 않았습니다(화면에는 위험 유형만 표시)."
NOTICE = ("장면 설명을 위해 위험 구간과 그 앞뒤 장면의 일부 프레임(축소 이미지)을 OpenAI로 보냅니다. "
          "영상 파일 전체는 보내지 않습니다.")


def config(client):
    response = client.get("/api/config")
    assert response.status_code == 200, response.text
    return response.json()


# --- W05: the explanation fails, the LUMI job does not -------------------------------------------------

def test_w05_missing_openai_key_fails_only_the_explanation(environment, tmp_path):
    fake = FakeMcp(("running", "failed"), error_message=KEY_MISSING)
    with analysed(environment, tmp_path, fake) as (client, done):
        assert skip_scene(client, done["id"]) == TYPES_ONLY
    assert (done["status"], done["result"]["danger_segments"]) == ("completed", SEGMENTS)
    assert done["stage"].startswith("원본 검사 완료")
    assert (done["pipeline_status"], done["pipeline_error"]) == ("failed", KEY_MISSING)
    phases = done["phases"]
    assert phases["playable"] is True and phases["lumi"]["state"] == "completed"
    assert phases["explanation"] == {"state": "failed", "percent": None, "stage": None, "error": KEY_MISSING}
    assert not (tmp_path / "results" / done["id"] / pipeline_adapter.RESULT_FILE).exists()


def test_w05_correction_keeps_running_when_the_explanation_fails(environment, tmp_path):
    fake = FakeMcp(("running", "failed"), error_message=KEY_MISSING)
    connect(environment, fake)
    lumi_run(environment)
    with TestClient(create_app(tmp_path)) as client:
        video = client.post("/api/videos", files={"file": ("clip.mp4", b"test-video", "video/mp4")}).json()
        job_id = client.post("/api/jobs", json={"kind": "analysis", "video_id": video["id"],
                                                "model_id": "lumi-partial-1-1", "analysis_mode": "verify"}).json()["id"]
        done = wait(client, job_id, settled)
    assert done["status"] == "completed" and done["analysis_mode"] == "verify"
    assert done["phases"]["lumi"]["state"] == "completed"
    assert done["phases"]["explanation"]["state"] == "failed"


def test_w05_limit_reached_mid_run_leaves_that_segment_with_hazard_types_only(environment, tmp_path):
    segments = [{"start": 1.0, "end": 2.0, "risk": "휘도 플래시"}, {"start": 3.0, "end": 4.0, "risk": "휘도 플래시"}]
    over = pipeline_record(3000, 4000, index=2, subtitle=False)
    over["errors"] = {"scene": LIMIT_REACHED, "subtitle": NO_SCENE_SUBTITLE}
    fake = FakeMcp(records={PIPELINE_JOB: [pipeline_record(1000, 2000), over]})
    with analysed(environment, tmp_path, fake, segments=segments) as (client, done):
        first = skip_scene(client, done["id"], {"view": "original", "start": 1.0, "end": 2.0})
        second = skip_scene(client, done["id"], {"view": "original", "start": 3.0, "end": 4.0})
    assert done["pipeline_status"] == "completed" and done["phases"]["explanation"]["state"] == "completed"
    assert first == {"status": "ready", "scene": SCENE, "reason": REASON, "low_info": False}
    assert second == TYPES_ONLY
    assert [item.get("segment_id") for item in done["result"]["danger_segments"]] == [segment_id(1), segment_id(2)]
    # The failure text stays in the pipeline record; the web result carries no caption for that segment.
    saved = done["result"]["danger_segments"][1]
    assert (saved["scene"], saved["reason"]) == ("", "")
    assert LIMIT_REACHED not in json.dumps(done["result"], ensure_ascii=False)


# --- privacy notice (spec 06 §2.4) ----------------------------------------------------------------------

def test_notice_is_the_mcp_servers_own_wording_and_is_cached(environment, tmp_path):
    fake = FakeMcp()
    fake.notice = NOTICE
    connect(environment, fake)
    with TestClient(create_app(tmp_path)) as client:
        assert config(client)["explanation_notice"] == NOTICE
        assert config(client)["explanation_notice"] == NOTICE
    assert fake.names() == ["get_pipeline_capabilities"]  # asked once, then cached


def test_no_notice_when_nothing_leaves_this_pc(environment, tmp_path):
    with TestClient(create_app(tmp_path / "unconnected")) as client:  # LUMI_PIPELINE_MCP_URL is not set
        assert config(client)["explanation_notice"] is None

    environment.setenv("LUMI_PIPELINE_MCP_URL", "http://192.168.0.10:8000/mcp")  # refused, never called
    with TestClient(create_app(tmp_path / "off-pc")) as client:
        assert config(client)["explanation_notice"] is None

    fake = FakeMcp()  # a local backend (fake, qwen_llama): the server words no notice
    connect(environment, fake)
    with TestClient(create_app(tmp_path / "local")) as client:
        assert config(client)["explanation_notice"] is None
    assert fake.names() == ["get_pipeline_capabilities"]


def test_unreachable_or_odd_server_gives_the_cautious_fallback(environment, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_adapter, "NOTICE_SECONDS", 0.2)
    down = FakeMcp()
    down.down = True
    silent = FakeMcp()
    silent.silent = True
    odd = FakeMcp()
    odd.notice = 123
    blank = FakeMcp()
    blank.notice = "   "
    for name, fake in (("down", down), ("silent", silent), ("odd", odd), ("blank", blank)):
        connect(environment, fake)
        with TestClient(create_app(tmp_path / name)) as client:
            notice = config(client)["explanation_notice"]
        assert notice == pipeline_adapter.NOTICE_FALLBACK, name
    assert "OpenAI" in pipeline_adapter.NOTICE_FALLBACK and "될 수 있어요" in pipeline_adapter.NOTICE_FALLBACK


def test_fallback_is_retried_after_a_short_while(environment, tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(pipeline_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    fake = FakeMcp()
    fake.down = True
    connect(environment, fake)
    link = pipeline_adapter.PipelineLink(store=None)
    assert asyncio.run(link.explanation_notice()) == pipeline_adapter.NOTICE_FALLBACK
    fake.down, fake.notice = False, NOTICE
    assert asyncio.run(link.explanation_notice()) == pipeline_adapter.NOTICE_FALLBACK  # still within the retry wait
    clock[0] += pipeline_adapter.NOTICE_RETRY_SECONDS
    assert asyncio.run(link.explanation_notice()) == NOTICE
    clock[0] += pipeline_adapter.NOTICE_CACHE_SECONDS - 1
    fake.notice = None
    assert asyncio.run(link.explanation_notice()) == NOTICE  # the server's answer is kept for a while
    assert fake.names() == ["get_pipeline_capabilities"] * 2


def test_overlong_notice_is_cut(environment, tmp_path):
    fake = FakeMcp()
    fake.notice = "가" * 2000
    connect(environment, fake)
    link = pipeline_adapter.PipelineLink(store=None)
    assert asyncio.run(link.explanation_notice()) == "가" * pipeline_adapter.NOTICE_MAX_LENGTH


def test_web_env_example_keeps_openai_keys_in_the_root_env():
    text = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    assignments = {line.split("=", 1)[0] for line in text.splitlines() if "=" in line and not line.startswith("#")}
    assert not assignments & {"OPENAI_API_KEY", "LUMI_OPENAI_ENV_FILE", "LUMI_OPENAI_MODEL",
                              "LUMI_HAZARD_CHAT_DAILY_REQUESTS"}
    assert "루트 .env" in text
