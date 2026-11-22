import asyncio
import dataclasses
import json
from pathlib import Path

import pytest

from fakes import FakeXdccBot, net_for
from xdccmule.core.archive import ArchiveStore
from xdccmule.core.downloads import DownloadItem, DownloadManager, State
from xdccmule.core.models import Channel
from xdccmule.core.netpool import NetworkPool
from xdccmule.core.search import Pack
from xdccmule.core.settings import Settings

CHAN = "#chan"
FAST = dict(offer_timeout=2.0, accept_timeout=0.3, join_timeout=2.0, retry_delays=())


def payload_of(n: int, seed: int = 1) -> bytes:
    return bytes((i * 31 + seed) % 251 for i in range(n))


def pack_for(bot: str, data: bytes, number: int = 1, filename: str = "file.bin",
             network: str = "Finta") -> Pack:
    return Pack(network=network, channel=CHAN, category="", bot=bot, number=number,
                size_text="", size_bytes=len(data), filename=filename, restricted=False)


class Env:
    def __init__(self, server, tmp_path):
        self.server = server
        self.tmp = tmp_path
        net = net_for(server)
        net.channels = [Channel(name=CHAN, list_url="", category="", restricted=False)]
        self.archive = ArchiveStore(tmp_path / "archive.json")
        self.archive.save([net])
        self.settings = Settings(download_dir=str(tmp_path / "dl"), nick="tester")
        self.queue_path = tmp_path / "queue.json"
        self.logs: list[str] = []
        self.history: dict[str, list[State]] = {}
        self._changed = asyncio.Event()
        self.managers: list[DownloadManager] = []
        self.pools: list[NetworkPool] = []

    @property
    def dl(self):
        return self.tmp / "dl"

    def on_change(self, item: DownloadItem) -> None:
        states = self.history.setdefault(item.id, [])
        if not states or states[-1] != item.state:
            states.append(item.state)
        self._changed.set()

    def make_pool(self, **kw) -> NetworkPool:
        pool = NetworkPool(lambda: self.settings.nick, lambda n, k, d: None, **kw)
        self.pools.append(pool)
        return pool

    async def manager(self, *, start: bool = True, pool: NetworkPool | None = None, **kw) -> DownloadManager:
        opts = dict(FAST)
        opts.update(kw)
        m = DownloadManager(self.archive, self.settings, self.queue_path, pool or self.make_pool(),
                            self.on_change, self.logs.append, **opts)
        self.managers.append(m)
        if start:
            await m.start()
        return m

    async def wait_for(self, pred, timeout: float = 3.0) -> None:
        async with asyncio.timeout(timeout):
            while not pred():
                self._changed.clear()
                await self._changed.wait()

    async def wait_state(self, item: DownloadItem, state: State, timeout: float = 3.0) -> None:
        try:
            await self.wait_for(lambda: item.state == state, timeout)
        except TimeoutError:
            raise AssertionError(f"{item.state} ({item.error!r}) instead of {state}") from None

    async def close(self) -> None:
        for m in self.managers:
            await m.shutdown()
        for p in self.pools:
            await p.close_all()


@pytest.fixture
async def env(fake_server, tmp_path):
    e = Env(fake_server, tmp_path)
    yield e
    await e.close()


async def test_full_download(env):
    data = payload_of(300_000)
    FakeXdccBot(env.server, "Bot", payload=data, filename="film.mkv")
    m = await env.manager()
    item = m.add(pack_for("Bot", data, filename="film.mkv"))
    assert item.total == len(data)
    await env.wait_state(item, State.DONE)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert item.final_file == str(env.dl / "film.mkv")
    assert item.received == item.total == len(data)
    assert not list(env.dl.glob("*.part"))
    assert env.history[item.id] == [State.WAITING, State.CONNECTING, State.REQUESTED,
                                    State.DOWNLOADING, State.DONE]
    assert "PRIVMSG Bot :xdcc send #1" in env.server.received


async def test_passive_download(env):
    data = payload_of(120_000)
    FakeXdccBot(env.server, "Bot", payload=data, passive=True)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_offer_size_replaces_pack_size(env):
    data = payload_of(10_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    p = dataclasses.replace(pack_for("Bot", data), size_bytes=99_999)   # list sizes are approximate
    item = m.add(p)
    assert item.total == 99_999
    await env.wait_state(item, State.DONE)
    assert item.total == len(data)


async def test_max_parallel(env):
    env.settings.max_parallel = 1
    d1, d2 = payload_of(50_000, 1), payload_of(60_000, 2)
    b1 = FakeXdccBot(env.server, "Uno", payload=d1, filename="a.bin", queue_position=1)
    FakeXdccBot(env.server, "Due", payload=d2, filename="b.bin")
    m = await env.manager()
    i1 = m.add(pack_for("Uno", d1, filename="a.bin"))
    i2 = m.add(pack_for("Due", d2, filename="b.bin"))
    await env.wait_state(i1, State.BOT_QUEUE)
    await asyncio.sleep(0.1)
    assert i2.state == State.WAITING
    b1.release()
    await env.wait_state(i1, State.DONE)
    await env.wait_state(i2, State.DONE)
    assert (env.dl / "b.bin").read_bytes() == d2


async def test_one_download_per_bot(env):
    d1, d2 = payload_of(40_000, 1), payload_of(40_000, 2)
    bot = FakeXdccBot(env.server, "Bot", packs={1: ("a.bin", d1), 2: ("b.bin", d2)}, queue_position=1)
    m = await env.manager()
    i1 = m.add(pack_for("Bot", d1, number=1, filename="a.bin"))
    i2 = m.add(pack_for("Bot", d2, number=2, filename="b.bin"))
    await env.wait_state(i1, State.BOT_QUEUE)
    await asyncio.sleep(0.1)
    assert i2.state == State.WAITING
    bot.release()
    await env.wait_state(i2, State.DONE)
    assert i1.state == State.DONE
    assert (env.dl / "a.bin").read_bytes() == d1


async def test_bot_queue_position(env):
    data = payload_of(30_000)
    bot = FakeXdccBot(env.server, "Bot", payload=data, queue_position=4)
    m = await env.manager(offer_timeout=0.3)
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.BOT_QUEUE)
    assert item.queue_position == 4
    await asyncio.sleep(0.6)                    # longer than the offer timeout: suspended
    assert item.state == State.BOT_QUEUE
    bot.release()
    await env.wait_state(item, State.DONE)
    assert item.queue_position is None


