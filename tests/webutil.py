"""Helpers for the web server tests: a real Engine on temp folders behind a test client."""
from __future__ import annotations

import itertools

from aiohttp.test_utils import TestServer

from xdccmule.core.engine import Engine
from xdccmule.core.models import Channel, Network
from xdccmule.web.auth import hash_password
from xdccmule.web.server import create_app

ORIGIN_EVIL = "http://sito-cattivo.example"
_seq = itertools.count()


def origin_of(client) -> str:
    return f"http://{client.host}:{client.port}"


def small_archive() -> list[Network]:
    return [Network("Rete", "irc.rete.example", channels=[
        Channel("#film", "http://liste.example/film", "Film", False),
        Channel("#serie", "http://liste.example/serie", "Serie", False)])]


class WebFactory:
    def __init__(self, aiohttp_client, tmp_path) -> None:
        self._client = aiohttp_client
        self._tmp = tmp_path
        self.engines: list[Engine] = []

    async def __call__(self, *, require: bool = True, password: str | None = None,
                       search_fn=None, news_fn=None, networks=None, tick: float = 0.05,
                       engine: Engine | None = None, **app_kw):
        n = next(_seq)
        if engine is None:
            engine = Engine(self._tmp / f"dati{n}", self._tmp / f"scaricati{n}",
                            search_fn=search_fn, news_fn=news_fn)
            engine.archive.save(small_archive() if networks is None else networks)
        engine.settings.web_require_password = require
        engine.settings.web_password_hash = hash_password(password) if password else ""
        engine.save_settings()
        self.engines.append(engine)
        app = create_app(engine, tick_interval=tick, **app_kw)
        server = TestServer(app)
        return await self._wrap(server, engine)

    async def _wrap(self, server, engine):
        client = await self._client(server)
        client.engine = engine

        async def login(password: str) -> None:
            r = await client.post("/api/auth/login", json={"password": password})
            assert r.status == 200, await r.text()

        async def another():
            return await self._wrap(server, engine)      # same server, its own cookies
        client.login = login
        client.another = another
        return client

    async def close(self) -> None:
        for e in self.engines:
            await e.stop()
