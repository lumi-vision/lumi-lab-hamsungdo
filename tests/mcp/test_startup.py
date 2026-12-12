"""Duplicate startup never recovers another server's live jobs."""

import socket

import pytest

from apps.mcp_server.startup import already_running
from shared.config import Settings
from shared.schemas import CapabilitiesResponse


@pytest.mark.asyncio
async def test_free_port_does_not_require_an_mcp_server():
    with socket.socket() as port_picker:
        port_picker.bind(("127.0.0.1", 0))
        port = port_picker.getsockname()[1]
    assert not await already_running(Settings(port=port))


@pytest.mark.asyncio
async def test_unrelated_listener_is_reported_without_stopping_it():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        port = listener.getsockname()[1]
        with pytest.raises(ValueError, match="다른 프로그램"):
            await already_running(Settings(port=port), timeout=0.2)
        assert listener.getsockname()[1] == port


def test_main_with_existing_server_never_opens_job_stores(monkeypatch, capsys):
    import apps.mcp_server.main as main_module
    import apps.mcp_server.startup as startup

    async def found(settings):
        return True

    monkeypatch.setattr(startup, "already_running", found)
    monkeypatch.setattr(main_module.Settings, "from_env", lambda: Settings())

    def forbidden_create(*args, **kwargs):
        pytest.fail("A second process must not initialize or recover live job stores")

    monkeypatch.setattr(main_module, "create_server", forbidden_create)
    main_module.main()
    assert "이미 실행 중" in capsys.readouterr().out
