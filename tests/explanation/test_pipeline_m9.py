"""V2.5 M9 선택 백엔드(명세 07 M9 "선택 백엔드 테스트"): 대사 추출(faster-whisper)과 로컬 Qwen VLM(qwen_llama).

실제 모델을 내려받거나 실행하지 않는다.
- 대사: 가짜 `faster_whisper` 모듈(같은 WhisperModel.transcribe 모양)을 이 프로세스와 별도 전사 환경(LUMI_STT_PYTHON)에서 쓴다.
- Qwen: 가짜 llama.cpp 서버 응답(httpx MockTransport)과 가짜 프로세스 실행으로 확인한다.
"""
import asyncio
import base64
import json
import subprocess
import sys
import textwrap
import wave

import httpx2 as httpx
import pytest

from core.explanation.config import load_config
from core.explanation.contracts import DetectedSegment, ModelInfo
from core.explanation.orchestrator import privacy_notice
from core.explanation.tools import EvidenceError, stt_worker
from core.explanation.tools import transcript as transcript_module
from core.explanation.tools.transcript import get_transcript
from core.explanation.vlm import qwen_llama_backend
from core.explanation.vlm.base import SCENE_SYSTEM_PROMPT, SUBTITLE_SYSTEM_PROMPT, SceneDescriber, VlmError, create_describer
from core.explanation.vlm.qwen_llama_backend import QwenLlamaSceneDescriber
from shared.media import resolve_ffmpeg

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FAKE_WHISPER = textwrap.dedent('''
    """테스트용 가짜 faster_whisper: 받은 WAV의 형식을 확인하고 정해진 대사를 돌려준다."""
    import wave
    from types import SimpleNamespace


    class WhisperModel:
        def __init__(self, name, device, compute_type):
            self.settings = (name, device, compute_type)

        def transcribe(self, path, language=None, **options):
            with wave.open(path) as audio:
                assert audio.getframerate() == 16000 and audio.getnchannels() == 1
                duration = audio.getnframes() / audio.getframerate()
            segments = [SimpleNamespace(start=0.0, end=min(0.8, duration), text=" 조심해, 불이 켜진다! "),
                        SimpleNamespace(start=0.8, end=duration, text="  "),
                        SimpleNamespace(start=0.9, end=duration + 1, text=f"[{language}] 끝 {duration:.1f}")]
            return iter(segments), SimpleNamespace(duration=duration)
''')


def segment(start, end):
    return DetectedSegment(segment_id="0123456789ab-s001", start_ms=start, end_ms=end,
                           hazard_type="휘도 플래시", source="vendor", model=ModelInfo(name="lumi-1.1", version="v"),
                           model_extra={})


def make_clip(folder, name, *, audio):
    path = folder / name
    command = [resolve_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=25:d=3"]
    if audio:
        command += ["-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest", "-c:a", "aac"]
    command += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=60,
                   creationflags=NO_WINDOW)
    return path


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("m9 클립")
    return make_clip(folder, "대사 있음.mp4", audio=True), make_clip(folder, "소리 없음.mp4", audio=False)


@pytest.fixture
def fake_whisper(tmp_path, monkeypatch):
    folder = tmp_path / "fake_stt"
    folder.mkdir()
    (folder / "faster_whisper.py").write_text(FAKE_WHISPER, encoding="utf-8")
    monkeypatch.syspath_prepend(str(folder))
    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)
    monkeypatch.delenv("LUMI_STT_PYTHON", raising=False)
    monkeypatch.setenv("LUMI_STT_LANGUAGE", "ko")
    stt_worker.load_model.cache_clear()
    yield folder
    stt_worker.load_model.cache_clear()
    sys.modules.pop("faster_whisper", None)


# --- 대사 추출 ------------------------------------------------------------------------------------------------

async def test_transcript_stays_off_by_default():
    assert load_config().evidence.transcript is False
    assert await get_transcript("없는 영상.mp4", segment(0, 1000), False) is None


