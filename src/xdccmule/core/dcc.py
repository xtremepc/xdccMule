"""DCC file receiver: active and passive (reverse) transfers, resume from an offset."""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import struct
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, BinaryIO, Callable

from xdccmule.core.irc.protocol import DccOffer, safe_filename

if TYPE_CHECKING:
    from xdccmule.core.ratelimit import RateLimiter

PART_SUFFIX = ".part"
READ_SIZE = 64 * 1024
SPEED_WINDOW = 5.0          # seconds averaged by Progress.speed
PROGRESS_INTERVAL = 0.25    # at most 4 on_progress calls per second
IDLE_TIMEOUT = 120.0
ACCEPT_TIMEOUT = 60.0
CONNECT_TIMEOUT = 30.0

ERR_INTERRUPTED = "trasferimento interrotto"
ERR_NO_DATA = "nessun dato dal bot"
ERR_NO_CONNECT = "il bot non si è collegato: potrebbe servire aprire una porta sul router"
ERR_CONNECT_FAILED = "impossibile collegarsi al bot"
ERR_ZERO_SIZE = "offerta non valida (dimensione 0)"
ERR_BAD_ADDRESS = "indirizzo del bot non valido"

# Loopback offers are refused (a remote bot cannot be on our own machine); the test
# fixtures turn this on because their fake bots listen on 127.0.0.1.
ALLOW_LOOPBACK = False

# reasons worth an automatic retry (network trouble, not a refusal)
TEMPORARY_REASONS = frozenset({ERR_INTERRUPTED, ERR_NO_DATA, ERR_CONNECT_FAILED})


class DccError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason

    @property
    def temporary(self) -> bool:
        return self.reason in TEMPORARY_REASONS


def valid_bot_address(ip: str, *, allow_loopback: bool | None = None) -> bool:
    """False for addresses no real bot can send from: unspecified, loopback,
    multicast, reserved (private LAN addresses are fine)."""
    if allow_loopback is None:
        allow_loopback = ALLOW_LOOPBACK
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_unspecified or addr.is_multicast or addr.is_reserved:
        return False
    if isinstance(addr, ipaddress.IPv4Address) and addr == ipaddress.IPv4Address("255.255.255.255"):
        return False
    return allow_loopback or not addr.is_loopback


@dataclass
class Progress:
    received: int
    total: int
    speed: float  # byte/s, average over the last 5 s


ProgressCallback = Callable[[Progress], None]


def ack_bytes(received: int) -> bytes:
    """DCC ack: received byte count modulo 2**32, network order (files > 4 GB wrap)."""
    return struct.pack("!I", received & 0xFFFFFFFF)


def part_path(dest_dir: Path, offer_filename: str) -> Path:
    return dest_dir / (safe_filename(offer_filename) + PART_SUFFIX)


def finalize(part: Path) -> Path:
    """Rename ``x.part`` to ``x``; never overwrite: ``a.mkv`` → ``a (1).mkv`` …"""
    name = part.name[:-len(PART_SUFFIX)] if part.name.endswith(PART_SUFFIX) else part.name
    target = part.with_name(name)
    n = 1
    while target.exists():
        target = part.with_name(f"{Path(name).stem} ({n}){Path(name).suffix}")
        n += 1
    part.rename(target)
    return target


class _Reporter:
    """At most one ``on_progress`` every PROGRESS_INTERVAL; an update held back by that
    limit is sent later (trailing flush), so a paused transfer never shows a stale count."""

    def __init__(self, total: int, start: int, on_progress: ProgressCallback,
                 before: Callable[[], None] | None = None) -> None:
        self.total = total
        self.on_progress = on_progress
        self.before = before              # e.g. flush the file: what is reported is on disk
        self.samples: deque[tuple[float, int]] = deque([(time.monotonic(), start)])
        self.last_call = float("-inf")
        self._flush: asyncio.TimerHandle | None = None

    def update(self, received: int, *, final: bool = False) -> None:
        now = time.monotonic()
        self.samples.append((now, received))
        while len(self.samples) > 2 and now - self.samples[1][0] >= SPEED_WINDOW:
            self.samples.popleft()
        wait = PROGRESS_INTERVAL - (now - self.last_call)
        if not final and wait > 0:
            if self._flush is None:
                self._flush = asyncio.get_running_loop().call_later(wait, self._report)
            return
        self._report()

    def _report(self) -> None:
        self.close()
        now = time.monotonic()
        self.last_call = now
        t0, r0 = self.samples[0]
        received = self.samples[-1][1]
        speed = (received - r0) / (now - t0) if now > t0 else 0.0
        if self.before is not None:
            self.before()
        self.on_progress(Progress(received=received, total=self.total, speed=max(speed, 0.0)))

    def close(self) -> None:
        if self._flush is not None:
            self._flush.cancel()
            self._flush = None