async def test_invalid_pack_error(env):
    FakeXdccBot(env.server, "Bot", packs={})
    m = await env.manager()
    item = m.add(pack_for("Bot", b"x" * 10, number=7))
    await env.wait_state(item, State.ERROR)
    assert "Invalid Pack" in item.error


async def test_bot_absent(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", channels=["#altro"])
    m = await env.manager()
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.ERROR)
    assert item.error == "bot non presente nel canale"


async def test_channel_refused(env):
    env.server.channel_errors[CHAN] = ("473", "Cannot join channel (+i)")
    FakeXdccBot(env.server, "Bot", payload=b"abc")
    m = await env.manager()
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.ERROR)
    assert "Cannot join channel (+i)" in item.error


async def test_unknown_network(env):
    m = await env.manager()
    item = m.add(pack_for("Bot", b"abc", network="Inesistente"))
    await env.wait_state(item, State.ERROR)
    assert "Inesistente" in item.error


async def test_drop_then_retry_resumes(env):
    data = payload_of(200_000)
    FakeXdccBot(env.server, "Bot", payload=data, drop_after=50_000, support_resume=True)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert "interrotto" in item.error
    part = env.dl / "file.bin.part"
    assert part.stat().st_size == 50_000
    assert item.received == 50_000
    m.resume(item.id)
    assert item.state == State.WAITING
    await env.wait_state(item, State.DONE)
    assert any("DCC RESUME file.bin" in line and " 50000" in line for line in env.server.received)
    assert (env.dl / "file.bin").read_bytes() == data
    assert not part.exists()


async def test_resume_not_accepted_keeps_part(env):
    data = payload_of(80_000)
    env.dl.mkdir(parents=True)
    part = env.dl / "file.bin.part"
    part.write_bytes(b"\xff" * 30_000)
    bot = FakeXdccBot(env.server, "Bot", payload=data, support_resume=False)
    m = await env.manager(retry_delays=(0.05,))
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error == "il bot non accetta la ripresa"
    assert any("DCC RESUME" in line for line in env.server.received)
    assert part.read_bytes() == b"\xff" * 30_000            # never thrown away
    assert not (env.dl / "file.bin").exists()
    await asyncio.sleep(0.2)
    assert item.state == State.ERROR and bot.requests == [1]  # not retried automatically


async def test_resume_accept_with_other_offset_is_error(env):
    from fakes import LOCALHOST_INT, FakeDccSender
    from xdccmule.core.irc.protocol import ctcp
    env.server.channel_nicks[CHAN] = ["Bot"]
    data = payload_of(80_000)
    env.dl.mkdir(parents=True)
    part = env.dl / "file.bin.part"
    part.write_bytes(data[:30_000])
    m = await env.manager(accept_timeout=2.0)
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.REQUESTED)
    sender = FakeDccSender(data)
    port = await sender.listen()
    try:
        await env.server.bot_say("Bot", "PRIVMSG", "tester",
                                 ctcp(f"DCC SEND file.bin {LOCALHOST_INT} {port} {len(data)}"))
        assert await env.server.wait_received(lambda line: "DCC RESUME file.bin" in line)
        await env.server.bot_say("Bot", "PRIVMSG", "tester", ctcp(f"DCC ACCEPT file.bin {port} 50000"))
        await env.wait_state(item, State.ERROR)
    finally:
        sender.close()
    assert item.error == "ripresa non valida dal bot"
    assert part.read_bytes() == data[:30_000]
    assert sender.sent == 0


async def test_passive_resume(env):
    data = payload_of(90_000)
    env.dl.mkdir(parents=True)
    (env.dl / "file.bin.part").write_bytes(data[:40_000])
    FakeXdccBot(env.server, "Bot", payload=data, passive=True, support_resume=True)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert any("DCC RESUME file.bin 0 40000" in line for line in env.server.received)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_final_file_already_present(env):
    data = payload_of(5_000)
    env.dl.mkdir(parents=True)
    (env.dl / "file.bin").write_bytes(data)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert item.final_file == str(env.dl / "file.bin")
    assert not (env.dl / "file.bin (1)").exists()


