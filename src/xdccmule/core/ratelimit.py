"""Token-bucket rate limiter shared by all DCC transfers."""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

MAX_SLEEP = 0.1     # wait in short slices so a changed rate applies right away


class RateLimiter:
    """``get_rate()`` returns bytes/s (0 = unlimited) and is read on every call.

    The bucket holds at most one second of bandwidth (the burst). A block larger
    than the tokens available drives the bucket negative: the caller waits until the
    debt is paid back, so all callers together never exceed rate × time + burst.
    """

    def __init__(self, get_rate: Callable[[], int], *,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._get_rate = get_rate
        self._clock = clock
        self._sleep = sleep
        self._tokens: float | None = None     # None: bucket full on the next limited call
        self._last = 0.0

    def _rate(self) -> float:
        try:
            rate = float(self._get_rate())
        except Exception:
            return 0.0
        return rate if rate > 0 else 0.0

    def _refill(self, rate: float) -> None:
        now = self._clock()
        if self._tokens is None:
            self._tokens = rate
        else:
            self._tokens = min(rate, self._tokens + (now - self._last) * rate)
        self._last = now

    async def consume(self, n: int) -> None:
        if n <= 0:
            return
        rate = self._rate()
        if not rate:
            self._tokens = None
            return
        self._refill(rate)
        self._tokens -= n
        while True:
            rate = self._rate()
            if not rate:
                self._tokens = None           # limit removed: forget the debt
                return
            self._refill(rate)
            if self._tokens > -1.0:           # less than a byte owed (float rounding)
                return
            await self._sleep(min(-self._tokens / rate, MAX_SLEEP))
