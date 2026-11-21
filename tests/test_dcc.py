import asyncio
import os

import pytest

from fakes import FakeDccSender
from xdccmule.core.dcc import (
    DccError,
    Progress,
    ack_bytes,
    finalize,
    part_path,
    receive_active,
    receive_passive,
)
from xdccmule.core.irc.protocol import DccOffer

PAYLOAD = os.urandom(300_000)


def offer_for(port: int, size: int = len(PAYLOAD), token: str | None = None) -> DccOffer:
    return DccOffer(filename="file.bin", ip="127.0.0.1", port=port, size=size, token=token)


async def test_active_full(tmp_path):
    sender = FakeDccSender(PAYLOAD)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    progress: list[Progress] = []
    try:
        await receive_active(offer_for(port), part, 0, progress.append)
        await asyncio.wait_for(sender.wait_done(), 2)
    finally:
        sender.close()
    assert part.read_bytes() == PAYLOAD
    assert progress[-1].received == progress[-1].total == len(PAYLOAD)
    assert sender.acks[-1] == len(PAYLOAD)


async def test_resume_from_offset(tmp_path):
    part = tmp_path / "file.bin.part"
    part.write_bytes(PAYLOAD[:100_000])
    sender = FakeDccSender(PAYLOAD, offset=100_000)
    port = await sender.listen()
    progress: list[Progress] = []
    try:
        await receive_active(offer_for(port), part, 100_000, progress.append)
    finally:
        sender.close()
    assert part.read_bytes() == PAYLOAD
    assert sender.sent == len(PAYLOAD) - 100_000
    assert progress[-1].received == len(PAYLOAD)


async def test_resume_truncates_longer_part(tmp_path):
    part = tmp_path / "file.bin.part"
    part.write_bytes(PAYLOAD[:100_000] + b"garbage")
    sender = FakeDccSender(PAYLOAD, offset=100_000)
    port = await sender.listen()
    try:
        await receive_active(offer_for(port), part, 100_000, lambda p: None)
    finally:
        sender.close()
    assert part.read_bytes() == PAYLOAD


async def test_drop_midway_raises_and_keeps_part(tmp_path):
    sender = FakeDccSender(PAYLOAD, drop_after=50_000)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    try:
        with pytest.raises(DccError, match="interrotto") as exc:
            await receive_active(offer_for(port), part, 0, lambda p: None)
    finally:
        sender.close()
    assert exc.value.reason == "trasferimento interrotto"
    assert part.stat().st_size == 50_000
    assert part.read_bytes() == PAYLOAD[:50_000]


async def test_retry_after_drop_resumes(tmp_path):
    part = tmp_path / "file.bin.part"
    first = FakeDccSender(PAYLOAD, drop_after=50_000)
    port = await first.listen()
    try:
        with pytest.raises(DccError):
            await receive_active(offer_for(port), part, 0, lambda p: None)
    finally:
        first.close()
    offset = part.stat().st_size
    second = FakeDccSender(PAYLOAD, offset=offset)
    port = await second.listen()
    try:
        await receive_active(offer_for(port), part, offset, lambda p: None)
    finally:
        second.close()
    assert part.read_bytes() == PAYLOAD


async def test_extra_bytes_are_not_written(tmp_path):
    sender = FakeDccSender(PAYLOAD + b"x" * 5000)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    try:
        await receive_active(offer_for(port), part, 0, lambda p: None)
    finally:
        sender.close()
    assert part.read_bytes() == PAYLOAD


async def test_no_data_timeout(tmp_path):
    async def silent(reader, writer):
        await reader.read()            # never sends anything
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    part = tmp_path / "file.bin.part"
    try:
        with pytest.raises(DccError, match="nessun dato dal bot"):
            await receive_active(offer_for(port), part, 0, lambda p: None, idle_timeout=0.2)
    finally:
        server.close()
        await server.wait_closed()
    assert part.stat().st_size == 0