async def test_restart_recovers_queue(env):
    data = payload_of(8_000_000)
    FakeXdccBot(env.server, "Bot", payload=data, support_resume=True)
    m1 = await env.manager()
    item = m1.add(pack_for("Bot", data))
    shut: list[asyncio.Task] = []

    def on_change(it):
        env.on_change(it)
        if it.state == State.DOWNLOADING and it.received > 0 and not shut:
            shut.append(asyncio.ensure_future(m1.shutdown()))   # stop mid-transfer
    m1._on_change = on_change
    await env.wait_for(lambda: bool(shut))
    await shut[0]
    part = env.dl / "file.bin.part"
    assert 0 < part.stat().st_size < len(data)
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))
    assert len(saved["items"]) == 1
    await env.pools[0].close_all()

    m2 = await env.manager()
    [again] = m2.items()
    assert again.id == item.id and again.pack == item.pack
    await env.wait_state(again, State.DONE, timeout=5)
    assert any("DCC RESUME" in line for line in env.server.received)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_restart_without_autostart(env):
    env.settings.autostart_queue = False
    data = payload_of(1000)
    m1 = await env.manager(start=False)
    m1.add(pack_for("Bot", data))
    await m1.shutdown()
    m2 = await env.manager()
    [item] = m2.items()
    assert item.state == State.STOPPED


async def test_corrupt_queue_file(env):
    env.queue_path.write_text("{rotto", encoding="utf-8")
    m = await env.manager()
    assert m.items() == []
    assert any("coda" in line for line in env.logs)


async def test_bot_timeout(env):
    env.server.channel_nicks[CHAN] = ["Muto"]
    m = await env.manager(offer_timeout=0.5)
    item = m.add(pack_for("Muto", b"abc"))
    await env.wait_state(item, State.ERROR, timeout=3)
    assert item.error == "il bot non ha risposto"


async def test_one_connection_per_network(env):
    d1, d2 = payload_of(20_000, 1), payload_of(20_000, 2)
    FakeXdccBot(env.server, "Uno", payload=d1, filename="a.bin")
    FakeXdccBot(env.server, "Due", payload=d2, filename="b.bin")
    m = await env.manager()
    i1 = m.add(pack_for("Uno", d1, filename="a.bin"))
    i2 = m.add(pack_for("Due", d2, filename="b.bin"))
    await env.wait_state(i1, State.DONE)
    await env.wait_state(i2, State.DONE)
    assert len([line for line in env.server.received if line.startswith("NICK ")]) == 1


async def test_add_returns_existing(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=1)
    m = await env.manager()
    p = pack_for("Bot", b"abc")
    a = m.add(p)
    b = m.add(pack_for("Bot", b"abc"))
    assert a is b and len(m.items()) == 1


async def test_stop_in_bot_queue_sends_remove(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=2)
    m = await env.manager()
    item = m.add(pack_for("Bot", b"abc", number=1))
    await env.wait_state(item, State.BOT_QUEUE)
    m.stop(item.id)
    assert item.state == State.STOPPED
    assert await env.server.wait_received("PRIVMSG Bot :xdcc remove #1")
    m.resume(item.id)
    assert item.state in (State.WAITING, State.CONNECTING)
    await env.wait_state(item, State.BOT_QUEUE)


async def test_remove_deletes_partial(env):
    data = payload_of(100_000)
    FakeXdccBot(env.server, "Bot", payload=data, drop_after=30_000)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    part = env.dl / "file.bin.part"
    assert part.exists()
    m.remove(item.id, delete_partial=True)
    assert m.items() == []
    assert not part.exists()
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))
    assert saved["items"] == []