async def test_transcript_cuts_only_the_segment_audio_and_joins_speech(clips, fake_whisper):
    with_audio, _ = clips
    text = await get_transcript(with_audio, segment(500, 2500), True)
    # 빈 대사는 빼고, 공백을 정리하고, 구간 길이(2초)만큼만 잘라 인식했다.
    assert text == "조심해, 불이 켜진다! [ko] 끝 2.0"
    assert stt_worker.load_model.cache_info().currsize == 1


async def test_video_without_audio_has_no_transcript(clips, fake_whisper, monkeypatch):
    _, silent = clips
    called = []
    monkeypatch.setattr(stt_worker, "recognize", lambda *args: called.append(args) or [])
    assert await get_transcript(silent, segment(0, 1000), True) is None and called == []


async def test_transcript_runs_in_a_separate_stt_environment(clips, fake_whisper, monkeypatch):
    with_audio, _ = clips
    monkeypatch.setenv("LUMI_STT_PYTHON", sys.executable)
    monkeypatch.setenv("PYTHONPATH", str(fake_whisper))       # 전사 환경에만 있는 faster_whisper
    monkeypatch.setattr(stt_worker, "recognize", lambda *args: pytest.fail("이 프로세스에서 인식했습니다."))
    assert await get_transcript(with_audio, segment(0, 1000), True) == "조심해, 불이 켜진다! [ko] 끝 1.0"


async def test_missing_whisper_is_a_recorded_failure_not_an_invented_line(clips, monkeypatch):
    with_audio, _ = clips
    monkeypatch.delenv("LUMI_STT_PYTHON", raising=False)
    monkeypatch.setitem(sys.modules, "faster_whisper", None)    # 설치되지 않음
    stt_worker.load_model.cache_clear()
    with pytest.raises(EvidenceError, match="faster-whisper"):
        await get_transcript(with_audio, segment(0, 1000), True)
    monkeypatch.setenv("LUMI_STT_PYTHON", str(clips[0].parent / "없는 python.exe"))
    with pytest.raises(EvidenceError, match="LUMI_STT_PYTHON"):
        await get_transcript(with_audio, segment(0, 1000), True)
    assert transcript_module.MAX_CHARS == 500


# --- 로컬 Qwen VLM (qwen_llama) ---------------------------------------------------------------------------