def _open_part(part: Path, offset: int) -> BinaryIO:
    if offset <= 0:
        return open(part, "wb")
    size = part.stat().st_size if part.exists() else 0
    if size < offset:
        raise ValueError(f"{part} has {size} bytes, cannot resume from {offset}")
    f = open(part, "ab")
    if size > offset:
        f.truncate(offset)
    return f


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    writer.close()
    with contextlib.suppress(Exception):
        async with asyncio.timeout(1.0):
            await writer.wait_closed()


StopAt = int | Callable[[int], int] | None


async def _transfer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    offer: DccOffer, part: Path, offset: int,
                    on_progress: ProgressCallback, idle_timeout: float,
                    limiter: RateLimiter | None = None,
                    stop_at: StopAt = None, base: int = 0) -> None:
    """Receive into ``part`` from ``offset`` up to ``min(stop_at, offer.size)`` (absolute
    positions); always closes socket and file. ``stop_at`` may be a callable taking the
    current position: it is asked again for every chunk, so the stop point can move
    while the transfer runs. ``part`` holds the bytes from absolute position ``base``."""
    try:
        f = _open_part(part, offset - base)
    except BaseException:
        await _close_writer(writer)
        raise
    received = offset
    total = offer.size

    def limit() -> int:
        if stop_at is None:
            return total
        return min(stop_at(received) if callable(stop_at) else stop_at, total)

    reporter = _Reporter(total, offset, on_progress, before=f.flush)
    try:
        while received < limit():
            try:
                async with asyncio.timeout(idle_timeout):
                    chunk = await reader.read(READ_SIZE)
            except TimeoutError:
                raise DccError(ERR_NO_DATA) from None
            except ConnectionError:
                chunk = b""
            if not chunk:
                raise DccError(ERR_INTERRUPTED)
            chunk = chunk[:max(0, limit() - received)]   # never beyond the size / stop point
            f.write(chunk)
            received += len(chunk)
            with contextlib.suppress(ConnectionError):
                writer.write(ack_bytes(received))
            reporter.update(received)
            if limiter is not None:
                await limiter.consume(len(chunk))
        f.flush()
        with contextlib.suppress(ConnectionError, TimeoutError):
            async with asyncio.timeout(1.0):              # let the final ack out
                await writer.drain()
        reporter.update(received, final=True)
    finally:
        reporter.close()
        f.close()                                 # flushes: the .part size is accurate
        await _close_writer(writer)


async def receive_active(offer: DccOffer, part: Path, offset: int,
                         on_progress: ProgressCallback, *,
                         idle_timeout: float = IDLE_TIMEOUT,
                         connect_timeout: float = CONNECT_TIMEOUT,
                         limiter: RateLimiter | None = None,
                         stop_at: StopAt = None, base: int = 0) -> None:
    if offer.size <= 0:
        raise DccError(ERR_ZERO_SIZE)
    if not valid_bot_address(offer.ip):
        raise DccError(ERR_BAD_ADDRESS)
    try:
        async with asyncio.timeout(connect_timeout):
            reader, writer = await asyncio.open_connection(offer.ip, offer.port)
    except (OSError, TimeoutError):
        raise DccError(ERR_CONNECT_FAILED) from None
    await _transfer(reader, writer, offer, part, offset, on_progress, idle_timeout, limiter,
                    stop_at, base)


async def receive_passive(offer: DccOffer, part: Path, offset: int,
                          on_progress: ProgressCallback,
                          announce: Callable[[int], Awaitable[None]], *,
                          idle_timeout: float = IDLE_TIMEOUT,
                          accept_timeout: float = ACCEPT_TIMEOUT,
                          limiter: RateLimiter | None = None,
                          stop_at: StopAt = None, base: int = 0) -> None:
    if offer.size <= 0:
        raise DccError(ERR_ZERO_SIZE)
    loop = asyncio.get_running_loop()
    conn: asyncio.Future[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = loop.create_future()

    def on_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if conn.done():                           # exactly one connection
            writer.close()
        else:
            conn.set_result((reader, writer))

    server = await asyncio.start_server(on_connect, "0.0.0.0", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        await announce(port)
        try:
            async with asyncio.timeout(accept_timeout):
                reader, writer = await asyncio.shield(conn)
        except TimeoutError:
            raise DccError(ERR_NO_CONNECT) from None
    except BaseException:
        if conn.done() and not conn.cancelled():   # accepted, but we are bailing out
            await _close_writer(conn.result()[1])
        raise
    finally:
        server.close()
        if not conn.done():
            conn.cancel()
    await _transfer(reader, writer, offer, part, offset, on_progress, idle_timeout, limiter,
                    stop_at, base)