async def test_disconnect_during_request(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager()
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    env.server.client("tester").writer.close()
    await env.wait_state(item, State.ERROR)
    assert item.error == "connessione al server persa"


async def test_write_error_becomes_error_state(env, monkeypatch):
    data = payload_of(20_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    FakeXdccBot(env.server, "Due", payload=data, filename="b.bin")
    import xdccmule.core.downloads as downloads

    async def broken(*a, **kw):
        raise OSError(28, "No space left on device")
    original = downloads.receive_active
    monkeypatch.setattr(downloads, "receive_active", broken)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error.startswith("errore di scrittura")
    # the scheduler survives: another download still runs
    monkeypatch.setattr(downloads, "receive_active", original)
    other = m.add(pack_for("Due", data, filename="b.bin"))
    await env.wait_state(other, State.DONE)


async def test_queue_file_is_atomic_json(env):
    m = await env.manager(start=False)
    m.add(pack_for("Bot", b"abc"))
    raw = json.loads(env.queue_path.read_text(encoding="utf-8"))
    entry = raw["items"][0]
    assert entry["pack"]["bot"] == "Bot" and entry["state"] == "in attesa"
    assert [p.name for p in env.tmp.iterdir() if p.name.startswith("queue")] == ["queue.json"]


# ---------------------------------------------------------------- NetworkPool


async def test_pool_concurrent_get_single_connection(env):
    pool = env.make_pool()
    net = net_for(env.server)
    c1, c2 = await asyncio.gather(pool.get(net), pool.get(net))
    assert c1 is c2 and c1.connected
    assert len([line for line in env.server.received if line.startswith("NICK ")]) == 1


async def test_pool_idle_close_and_reconnect(env):
    events = []
    pool = NetworkPool(lambda: "tester", lambda n, k, d: events.append((n, k)), idle_close=0.1)
    env.pools.append(pool)
    net = net_for(env.server)
    assert pool.connected_count() == 0
    pool.acquire(net.name)
    conn = await pool.get(net)
    assert pool.connected_count() == 1
    pool.release(net.name)
    await asyncio.sleep(0.3)
    assert not conn.connected and pool.connected_count() == 0
    assert ("Finta", "disconnected") in events
    pool.acquire(net.name)
    conn2 = await pool.get(net)                 # single-use connections: a new one
    assert conn2 is not conn and conn2.connected
    pool.release(net.name)


async def test_pool_acquire_cancels_idle_timer(env):
    pool = NetworkPool(lambda: "tester", lambda n, k, d: None, idle_close=0.15)
    env.pools.append(pool)
    net = net_for(env.server)
    pool.acquire(net.name)
    conn = await pool.get(net)
    pool.release(net.name)
    await asyncio.sleep(0.05)
    pool.acquire(net.name)
    await asyncio.sleep(0.25)
    assert conn.connected
    pool.release(net.name)


# ---------------------------------------------------------------- late replies


async def test_late_offer_for_previous_pack_is_ignored(env):
    from fakes import LOCALHOST_INT, FakeDccSender
    from xdccmule.core.irc.protocol import ctcp
    env.server.channel_nicks[CHAN] = ["Bot"]          # scripted by hand below
    da, db = payload_of(30_000, 1), payload_of(40_000, 2)
    m = await env.manager(offer_timeout=0.3)
    a = m.add(pack_for("Bot", da, number=1, filename="Film A.mkv"))
    await env.wait_state(a, State.ERROR)
    assert a.error == "il bot non ha risposto"
    assert await env.server.wait_received("PRIVMSG Bot :xdcc remove #1")

    m._offer_timeout = 3.0
    b = m.add(pack_for("Bot", db, number=2, filename="Film_B.mkv"))
    await env.wait_state(b, State.REQUESTED)
    # the bot finally answers the old request: queue text naming A, then A's offer
    await env.server.bot_say("Bot", "NOTICE", "tester",
                             '** Added you to the main queue for pack 1 ("Film A.mkv") in position 5')
    stale = FakeDccSender(da)
    port_a = await stale.listen()
    await env.server.bot_say("Bot", "PRIVMSG", "tester",
                             ctcp(f'DCC SEND "Film A.mkv" {LOCALHOST_INT} {port_a} {len(da)}'))
    await env.wait_for(lambda: any("altro pacchetto" in line for line in env.logs))
    assert b.state == State.REQUESTED and b.queue_position is None
    # then B's real offer, with a slightly different name (spaces instead of underscores)
    good = FakeDccSender(db)
    port_b = await good.listen()
    await env.server.bot_say("Bot", "PRIVMSG", "tester",
                             ctcp(f'DCC SEND "Film B.mkv" {LOCALHOST_INT} {port_b} {len(db)}'))
    await env.wait_state(b, State.DONE)
    assert (env.dl / "Film B.mkv").read_bytes() == db
    assert not (env.dl / "Film A.mkv").exists() and not (env.dl / "Film A.mkv.part").exists()
    assert stale.sent == 0
    stale.close()
    good.close()


async def test_unattributed_different_offer_is_accepted_with_warning(env):
    from fakes import LOCALHOST_INT, FakeDccSender
    from xdccmule.core.irc.protocol import ctcp
    env.server.channel_nicks[CHAN] = ["Bot"]
    data = payload_of(10_000)
    m = await env.manager()
    item = m.add(pack_for("Bot", data, filename="atteso.bin"))
    await env.wait_state(item, State.REQUESTED)
    sender = FakeDccSender(data)
    port = await sender.listen()
    await env.server.bot_say("Bot", "PRIVMSG", "tester",
                             ctcp(f"DCC SEND diverso.bin {LOCALHOST_INT} {port} {len(data)}"))
    await env.wait_state(item, State.DONE)
    assert any("il bot offre diverso.bin invece di atteso.bin" in line for line in env.logs)
    sender.close()



# ---------------------------------------------------------------- bot queue texts


async def _scripted(env, text, **kw):
    """A hand-driven bot: request, then the bot answers ``text``."""
    env.server.channel_nicks[CHAN] = ["Bot"]
    m = await env.manager(**kw)
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.REQUESTED)
    await env.server.bot_say("Bot", "NOTICE", "tester", text)
    return m, item


@pytest.mark.parametrize("text", [
    "** All Slots Full, Main queue of size 20 is Full, Try Again Later",
    "** Queue is full, try again later"])
async def test_full_bot_queue_is_error(env, text):
    m, item = await _scripted(env, text)
    await env.wait_state(item, State.ERROR)
    assert item.error == text


async def test_removed_from_bot_queue_is_error(env):
    bot = FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=2)
    m = await env.manager()
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    await env.server.bot_say("Bot", "NOTICE", "tester",
                             "** You have been queued for 60 minutes, giving up")
    await env.wait_state(item, State.ERROR)
    assert "giving up" in item.error
    bot.release()


async def test_bot_queue_wait_is_capped(env):
    bot = FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=5)
    m = await env.manager(bot_queue_timeout=0.4)
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    await env.wait_state(item, State.ERROR)
    assert item.error == "in coda dal bot da troppo tempo"
    assert await env.server.wait_received("PRIVMSG Bot :xdcc remove #1")
    bot.release()


# ---------------------------------------------------------------- same file, two bots


