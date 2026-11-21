import asyncio
import time

from xdccmule.core.ratelimit import RateLimiter


class FakeClock:
    """Virtual time: sleep() advances the clock instantly and records the waits."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


async def test_ratelimit_unlimited_no_wait():
    clock = FakeClock()
    lim = RateLimiter(lambda: 0, clock=clock.time, sleep=clock.sleep)
    for _ in range(100):
        await lim.consume(10 * 1024 * 1024)
    assert clock.sleeps == []
    # real clock too: no measurable wait
    real = RateLimiter(lambda: 0)
    t0 = time.monotonic()
    await real.consume(10**9)
    assert time.monotonic() - t0 < 0.05


async def test_ratelimit_limits_throughput():
    clock = FakeClock()
    rate = 100 * 1024
    lim = RateLimiter(lambda: rate, clock=clock.time, sleep=clock.sleep)
    for _ in range(300 // 4):                      # 300 KB in 4 KB blocks
        await lim.consume(4 * 1024)
    # burst of 1 s, then 200 KB at 100 KB/s
    assert clock.now >= 1.9
    assert clock.now <= 2.1


async def test_ratelimit_limits_real_time_short():
    rate = 200 * 1024
    lim = RateLimiter(lambda: rate)
    t0 = time.monotonic()
    for _ in range(10):
        await lim.consume(30 * 1024)               # 300 KB: 200 burst + 100 → ~0.5 s
    assert time.monotonic() - t0 >= 0.4


async def test_ratelimit_rate_change_applies_immediately():
    clock = FakeClock()
    rate = [10 * 1024]
    lim = RateLimiter(lambda: rate[0], clock=clock.time, sleep=clock.sleep)
    await lim.consume(10 * 1024)                   # burst used up
    await lim.consume(10 * 1024)                   # ~1 s at 10 KB/s
    assert 0.9 <= clock.now <= 1.1
    rate[0] = 0                                    # limit removed: no more waits
    n = len(clock.sleeps)
    await lim.consume(10**8)
    assert len(clock.sleeps) == n
    rate[0] = 100 * 1024                           # raised: the next block is fast
    start = clock.now
    await lim.consume(100 * 1024)
    await lim.consume(100 * 1024)
    assert clock.now - start <= 1.1


async def test_ratelimit_shared_by_concurrent_consumers():
    rate = 100 * 1024
    lim = RateLimiter(lambda: rate)

    async def worker():
        for _ in range(5):
            await lim.consume(10 * 1024)

    t0 = time.monotonic()
    await asyncio.gather(worker(), worker(), worker())   # 150 KB: 100 burst + 50 → ~0.5 s
    assert time.monotonic() - t0 >= 0.4
