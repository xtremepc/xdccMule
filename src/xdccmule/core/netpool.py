"""One shared IRC connection per network, closed after a period without users."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Callable

from xdccmule.core.irc.connection import IrcConnection
from xdccmule.core.models import Network

log = logging.getLogger(__name__)

IDLE_CLOSE = 300.0
CONNECT_TIMEOUT = 30.0

EventCallback = Callable[[str, str, dict], None]


class NetworkPool:
    def __init__(self, nick_provider: Callable[[], str], on_event: EventCallback,
                 idle_close: float = IDLE_CLOSE, *, connect_timeout: float = CONNECT_TIMEOUT) -> None:
        self._nick_provider = nick_provider
        self._listeners: list[EventCallback] = [on_event]
        self._idle_close = idle_close
        self._connect_timeout = connect_timeout
        self._current: dict[str, IrcConnection] = {}      # key → newest connection (maybe dead)
        self._connecting: dict[str, asyncio.Task] = {}
        self._users: dict[str, int] = {}
        self._timers: dict[str, asyncio.Task] = {}
        self._closing: set[asyncio.Task] = set()

    @staticmethod
    def _key(name: str) -> str:
        return name.lower()

    def add_listener(self, cb: EventCallback) -> None:
        self._listeners.append(cb)

    def connection(self, network_name: str) -> IrcConnection | None:
        conn = self._current.get(self._key(network_name))
        return conn if conn is not None and conn.connected else None

    def connected_count(self) -> int:
        """Networks whose current connection is registered and open."""
        return sum(1 for conn in self._current.values() if conn.connected)

    # ------------------------------------------------------------------ connections
    async def get(self, network: Network) -> IrcConnection:
        key = self._key(network.name)
        conn = self._current.get(key)
        if conn is not None and conn.connected:
            return conn
        task = self._connecting.get(key)
        if task is None:
            task = asyncio.create_task(self._connect(network))
            self._connecting[key] = task
            task.add_done_callback(lambda t, k=key: self._connect_done(k, t))
        # shield: a caller giving up must not abort the connection others wait for
        return await asyncio.shield(task)

    def _connect_done(self, key: str, task: asyncio.Task) -> None:
        if self._connecting.get(key) is task:
            del self._connecting[key]
        if not task.cancelled():
            task.exception()                 # retrieved even if every waiter gave up

    async def _connect(self, network: Network) -> IrcConnection:
        key = self._key(network.name)
        conn: IrcConnection

        def on_event(kind: str, data: dict) -> None:
            if self._current.get(key) is conn:       # ignore stale connections
                self._emit(network.name, kind, data)

        conn = IrcConnection(network, self._nick_provider(), on_event)
        old = self._current.get(key)
        self._current[key] = conn
        if old is not None:
            self._close_in_background(old)
        await conn.connect(self._connect_timeout)
        if self._users.get(key, 0) <= 0:
            self._start_timer(key)
        return conn

    def _emit(self, name: str, kind: str, data: dict) -> None:
        for cb in list(self._listeners):
            try:
                cb(name, kind, data)
            except Exception:
                log.exception("network listener failed (%s %s)", name, kind)

    async def drop(self, network_name: str) -> None:
        """Close and forget the connection of a network (the next get() reconnects)."""
        key = self._key(network_name)
        conn = self._current.get(key)
        if conn is not None:
            await conn.close()

    def _close_in_background(self, conn: IrcConnection) -> None:
        task = asyncio.create_task(conn.close())
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    # ------------------------------------------------------------------ usage count
    def acquire(self, network_name: str) -> None:
        key = self._key(network_name)
        self._users[key] = self._users.get(key, 0) + 1
        timer = self._timers.pop(key, None)
        if timer is not None:
            timer.cancel()

    def release(self, network_name: str) -> None:
        key = self._key(network_name)
        count = self._users.get(key, 0) - 1
        if count > 0:
            self._users[key] = count
            return
        self._users.pop(key, None)
        self._start_timer(key)

    def _start_timer(self, key: str) -> None:
        old = self._timers.pop(key, None)
        if old is not None:
            old.cancel()
        if key in self._current:
            self._timers[key] = asyncio.create_task(self._close_later(key))

    async def _close_later(self, key: str) -> None:
        await asyncio.sleep(self._idle_close)
        if self._users.get(key, 0) > 0:
            return
        if self._timers.get(key) is asyncio.current_task():
            del self._timers[key]
        conn = self._current.get(key)
        if conn is not None:
            log.info("chiusura per inattività: %s", conn.network.name)
            await conn.close()

    async def close_all(self) -> None:
        tasks = list(self._timers.values()) + list(self._connecting.values())
        self._timers.clear()
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(BaseException):
                await t
        for conn in list(self._current.values()):
            await conn.close()
        if self._closing:
            await asyncio.gather(*self._closing, return_exceptions=True)