async def test_same_filename_from_two_bots_waits(env):
    data = payload_of(30_000)
    uno = FakeXdccBot(env.server, "Uno", payload=data, filename="same.bin", queue_position=1)
    FakeXdccBot(env.server, "Due", payload=data, filename="same.bin")
    m = await env.manager()
    i1 = m.add(pack_for("Uno", data, filename="same.bin"))
    i2 = m.add(pack_for("Due", data, filename="Same_bin"))
    await env.wait_state(i1, State.BOT_QUEUE)
    await asyncio.sleep(0.2)
    assert i2.state == State.WAITING                    # same name: no second run
    uno.release()
    await env.wait_state(i1, State.DONE)
    await env.wait_state(i2, State.DONE)
    assert (env.dl / "same.bin").read_bytes() == data
    assert not list(env.dl.glob("*.part"))


async def test_offer_on_a_part_in_use_goes_back_to_waiting(env):
    d1, d2 = payload_of(200_000, 1), payload_of(50_000, 2)
    uno = FakeXdccBot(env.server, "Uno", payload=d1, filename="same.bin", hold_after=40_000)
    due = FakeXdccBot(env.server, "Due", payload=d2, filename="same.bin")
    m = await env.manager()
    i1 = m.add(pack_for("Uno", d1, filename="a.mkv"))
    await env.wait_for(lambda: i1.state == State.DOWNLOADING and i1.received >= 40_000)
    i2 = m.add(pack_for("Due", d2, filename="b.mkv"))
    await env.wait_for(lambda: State.REQUESTED in env.history.get(i2.id, []) and i2.state == State.WAITING)
    await asyncio.sleep(0.2)
    assert i2.state == State.WAITING and len(due.requests) == 1      # not restarted in a loop
    assert (env.dl / "same.bin.part").stat().st_size == 40_000      # untouched by the second run
    uno.unhold()
    await env.wait_state(i1, State.DONE)
    await env.wait_state(i2, State.DONE)
    assert (env.dl / "same.bin").read_bytes() == d1
    assert (env.dl / "same (1).bin").read_bytes() == d2


async def test_remove_keeps_a_part_another_run_uses(env):
    data = payload_of(100_000)
    uno = FakeXdccBot(env.server, "Uno", payload=data, filename="same.bin", hold_after=20_000)
    FakeXdccBot(env.server, "Due", payload=data, channels=["#altro"])
    m = await env.manager()
    i1 = m.add(pack_for("Uno", data, filename="same.bin"))
    await env.wait_for(lambda: i1.state == State.DOWNLOADING and i1.received >= 20_000)
    i2 = m.add(pack_for("Due", data, filename="altro.bin"))
    await env.wait_state(i2, State.ERROR)
    i2.part_file = str(env.dl / "same.bin.part")       # an old attempt of the same file
    m.remove(i2.id, delete_partial=True)
    assert (env.dl / "same.bin.part").exists()
    uno.unhold()
    await env.wait_state(i1, State.DONE)
    assert (env.dl / "same.bin").read_bytes() == data


# ---------------------------------------------------------------- IRC drop during DCC


