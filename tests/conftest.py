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


@pytest.fixture(autouse=True)
def no_real_news(monkeypatch):
    """No test may reach xdccmule.org: the bridge looks fetch_news up at call time."""
    import xdccmule.core.news as news
    import xdccmule.ui.bridge as bridge

    async def fake(url, client=None, timeout=10.0):
        return news.News()
    monkeypatch.setattr(news, "fetch_news", fake)
    monkeypatch.setattr(bridge._news, "fetch_news", fake)


@pytest.fixture
async def web(aiohttp_client, tmp_path):
    """Factory of web test clients over a real Engine (temp folders, never started)."""
    from webutil import WebFactory
    factory = WebFactory(aiohttp_client, tmp_path)
    yield factory
    await factory.close()
