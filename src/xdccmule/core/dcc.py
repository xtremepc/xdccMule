"""DCC file receiver: active and passive (reverse) transfers, resume from an offset."""
from __future__ import annotations

import asyncio
import contextlib
import struct
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, BinaryIO, Callable

from xdccmule.core.irc.protocol import DccOffer, safe_filename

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


class DccError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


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
    def __init__(self, total: int, start: int, on_progress: ProgressCallback) -> None:
        self.total = total
        self.on_progress = on_progress
        self.samples: deque[tuple[float, int]] = deque([(time.monotonic(), start)])
        self.last_call = float("-inf")

    def update(self, received: int, *, final: bool = False) -> None:
        now = time.monotonic()
        self.samples.append((now, received))
        while len(self.samples) > 2 and now - self.samples[1][0] >= SPEED_WINDOW:
            self.samples.popleft()
        if not final and now - self.last_call < PROGRESS_INTERVAL:
            return
        self.last_call = now
        t0, r0 = self.samples[0]
        speed = (received - r0) / (now - t0) if now > t0 else 0.0
        self.on_progress(Progress(received=received, total=self.total, speed=max(speed, 0.0)))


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
        await asyncio.wait_for(writer.wait_closed(), 1.0)


async def _transfer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    offer: DccOffer, part: Path, offset: int,
                    on_progress: ProgressCallback, idle_timeout: float) -> None:
    """Receive into ``part`` from ``offset`` up to ``offer.size``; always closes socket and file."""
    try:
        f = _open_part(part, offset)
    except BaseException:
        await _close_writer(writer)
        raise
    received = offset
    total = offer.size
    reporter = _Reporter(total, offset, on_progress)
    try:
        while received < total:
            try:
                chunk = await asyncio.wait_for(reader.read(READ_SIZE), idle_timeout)
            except TimeoutError:
                raise DccError(ERR_NO_DATA) from None
            except ConnectionError:
                chunk = b""
            if not chunk:
                raise DccError(ERR_INTERRUPTED)
            chunk = chunk[:total - received]      # never write beyond the announced size
            f.write(chunk)
            received += len(chunk)
            with contextlib.suppress(ConnectionError):
                writer.write(ack_bytes(received))
            reporter.update(received)
        f.flush()
        with contextlib.suppress(ConnectionError, TimeoutError):
            await asyncio.wait_for(writer.drain(), 1.0)   # let the final ack out
        reporter.update(received, final=True)
    finally:
        f.close()                                 # flushes: the .part size is accurate
        await _close_writer(writer)


async def receive_active(offer: DccOffer, part: Path, offset: int,
                         on_progress: ProgressCallback, *,
                         idle_timeout: float = IDLE_TIMEOUT,
                         connect_timeout: float = CONNECT_TIMEOUT) -> None:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(offer.ip, offer.port), connect_timeout)
    except (OSError, TimeoutError):
        raise DccError(ERR_CONNECT_FAILED) from None
    await _transfer(reader, writer, offer, part, offset, on_progress, idle_timeout)


async def receive_passive(offer: DccOffer, part: Path, offset: int,
                          on_progress: ProgressCallback,
                          announce: Callable[[int], Awaitable[None]], *,
                          idle_timeout: float = IDLE_TIMEOUT,
                          accept_timeout: float = ACCEPT_TIMEOUT) -> None:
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
            reader, writer = await asyncio.wait_for(asyncio.shield(conn), accept_timeout)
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
    await _transfer(reader, writer, offer, part, offset, on_progress, idle_timeout)