async def test_irc_disconnect_does_not_stop_a_running_transfer(env):
    data = payload_of(150_000)
    bot = FakeXdccBot(env.server, "Bot", payload=data, hold_after=30_000)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_for(lambda: item.state == State.DOWNLOADING and item.received >= 30_000)
    env.server.client("tester").writer.close()
    async with asyncio.timeout(3):                    # logs do not wake wait_for: poll
        while not any("disconnesso" in line for line in env.logs):
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    assert item.state == State.DOWNLOADING
    bot.unhold()
    await env.wait_state(item, State.DONE)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_stop_right_after_disconnect_stays_stopped(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager(retry_delays=(0.05,))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    m._on_net_event("Finta", "disconnected", {"reason": "prova"})   # fail_reason set, task cancelled
    m.stop(item.id)                                                  # ...and the user stops it
    await asyncio.sleep(0.3)
    assert item.state == State.STOPPED and item.error == ""


# ---------------------------------------------------------------- automatic retries


async def test_temporary_error_is_retried_and_resumes(env):
    data = payload_of(200_000)
    bot = FakeXdccBot(env.server, "Bot", payload=data, drop_after=50_000, support_resume=True)
    m = await env.manager(retry_delays=(0.2, 0.2, 0.2))
    item = m.add(pack_for("Bot", data))
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    assert item.error == "nuovo tentativo tra 1 s (1/3): trasferimento interrotto"
    await env.wait_state(item, State.DONE)
    assert bot.requests == [1, 1]
    assert (env.dl / "file.bin").read_bytes() == data
    assert item.error == ""


async def test_retries_give_up_after_the_last_attempt(env):
    env.server.channel_nicks[CHAN] = ["Muto"]
    m = await env.manager(offer_timeout=0.2, retry_delays=(0.05, 0.05))
    item = m.add(pack_for("Muto", b"abc"))
    await env.wait_for(lambda: item.state == State.ERROR, timeout=5)
    assert item.error == "il bot non ha risposto"
    assert env.server.received.count("PRIVMSG Muto :xdcc send #1") == 3
    m.resume(item.id)                                  # manual retry: a fresh counter
    await env.wait_for(lambda: env.server.received.count("PRIVMSG Muto :xdcc send #1") == 5, timeout=5)


async def test_permanent_error_is_not_retried(env):
    bot = FakeXdccBot(env.server, "Bot", packs={})
    m = await env.manager(retry_delays=(0.05, 0.05, 0.05))
    item = m.add(pack_for("Bot", b"x" * 10, number=7))
    await env.wait_state(item, State.ERROR)
    await asyncio.sleep(0.3)
    assert item.state == State.ERROR and bot.requests == [7]


async def test_stop_cancels_a_pending_retry(env):
    data = payload_of(100_000)
    bot = FakeXdccBot(env.server, "Bot", payload=data, drop_after=20_000)
    m = await env.manager(retry_delays=(0.3,))
    item = m.add(pack_for("Bot", data))
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    m.stop(item.id)
    assert item.state == State.STOPPED and item.error == ""
    await asyncio.sleep(0.5)
    assert item.state == State.STOPPED and bot.requests == [1]


# ---------------------------------------------------------------- folders and offers


async def test_download_dir_change_keeps_resume_in_old_folder(env):
    data = payload_of(200_000)
    FakeXdccBot(env.server, "Bot", payload=data, drop_after=50_000, support_resume=True)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    env.settings.download_dir = str(env.tmp / "nuova")
    m.resume(item.id)
    await env.wait_state(item, State.DONE)
    assert any("DCC RESUME file.bin" in line and " 50000" in line for line in env.server.received)
    assert (env.dl / "file.bin").read_bytes() == data
    assert item.final_file == str(env.dl / "file.bin")
    assert not (env.tmp / "nuova" / "file.bin").exists()


async def test_zero_size_offer_is_rejected(env):
    from fakes import LOCALHOST_INT
    from xdccmule.core.irc.protocol import ctcp
    env.server.channel_nicks[CHAN] = ["Bot"]
    env.dl.mkdir(parents=True)
    part = env.dl / "file.bin.part"
    part.write_bytes(b"y" * 5000)
    m = await env.manager()
    item = m.add(pack_for("Bot", b"z" * 9000))
    await env.wait_state(item, State.REQUESTED)
    await env.server.bot_say("Bot", "PRIVMSG", "tester", ctcp(f"DCC SEND file.bin {LOCALHOST_INT} 4000 0"))
    await env.wait_state(item, State.ERROR)
    assert item.error == "offerta non valida (dimensione 0)"
    assert part.read_bytes() == b"y" * 5000
    assert not (env.dl / "file.bin").exists()


async def test_restart_without_autostart_clears_error(env):
    env.settings.autostart_queue = False
    item = DownloadItem(id="x1", pack=pack_for("Bot", b"abc"), state=State.ERROR, total=3,
                        error="trasferimento interrotto")
    env.queue_path.write_text(json.dumps({"version": 1, "items": [
        {**dataclasses.asdict(item), "state": item.state.value}]}), encoding="utf-8")
    m = await env.manager()
    [loaded] = m.items()
    assert loaded.state == State.STOPPED and loaded.error == ""


# ---------------------------------------------------------------- v1.1 settings


def pack_in(bot: str, data: bytes, category: str, filename: str = "file.bin") -> Pack:
    return dataclasses.replace(pack_for(bot, data, filename=filename), category=category)


async def test_speed_limit_slows_transfer(env):
    env.settings.speed_limit_kbps = 20                 # 20 KB/s: 1 s burst, then 20 KB more
    data = payload_of(40 * 1024)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    loop = asyncio.get_running_loop()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DOWNLOADING)
    t0 = loop.time()
    await env.wait_state(item, State.DONE, timeout=5)
    assert loop.time() - t0 >= 0.7
    assert (env.dl / "file.bin").read_bytes() == data


async def test_speed_limit_change_applies_during_transfer(env):
    env.settings.speed_limit_kbps = 4                  # 400 KB would take ~100 s
    data = payload_of(400 * 1024)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DOWNLOADING)
    await asyncio.sleep(0.3)
    assert item.state == State.DOWNLOADING
    env.settings.speed_limit_kbps = 0                  # limit removed: finishes right away
    await env.wait_state(item, State.DONE, timeout=3)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_dest_dir_per_item_persisted(env):
    data = payload_of(20_000)
    FakeXdccBot(env.server, "Bot", payload=data, queue_position=1)
    other = env.tmp / "altrove"
    m = await env.manager()
    item = m.add(pack_for("Bot", data), dest_dir=str(other))
    assert item.dest_dir == str(other)
    await env.wait_state(item, State.BOT_QUEUE)
    await m.shutdown()
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))
    assert saved["items"][0]["dest_dir"] == str(other)
    m2 = await env.manager()
    [loaded] = m2.items()
    assert loaded.dest_dir == str(other)
    await env.wait_state(loaded, State.BOT_QUEUE)
    env.server.bots["bot"].release()
    await env.wait_state(loaded, State.DONE)
    assert (other / "file.bin").read_bytes() == data
    assert loaded.final_file == str(other / "file.bin")
    assert not (env.dl / "file.bin").exists()


async def test_add_without_dest_dir_uses_settings(env):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    assert item.dest_dir == ""
    await env.wait_state(item, State.DONE)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_old_queue_without_dest_dir_loads(env):
    env.settings.autostart_queue = False
    item = DownloadItem(id="x1", pack=pack_for("Bot", b"abc"), state=State.STOPPED, total=3)
    entry = {**dataclasses.asdict(item), "state": item.state.value}
    del entry["dest_dir"]
    env.queue_path.write_text(json.dumps({"version": 1, "items": [entry]}), encoding="utf-8")
    m = await env.manager()
    [loaded] = m.items()
    assert loaded.id == "x1" and loaded.dest_dir == ""


async def test_auto_retry_off_goes_to_error(env):
    env.settings.auto_retry = False
    data = payload_of(100_000)
    bot = FakeXdccBot(env.server, "Bot", payload=data, drop_after=20_000)
    m = await env.manager(retry_delays=(0.05, 0.05))
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error == "trasferimento interrotto"
    await asyncio.sleep(0.3)
    assert item.state == State.ERROR and bot.requests == [1]


