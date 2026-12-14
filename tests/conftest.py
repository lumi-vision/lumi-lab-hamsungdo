"""루트 테스트(tests/, 루트 환경 lumi-venv) 공용 설정.

- 실행 중 데이터(영상 식별값 기록, 엔진 결과 캐시·작업 잠금)는 테스트용 임시 폴더에 둔다. 저장소 data/를 건드리지 않는다.
- 테스트는 실제 OpenAI를 부르지 않는다(V2.5 M7). 키 관련 환경변수를 지우고, 가짜 전송 계층을 넘기지 않은
  OpenAI 요청은 네트워크로 나가기 전에 막는다.
- 선택 테스트 표시(marker)와 켜는 법은 tests/README.md에 있다.
"""

import os

import pytest


@pytest.fixture(scope="session")
def approved_seed():
    from knowledge.graph.build import load_snapshot, load_sources
    from knowledge.graph.migration import p1_seed
    return p1_seed(load_snapshot(), load_sources())


@pytest.fixture(scope="session", autouse=True)
def offline_knowledge(request):
    """No driver by default, including on workstations with a production .env."""
    from functools import lru_cache
    from knowledge.graph import graph

    @lru_cache(maxsize=1)
    def memory():
        return graph.MemoryGraph(request.getfixturevalue("approved_seed"))

    with pytest.MonkeyPatch.context() as patch:
        original = graph._load
        patch.setattr(graph, "_load", memory)
        yield original


@pytest.fixture
def runtime_loader(offline_knowledge, monkeypatch):
    """Exercise the real factory only with explicit fake settings/drivers."""
    from knowledge.graph import graph
    monkeypatch.setattr(graph, "_load", offline_knowledge)
    offline_knowledge.cache_clear()
    yield
    offline_knowledge.cache_clear()


@pytest.fixture(autouse=True, scope="session")
def media_digest_record(tmp_path_factory):
    """영상 식별값(내용 sha256) 기록을 테스트용 임시 파일에 쓴다. 저장소 data/에 남기지 않는다(백로그 15)."""
    os.environ["LUMI_MEDIA_DIGESTS"] = str(tmp_path_factory.mktemp("media") / "media-digests.json")


@pytest.fixture(autouse=True, scope="session")
def engine_cache_folder(tmp_path_factory):
    """루미 엔진 결과 캐시·엔진 작업 잠금을 임시 폴더에 둔다. 웹 데이터 폴더(data/web_player)를 건드리지 않는다(P3)."""
    os.environ["LUMI_ENGINE_CACHE_DIR"] = str(tmp_path_factory.mktemp("engine-cache"))


OPENAI_ENV = ("OPENAI_API_KEY", "LUMI_OPENAI_ENV_FILE", "LUMI_OPENAI_MODEL", "LUMI_HAZARD_CHAT_DAILY_REQUESTS")


@pytest.fixture(autouse=True)
def no_real_openai():
    """공용 `monkeypatch` 픽스처를 쓰지 않고 따로 되돌린다.

    autouse 픽스처가 `monkeypatch`를 요청하면 그것이 모든 픽스처보다 먼저 만들어져 가장 늦게 되돌려진다.
    그러면 테스트가 바꿔 둔 값이 다른 픽스처의 정리 단계까지 남는다.
    """
    import httpx2 as httpx

    from core.explanation.hazard_subtitles import openai_client

    class BlockedOpenAI(httpx.AsyncBaseTransport):
        """가짜 응답을 주지 않은 OpenAI 요청은 테스트 실패로 멈춘다."""

        async def handle_async_request(self, request):
            raise AssertionError(f"테스트에서 실제 OpenAI 요청이 나갈 뻔했습니다: {request.url}")

    with pytest.MonkeyPatch.context() as patch:
        for name in OPENAI_ENV:
            patch.delenv(name, raising=False)
        patch.setattr(openai_client, "TRANSPORT_OVERRIDE", BlockedOpenAI())
        yield
