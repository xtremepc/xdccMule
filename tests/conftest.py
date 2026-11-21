import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from fakes import FakeIrcServer


@pytest.fixture
async def fake_server():
    server = FakeIrcServer()
    await server.start()
    yield server
    await server.wait_stopped()


@pytest.fixture(autouse=True)
def allow_loopback_dcc(monkeypatch):
    """The fake bots live on 127.0.0.1: the real app refuses loopback DCC offers."""
    import xdccmule.core.dcc as dcc
    monkeypatch.setattr(dcc, "ALLOW_LOOPBACK", True)