async def test_offer_timeout_from_settings(env):
    env.server.channel_nicks[CHAN] = ["Muto"]
    opts = {k: v for k, v in FAST.items() if k != "offer_timeout"}
    m = DownloadManager(env.archive, env.settings, env.queue_path, env.make_pool(),
                        env.on_change, env.logs.append, **opts)
    env.managers.append(m)
    await m.start()
    env.settings.offer_timeout = 0.2                   # read when the request is sent
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    item = m.add(pack_for("Muto", b"abc"))
    await env.wait_state(item, State.ERROR, timeout=2)
    assert item.error == "il bot non ha risposto"
    assert loop.time() - t0 < 1.5


async def test_category_subfolder_on_done(env):
    env.settings.category_subfolders = True
    data = payload_of(10_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_in("Bot", data, "Serie Tv"))
    await env.wait_state(item, State.DONE)
    target = env.dl / "Serie Tv" / "file.bin"
    assert target.read_bytes() == data
    assert item.final_file == str(target)
    assert not (env.dl / "file.bin").exists()
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))
    assert saved["items"][0]["final_file"] == str(target)


async def test_category_subfolder_never_overwrites(env):
    env.settings.category_subfolders = True
    data = payload_of(10_000)
    (env.dl / "Film").mkdir(parents=True)
    (env.dl / "Film" / "file.bin").write_bytes(b"vecchio")
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_in("Bot", data, "Film"))
    await env.wait_state(item, State.DONE)
    assert (env.dl / "Film" / "file.bin").read_bytes() == b"vecchio"
    assert (env.dl / "Film" / "file (1).bin").read_bytes() == data
    assert item.final_file == str(env.dl / "Film" / "file (1).bin")


async def test_category_subfolders_off_keeps_flat(env):
    data = payload_of(10_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_in("Bot", data, "Serie Tv"))
    await env.wait_state(item, State.DONE)
    assert (env.dl / "file.bin").read_bytes() == data
    assert not (env.dl / "Serie Tv").exists()


async def test_category_subfolder_hostile_name_stays_inside(env):
    env.settings.category_subfolders = True
    d1, d2, d3 = payload_of(8_000, 1), payload_of(9_000, 2), payload_of(7_000, 3)
    FakeXdccBot(env.server, "Uno", payload=d1, filename="a.bin")
    FakeXdccBot(env.server, "Due", payload=d2, filename="b.bin")
    FakeXdccBot(env.server, "Tre", payload=d3, filename="c.bin")
    m = await env.manager()
    i1 = m.add(pack_in("Uno", d1, "../x", filename="a.bin"))
    i2 = m.add(pack_in("Due", d2, "", filename="b.bin"))
    i3 = m.add(pack_in("Tre", d3, "..", filename="c.bin"))
    for it in (i1, i2, i3):
        await env.wait_state(it, State.DONE)
    assert (env.dl / "x" / "a.bin").read_bytes() == d1
    assert (env.dl / "b.bin").read_bytes() == d2
    assert (env.dl / "c.bin").read_bytes() == d3
    assert not (env.tmp / "x").exists()
    for it in (i1, i2, i3):
        assert Path(it.final_file).resolve().is_relative_to(env.dl.resolve())


async def test_category_move_failure_keeps_file(env, monkeypatch):
    env.settings.category_subfolders = True
    data = payload_of(6_000)
    env.dl.mkdir(parents=True)
    (env.dl / "Film").write_text("non una cartella")    # mkdir fails: keep the file in place
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_in("Bot", data, "Film"))
    await env.wait_state(item, State.DONE)
    assert (env.dl / "file.bin").read_bytes() == data
    assert item.final_file == str(env.dl / "file.bin")


