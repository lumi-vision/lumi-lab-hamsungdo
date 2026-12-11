"""모든 테스트 공용 설정.

PySide6 창을 화면에 띄우지 않도록 Qt를 offscreen 플랫폼으로 고정한다. pytest는 테스트 모듈보다 이 파일을
먼저 읽으므로, 어떤 테스트 파일을 단독으로 실행해도 QApplication이 만들어지기 전에 적용된다.
(이미 QT_QPA_PLATFORM을 지정한 환경이면 그 값을 존중한다.)

테스트는 실제 OpenAI를 부르지 않는다(V2.5 M7). 키 관련 환경변수를 지우고, 가짜 전송 계층을 넘기지 않은
OpenAI 요청은 네트워크로 나가기 전에 막는다.
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

@pytest.fixture(autouse=True, scope="session")
def media_digest_record(tmp_path_factory):
    """영상 식별값(내용 sha256) 기록을 테스트용 임시 파일에 쓴다. 저장소 data/에 남기지 않는다(백로그 15)."""
    os.environ["LUMI_MEDIA_DIGESTS"] = str(tmp_path_factory.mktemp("media") / "media-digests.json")


@pytest.fixture(autouse=True, scope="session")
def engine_cache_folder(tmp_path_factory):
    """루미 엔진 결과 캐시·엔진 작업 잠금을 임시 폴더에 둔다. 웹 데이터 폴더(web_player/data)를 건드리지 않는다(P3)."""
    os.environ["LUMI_ENGINE_CACHE_DIR"] = str(tmp_path_factory.mktemp("engine-cache"))


OPENAI_ENV = ("OPENAI_API_KEY", "LUMI_OPENAI_ENV_FILE", "LUMI_OPENAI_MODEL", "LUMI_HAZARD_CHAT_DAILY_REQUESTS")


@pytest.fixture(autouse=True)
def no_real_openai():
    """공용 `monkeypatch` 픽스처를 쓰지 않고 따로 되돌린다.

    autouse 픽스처가 `monkeypatch`를 요청하면 그것이 모든 픽스처보다 먼저 만들어져 가장 늦게 되돌려진다.
    그러면 테스트가 바꿔 둔 값(예: 플레이어 창의 `worker.submit`)이 창을 닫는 정리 단계까지 남아 정리가 멈춘다.
    """
    import httpx2 as httpx

    from server.hazard_subtitles import openai_client

    class BlockedOpenAI(httpx.AsyncBaseTransport):
        """가짜 응답을 주지 않은 OpenAI 요청은 테스트 실패로 멈춘다."""

        async def handle_async_request(self, request):
            raise AssertionError(f"테스트에서 실제 OpenAI 요청이 나갈 뻔했습니다: {request.url}")

    with pytest.MonkeyPatch.context() as patch:
        for name in OPENAI_ENV:
            patch.delenv(name, raising=False)
        patch.setattr(openai_client, "TRANSPORT_OVERRIDE", BlockedOpenAI())
        yield
