import asyncio
import dataclasses
import json

import pytest

from fakes import FakeXdccBot, net_for
from xdccmule.core.archive import ArchiveStore
from xdccmule.core.downloads import DownloadItem, DownloadManager, State
from xdccmule.core.models import Channel
from xdccmule.core.netpool import NetworkPool
from xdccmule.core.search import Pack
from xdccmule.core.settings import Settings

CHAN = "#chan"
FAST = dict(offer_timeout=2.0, accept_timeout=0.3, join_timeout=2.0)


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


async def test_resume_not_accepted_restarts_from_zero(env):
    data = payload_of(80_000)
    env.dl.mkdir(parents=True)
    (env.dl / "file.bin.part").write_bytes(b"\xff" * 30_000)     # garbage, must be discarded
    FakeXdccBot(env.server, "Bot", payload=data, support_resume=False)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert any("DCC RESUME" in line for line in env.server.received)
    assert (env.dl / "file.bin").read_bytes() == data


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
    monkeypatch.setattr(downloads, "receive_active", broken)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error.startswith("errore di scrittura")
    # the scheduler survives: another download still runs
    monkeypatch.undo()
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
    pool.acquire(net.name)
    conn = await pool.get(net)
    pool.release(net.name)
    await asyncio.sleep(0.3)
    assert not conn.connected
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