async def test_on_done_called_once(env):
    done: list[DownloadItem] = []
    data = payload_of(10_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager(on_done=done.append)
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    await asyncio.sleep(0.1)
    assert done == [item]
    assert done[0].state == State.DONE and done[0].final_file


async def test_on_done_exception_does_not_break_manager(env):
    def boom(_item):
        raise RuntimeError("rotto")

    d1, d2 = payload_of(5_000, 1), payload_of(6_000, 2)
    FakeXdccBot(env.server, "Uno", payload=d1, filename="a.bin")
    FakeXdccBot(env.server, "Due", payload=d2, filename="b.bin")
    m = await env.manager(on_done=boom)
    i1 = m.add(pack_for("Uno", d1, filename="a.bin"))
    await env.wait_state(i1, State.DONE)
    i2 = m.add(pack_for("Due", d2, filename="b.bin"))
    await env.wait_state(i2, State.DONE)


async def test_corrupt_segment_skips_only_that_item(env):
    good = {"id": "ok", "pack": {**pack_for("Bot", b"x" * 1000).__dict__}, "state": "in attesa",
            "total": 1000, "part_file": str(env.tmp / "a.part")}
    bad = {"id": "ko", "pack": {**pack_for("Bot2", b"x" * 1000, filename="b.mkv").__dict__},
           "state": "in attesa", "total": 1000, "part_file": str(env.tmp / "b.part"),
           "segments": [{"index": 0, "start": 0, "end": "rotto"}]}
    env.queue_path.write_text(json.dumps({"version": 1, "items": [bad, good]}), encoding="utf-8")
    m = await env.manager(start=False)
    m._load()
    assert [i.id for i in m.items()] == ["ok"]
    assert any("ignorato" in line for line in env.logs)


# ---------------------------------------------------------------- IRC session limit

SESSION_REASON = ("il server accetta poche connessioni dal tuo indirizzo: "
                  "forse xdccMule è aperto anche su un altro dispositivo")


async def test_session_limit_error_shows_italian_state_and_waits_300s(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager(retry_delays=(0.05, 0.05, 0.05))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    m._on_net_event("Finta", "server_text", {"text": "Closing Link: 1.2.3.4 (Session limit exceeded)"})
    m._on_net_event("Finta", "disconnected", {"reason": "Closing Link: x (Session limit exceeded)"})
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    assert item.error == f"nuovo tentativo tra 300 s (1/3): {SESSION_REASON}"
    assert any("Session limit exceeded" in line for line in env.logs)
    assert m._retry_timers[item.id].when() - asyncio.get_running_loop().time() > 290
    m.stop(item.id)


async def test_session_limit_in_disconnect_reason_alone_is_recognised(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager(retry_delays=(0.05,))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    m._on_net_event("finta", "disconnected", {"reason": "Too many connections from your IP"})
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    assert SESSION_REASON in item.error and "300 s" in item.error
    m.stop(item.id)


async def test_session_limit_on_another_network_does_not_touch_the_item(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager(retry_delays=(0.05,))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    m._on_net_event("Altra", "server_text", {"text": "Session limit exceeded"})
    m._on_net_event("Altra", "disconnected", {"reason": "Session limit exceeded"})
    await asyncio.sleep(0.1)
    assert item.state == State.BOT_QUEUE and item.error == ""
    m.stop(item.id)


async def test_normal_disconnect_keeps_the_usual_delay(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager(retry_delays=(0.05,))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    m._on_net_event("Finta", "disconnected", {"reason": "Connection reset"})
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    assert item.error == "nuovo tentativo tra 1 s (1/1): connessione al server persa"
    m.stop(item.id)


async def test_bot_text_does_not_trigger_session_limit(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    m = await env.manager(retry_delays=(0.05,))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(item, State.BOT_QUEUE)
    m._on_net_event("Finta", "bot_text", {"bot": "Bot", "text": "session limit: too many connections"})
    m._on_net_event("Finta", "disconnected", {"reason": "Connection reset"})
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    assert "300 s" not in item.error and SESSION_REASON not in item.error
    m.stop(item.id)


async def test_session_limit_refusal_at_registration_is_recognised(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc")
    env.server.refuse_with = "Closing Link: 1.2.3.4 (Session limit exceeded)"
    m = await env.manager(retry_delays=(0.05, 0.05, 0.05))
    item = m.add(pack_for("Bot", b"abc"))
    await env.wait_for(lambda: item.state == State.WAITING and item.error)
    assert item.error == f"nuovo tentativo tra 300 s (1/3): {SESSION_REASON}"
    assert m._retry_timers[item.id].when() - asyncio.get_running_loop().time() > 290
    m.stop(item.id)


async def test_cooldown_holds_every_item_of_the_network(env):
    FakeXdccBot(env.server, "Bot", payload=b"abc", queue_position=3)
    FakeXdccBot(env.server, "Bot2", payload=b"abc", filename="due.bin", queue_position=3)
    m = await env.manager(retry_delays=(0.05, 0.05, 0.05))
    a = m.add(pack_for("Bot", b"abc"))
    await env.wait_state(a, State.BOT_QUEUE)
    m._on_net_event("Finta", "disconnected", {"reason": "Session limit exceeded"})
    await env.wait_for(lambda: a.state == State.WAITING and a.error)
    connects = len([r for r in env.server.received if r.startswith("NICK")])
    b = m.add(pack_for("Bot2", b"abc", filename="due.bin"))                     # added during the cooldown
    await asyncio.sleep(0.3)
    assert b.state == State.WAITING and SESSION_REASON in b.error and " s: " in b.error
    assert a.state == State.WAITING and SESSION_REASON in a.error
    assert len([r for r in env.server.received if r.startswith("NICK")]) == connects   # no reconnect
    m._retry_due(a.id)                                       # its own timer fires early: still held
    assert a.state == State.WAITING
    m._cooldown_over("finta")                                # deadline reached
    m._retry_due(a.id)
    await env.wait_state(a, State.BOT_QUEUE)
    await env.wait_state(b, State.BOT_QUEUE)
    m.stop(a.id)
    m.stop(b.id)


@pytest.mark.parametrize("text", [
    "Closing Link: 1.2.3.4 (Too many host connections (local))",
    "Closing Link: 1.2.3.4 (Too many host connections (global))",
    "Closing Link: 1.2.3.4 (Too many user connections (global))",
    "ERROR :Closing link: (u@1.2.3.4) [No more connections allowed from your host via this "
    "connect class (local)]",
])
def test_session_limit_wording_of_real_servers(text):
    # Hybrid/Solanum/Rizon and InspIRCd
    from xdccmule.core.downloads import is_session_limit
    assert is_session_limit(text)
    assert is_session_limit(text.upper())


def test_ordinary_disconnects_are_not_a_session_limit():
    from xdccmule.core.downloads import is_session_limit
    for text in ("Connection reset by peer", "Ping timeout: 240 seconds",
                 "Closing Link: 1.2.3.4 (K-Lined)", "Quit: bye"):
        assert not is_session_limit(text)