class FakeLlama:
    """llama.cpp 서버의 OpenAI 호환 응답을 흉내 낸다. 받은 요청을 남긴다."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        body = json.loads(request.content)
        self.requests.append((request, body))
        return httpx.Response(200, json={"choices": [{"message": {"content": self.replies.pop(0)}}]})


def describer_with(replies, monkeypatch):
    fake = FakeLlama(replies)
    monkeypatch.setenv("LUMI_SCENE_URL", "http://127.0.0.1:8099")
    config = load_config().vlm.model_copy(update={"backend": "qwen_llama"})
    return create_describer(config, transport=httpx.MockTransport(fake)), fake


async def test_qwen_llama_backend_follows_the_scene_describer_contract(monkeypatch):
    describer, fake = describer_with([
        json.dumps({"text": "무대 위 조명이 번쩍이는 장면", "low_info": False}),
        "복도를 걷는 사람",
        json.dumps({"scene_line": "앞 장면의 가수가 조명 아래에서 노래함"}),
    ], monkeypatch)
    assert isinstance(describer, QwenLlamaSceneDescriber) and isinstance(describer, SceneDescriber)
    assert describer.backend == "qwen_llama"
    scene = await describer.describe_scene([b"jpeg-1", b"jpeg-2"], {"hazard_type": "휘도 플래시"})
    assert scene.text == "무대 위 조명이 번쩍이는 장면" and scene.low_info is False
    assert await describer.caption(b"jpeg-3") == "복도를 걷는 사람"
    lines = await describer.write_lines({"scene": "무대"})
    assert lines.scene_line == "앞 장면의 가수가 조명 아래에서 노래함"
    (request, body), (_, caption_body), (_, lines_body) = fake.requests
    assert request.url.host == "127.0.0.1" and request.url.path == "/v1/chat/completions"
    assert body["messages"][0] == {"role": "system", "content": SCENE_SYSTEM_PROMPT}
    images = [part["image_url"]["url"] for part in body["messages"][1]["content"] if part["type"] == "image_url"]
    assert images == ["data:image/jpeg;base64," + base64.b64encode(item).decode() for item in (b"jpeg-1", b"jpeg-2")]
    assert body["response_format"] == {"type": "json_object"} and "response_format" not in caption_body
    assert lines_body["messages"][0]["content"] == SUBTITLE_SYSTEM_PROMPT
    assert [part["type"] for part in lines_body["messages"][1]["content"]] == ["text"]   # 자막 문장은 텍스트만
    # 로컬 모델이라 외부 전송 안내가 없다.
    assert privacy_notice(load_config().model_copy(
        update={"vlm": load_config().vlm.model_copy(update={"backend": "qwen_llama"})})) is None


async def test_qwen_llama_malformed_replies_fail_instead_of_being_fixed(monkeypatch):
    describer, _ = describer_with(["설명입니다", json.dumps({"text": "장면", "low_info": False, "risk": "높음"}),
                                   "이 캡션은 서른 글자를 훨씬 넘어가는 아주 길고 자세한 장면 설명 문장입니다"], monkeypatch)
    with pytest.raises(VlmError, match="JSON"):
        await describer.describe_scene([b"x"], {})
    with pytest.raises(VlmError, match="형식"):
        await describer.describe_scene([b"x"], {})
    with pytest.raises(VlmError, match="1~30자"):
        await describer.caption(b"x")
    with pytest.raises(VlmError, match="키프레임"):
        await describer.describe_scene([], {})


def test_qwen_llama_configuration_is_checked(monkeypatch, tmp_path):
    config = load_config().vlm.model_copy(update={"backend": "qwen_llama"})
    for name in ("LUMI_SCENE_URL", *qwen_llama_backend.PATH_ENV):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(VlmError, match="LUMI_SCENE_SERVER"):
        create_describer(config)
    monkeypatch.setenv("LUMI_SCENE_URL", "http://example.com:8080")
    with pytest.raises(VlmError, match="루프백"):
        create_describer(config)
    monkeypatch.delenv("LUMI_SCENE_URL")
    for name in qwen_llama_backend.PATH_ENV:
        (tmp_path / name).write_bytes(b"x")
        monkeypatch.setenv(name, str(tmp_path / name))
    describer = create_describer(config)
    assert describer.paths is not None and describer.model == "LUMI_SCENE_MODEL"


async def test_qwen_llama_starts_a_loopback_llama_server_with_a_one_time_key(monkeypatch, tmp_path):
    for name in qwen_llama_backend.PATH_ENV:
        (tmp_path / name).write_bytes(b"x")
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.delenv("LUMI_SCENE_URL", raising=False)
    started = []

    class FakeProcess:
        returncode = None

        def kill(self):
            self.returncode = -9

        async def wait(self):
            return self.returncode

    async def fake_exec(*args, **kwargs):
        started.append(args)
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    fake = FakeLlama([json.dumps({"text": "장면", "low_info": True}), json.dumps({"text": "장면", "low_info": True})])
    describer = QwenLlamaSceneDescriber.from_env(transport=httpx.MockTransport(fake))
    await describer.describe_scene([b"x"], {})
    await describer.describe_scene([b"x"], {})
    [args] = started                                                   # 서버는 한 번만 띄운다
    options = dict(zip(args[1::2], args[2::2]))
    assert options["--host"] == "127.0.0.1" and options["--alias"] == "lumi-scene" and len(options["--api-key"]) >= 24
    request = fake.requests[0][0]
    assert request.url.port == int(options["--port"])
    assert request.headers["Authorization"] == f"Bearer {options['--api-key']}"
    await describer.close()
    assert describer.process.returncode == -9