async def test_connect_refused(tmp_path):
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    with pytest.raises(DccError):
        await receive_active(offer_for(port), tmp_path / "f.part", 0, lambda p: None)


async def test_cancel_keeps_consistent_part(tmp_path):
    sender = FakeDccSender(PAYLOAD)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    seen = asyncio.Event()

    def on_progress(p: Progress) -> None:
        seen.set()

    task = asyncio.create_task(receive_active(offer_for(port), part, 0, on_progress))
    try:
        await asyncio.wait_for(seen.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        sender.close()
    data = part.read_bytes()
    assert 0 < len(data) <= len(PAYLOAD)
    assert data == PAYLOAD[:len(data)]


async def test_passive(tmp_path):
    sender = FakeDccSender(PAYLOAD)
    part = tmp_path / "file.bin.part"
    ports: list[int] = []

    async def announce(port: int) -> None:
        ports.append(port)
        await sender.connect_to("127.0.0.1", port)

    progress: list[Progress] = []
    try:
        await receive_passive(offer_for(0, token="42"), part, 0, progress.append, announce)
    finally:
        sender.close()
    assert ports and ports[0] > 0
    assert part.read_bytes() == PAYLOAD
    assert progress[-1].received == len(PAYLOAD)
    # the listener is closed right after the single accept
    with pytest.raises(OSError):
        _, w = await asyncio.open_connection("127.0.0.1", ports[0])
        w.close()


async def test_passive_bot_never_connects(tmp_path):
    async def announce(port: int) -> None:
        pass

    with pytest.raises(DccError, match="il bot non si è collegato"):
        await receive_passive(offer_for(0, token="42"), tmp_path / "f.part", 0,
                              lambda p: None, announce, accept_timeout=0.2)


async def test_progress_throttled(tmp_path):
    sender = FakeDccSender(PAYLOAD)
    port = await sender.listen()
    progress: list[Progress] = []
    try:
        await receive_active(offer_for(port), tmp_path / "f.part", 0, progress.append)
    finally:
        sender.close()
    # transfer over loopback takes well under 0.25 s: only the first and the final call
    assert len(progress) <= 3
    assert progress[-1].received == len(PAYLOAD)
    assert all(p.speed >= 0 for p in progress)


class _HugePayload:
    """Sized, sliceable stand-in for a > 4 GB payload: only the tail is real."""

    def __init__(self, start: int, tail: bytes) -> None:
        self.start = start
        self.tail = tail

    def __len__(self) -> int:
        return self.start + len(self.tail)

    def __getitem__(self, s: slice) -> bytes:
        return self.tail[s.start - self.start:s.stop - self.start]


async def test_transfer_over_4gb_does_not_stop_on_wrap(tmp_path):
    start = 2**32 - 100_000                      # the wrap happens mid-transfer
    tail = os.urandom(200_000)
    part = tmp_path / "huge.bin.part"
    with open(part, "wb") as f:                  # sparse file, no real disk usage
        f.truncate(start)
    payload = _HugePayload(start, tail)
    sender = FakeDccSender(payload, offset=start)  # type: ignore[arg-type]
    port = await sender.listen()
    try:
        await receive_active(offer_for(port, size=len(payload)), part, start, lambda p: None)
        await asyncio.wait_for(sender.wait_done(), 2)
    finally:
        sender.close()
    assert part.stat().st_size == len(payload)
    with open(part, "rb") as f:
        f.seek(start)
        assert f.read() == tail
    assert sender.acks[-1] == len(payload) & 0xFFFFFFFF


def test_ack_wraps_over_4gb():
    assert ack_bytes(2**32 + 10) == b"\x00\x00\x00\x0a"
    assert ack_bytes(300_000) == (300_000).to_bytes(4, "big")


def test_part_path_is_inside_dest(tmp_path):
    assert part_path(tmp_path, "../../x.mkv").parent == tmp_path
    assert part_path(tmp_path, "../../x.mkv").name == "x.mkv.part"
    assert part_path(tmp_path, "/etc/passwd").parent == tmp_path
    p = part_path(tmp_path, 'my "great" file ..mkv')
    assert p.parent == tmp_path and "/" not in p.name and '"' not in p.name


def test_finalize_avoids_overwrite(tmp_path):
    (tmp_path / "a.mkv").write_bytes(b"old")
    part = tmp_path / "a.mkv.part"
    part.write_bytes(b"new")
    assert finalize(part) == tmp_path / "a (1).mkv"
    assert (tmp_path / "a.mkv").read_bytes() == b"old"
    assert (tmp_path / "a (1).mkv").read_bytes() == b"new"
    part.write_bytes(b"newer")
    assert finalize(part) == tmp_path / "a (2).mkv"
    assert not part.exists()


def test_finalize_plain(tmp_path):
    part = tmp_path / "b.mkv.part"
    part.write_bytes(b"x")
    assert finalize(part) == tmp_path / "b.mkv"


async def test_zero_size_offer_is_rejected_and_keeps_part(tmp_path):
    part = tmp_path / "file.bin.part"
    part.write_bytes(b"x" * 1000)
    sender = FakeDccSender(PAYLOAD)
    port = await sender.listen()
    try:
        with pytest.raises(DccError) as e:
            await receive_active(offer_for(port, size=0), part, 0, lambda p: None)
    finally:
        sender.close()
    assert e.value.reason == "offerta non valida (dimensione 0)"
    assert part.read_bytes() == b"x" * 1000


async def test_loopback_offer_rejected_by_default(tmp_path, monkeypatch):
    import xdccmule.core.dcc as dcc
    monkeypatch.setattr(dcc, "ALLOW_LOOPBACK", False)       # the test fixtures enable it
    sender = FakeDccSender(PAYLOAD)
    port = await sender.listen()
    try:
        with pytest.raises(DccError) as e:
            await receive_active(offer_for(port), tmp_path / "f.part", 0, lambda p: None)
    finally:
        sender.close()
    assert e.value.reason == "indirizzo del bot non valido"
    assert sender.sent == 0 and not (tmp_path / "f.part").exists()


@pytest.mark.parametrize("ip,ok", [
    ("0.0.0.0", False), ("127.0.0.1", False), ("127.5.5.5", False), ("::1", False),
    ("224.0.0.1", False), ("239.1.2.3", False), ("240.0.0.1", False),
    ("255.255.255.255", False), ("::", False), ("non-un-ip", False),
    ("::ffff:127.0.0.1", False),
    ("192.168.1.20", True), ("10.0.0.5", True), ("172.16.3.4", True), ("93.184.216.34", True),
    ("2001:4860:4860::8888", True)])
def test_bot_address_check(ip, ok, monkeypatch):
    import xdccmule.core.dcc as dcc
    monkeypatch.setattr(dcc, "ALLOW_LOOPBACK", False)
    assert dcc.valid_bot_address(ip) is ok


def test_bot_address_loopback_allowed_explicitly():
    import xdccmule.core.dcc as dcc
    assert dcc.valid_bot_address("127.0.0.1", allow_loopback=True)
    assert not dcc.valid_bot_address("0.0.0.0", allow_loopback=True)


async def test_receive_stops_at_point(tmp_path):
    sender = FakeDccSender(PAYLOAD)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    stop = 100_000 + 64 * 1024
    progress: list[Progress] = []
    try:
        await receive_active(offer_for(port), part, 0, progress.append, stop_at=stop)
    finally:
        sender.close()
    assert part.stat().st_size == stop
    assert part.read_bytes() == PAYLOAD[:stop]
    assert progress[-1].received == stop
    assert progress[-1].total == len(PAYLOAD)


async def test_receive_stop_at_from_offset(tmp_path):
    part = tmp_path / "file.bin.part"
    part.write_bytes(PAYLOAD[:100_000])
    sender = FakeDccSender(PAYLOAD, offset=100_000)
    port = await sender.listen()
    try:
        await receive_active(offer_for(port), part, 100_000, lambda p: None, stop_at=200_000)
    finally:
        sender.close()
    assert part.read_bytes() == PAYLOAD[:200_000]


async def test_receive_stop_at_callable_moves_during_transfer(tmp_path):
    """A split shortens a running segment: the receiver stops at the new point."""
    sender = FakeDccSender(PAYLOAD, hold_after=50_000)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    limit = {"stop": len(PAYLOAD)}
    seen: list[int] = []

    def stop_at(pos: int) -> int:
        seen.append(pos)
        return limit["stop"]

    task = asyncio.create_task(receive_active(offer_for(port), part, 0, lambda p: None, stop_at=stop_at))
    try:
        async with asyncio.timeout(2):
            while not seen or seen[-1] < 50_000:
                await asyncio.sleep(0.005)
        limit["stop"] = 120_000
        sender.unheld.set()
        await asyncio.wait_for(task, 2)
    finally:
        sender.close()
    assert part.read_bytes() == PAYLOAD[:120_000]
    assert seen[-1] == 120_000


async def test_receive_with_base_writes_segment_file(tmp_path):
    """base: the file holds the bytes from an absolute position (a .part.<n> segment)."""
    seg = tmp_path / "file.bin.part.1"
    seg.write_bytes(PAYLOAD[150_000:170_000] + b"junk")
    sender = FakeDccSender(PAYLOAD, offset=170_000)
    port = await sender.listen()
    progress: list[Progress] = []
    try:
        await receive_active(offer_for(port), seg, 170_000, progress.append,
                             stop_at=250_000, base=150_000)
    finally:
        sender.close()
    assert seg.read_bytes() == PAYLOAD[150_000:250_000]
    assert progress[-1].received == 250_000


async def test_progress_reports_the_last_chunk_when_the_bot_pauses(tmp_path):
    """Throttled updates are flushed later: a pause never leaves the count stale."""
    sender = FakeDccSender(PAYLOAD, hold_after=50_000)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    progress: list[Progress] = []
    task = asyncio.create_task(receive_active(offer_for(port), part, 0, progress.append))
    try:
        async with asyncio.timeout(2):
            while not progress or progress[-1].received < 50_000:
                await asyncio.sleep(0.01)
        assert progress[-1].received == 50_000 and not task.done()   # still open, held
        times = len(progress)
        await asyncio.sleep(0.6)
        assert len(progress) == times                    # nothing new: no repeated flushes
        sender.unheld.set()
        await asyncio.wait_for(task, 2)
    finally:
        sender.close()
    assert progress[-1].received == len(PAYLOAD)
    assert part.read_bytes() == PAYLOAD


async def test_progress_still_at_most_four_per_second(tmp_path):
    sender = FakeDccSender(PAYLOAD, chunk_delay=0.002)
    port = await sender.listen()
    progress: list[Progress] = []
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    try:
        await receive_active(offer_for(port), tmp_path / "f.part", 0, progress.append)
    finally:
        sender.close()
    elapsed = loop.time() - t0
    assert len(progress) <= elapsed / 0.25 + 2                  # + first and final call


async def test_reported_bytes_are_on_disk(tmp_path):
    sender = FakeDccSender(PAYLOAD, hold_after=50_000)
    port = await sender.listen()
    part = tmp_path / "file.bin.part"
    sizes: list[tuple[int, int]] = []
    task = asyncio.create_task(receive_active(
        offer_for(port), part, 0, lambda p: sizes.append((p.received, part.stat().st_size))))
    try:
        async with asyncio.timeout(2):
            while not sizes or sizes[-1][0] < 50_000:
                await asyncio.sleep(0.01)
        sender.unheld.set()
        await asyncio.wait_for(task, 2)
    finally:
        sender.close()
    assert all(received == on_disk for received, on_disk in sizes)
