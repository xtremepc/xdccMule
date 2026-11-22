"""Multi-source downloads: pieces from several fake bots, checks, rebalancing, restart."""
import asyncio
import json
import os

import pytest

from fakes import FakeXdccBot, net_for
from test_downloads import Env
from xdccmule.core.archive import ArchiveStore
from xdccmule.core.downloads import ERR_NO_RESUME, State
from xdccmule.core.models import Channel
from xdccmule.core.multisource import ERR_MISMATCH, mismatch_victim, source_key
from xdccmule.core.search import Pack
from xdccmule.core.segments import Segment

CHAN = "#chan"
SPLIT = 128 * 1024                 # MIN_SPLIT for the tests (2 × SPLIT ≥ what can be split)
SLOW = 0.004                       # seconds per 4 KB chunk: about 1 MB/s
MS = dict(offer_timeout=2.0, accept_timeout=0.5, join_timeout=2.0, retry_delays=(),
          min_split=SPLIT)


def pack_of(bot: str, data: bytes, filename: str = "film.mkv", number: int = 1) -> Pack:
    return Pack(network="Finta", channel=CHAN, category="", bot=bot, number=number,
                size_text="2M", size_bytes=len(data), filename=filename, restricted=False)


class MultiEnv(Env):
    def __init__(self, server, tmp_path):
        super().__init__(server, tmp_path)
        net = net_for(server)
        net.channels = [Channel(name=CHAN, list_url="http://liste.finte/", category="",
                                restricted=False)]
        self.archive = ArchiveStore(tmp_path / "archive.json")
        self.archive.save([net])
        self.found: list[Pack] = []
        self.searches: list[str] = []

    async def search(self, targets, query, timeout, on_packs, on_outcome):
        self.searches.append(query)
        on_packs(list(self.found))

    async def manager(self, **kw):
        opts = dict(MS, search_fn=self.search)
        opts.update(kw)
        return await super().manager(**opts)


@pytest.fixture
async def env(fake_server, tmp_path):
    e = MultiEnv(fake_server, tmp_path)
    yield e
    await e.close()


def parts_of(env) -> list[str]:
    return sorted(p.name for p in env.dl.glob("*.part*"))


async def test_two_sources_split_and_assemble(env):
    data = os.urandom(2_000_000)
    a = FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW)
    b = FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", chunk_delay=SLOW,
                    support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert a.senders[0].sent > 0 and b.senders[0].sent > 0
    assert len(item.segments) >= 2
    assert parts_of(env) == []                        # .part.1 joined and deleted
    assert item.received == item.total == len(data)
    assert [p.bot for p in item.sources] == ["WG|Uno", "XX|Due"]
    assert any("DCC RESUME film.mkv" in line for line in env.server.received)
    assert env.searches == ["film"]
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))["items"][0]
    assert saved["segments"] and saved["sources"][1]["bot"] == "XX|Due"


async def test_three_sources_prefers_other_groups(env):
    env.settings.max_sources = 3
    data = os.urandom(3_000_000)
    bots = {name: FakeXdccBot(env.server, name, payload=data, filename="film.mkv",
                              chunk_delay=SLOW, support_resume=True)
            for name in ("WG|Uno", "WG|Due", "XX|Tre", "YY|Quattro")}
    env.found = [pack_of(n, data) for n in ("WG|Due", "XX|Tre", "YY|Quattro")]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert bots["WG|Due"].requests == []             # same group as the primary: not used
    assert bots["XX|Tre"].requests and bots["YY|Quattro"].requests
    assert parts_of(env) == []


async def test_rebalance_when_source_finishes(env):
    data = os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=0.02)
    fast = FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv",
                       chunk_delay=0.0005, support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert len(fast.requests) >= 2                   # took half of what the slow one had left
    assert len(item.segments) >= 3
    seg0 = next(s for s in item.segments if s.index == 0)
    assert seg0.end < len(data) // 2                 # the slow primary's piece was split again


async def test_source_with_different_content_is_dropped(env):
    data = os.urandom(2_000_000)
    other = os.urandom(len(data))
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    FakeXdccBot(env.server, "XX|Due", payload=other, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=15)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert item.failed_sources == [f"{source_key(pack_of('XX|Due', data))}: {ERR_MISMATCH}"]
    assert parts_of(env) == []


async def test_primary_never_dropped_on_mismatch(env):
    """The primary sends other bytes than the extra source: the primary's file wins."""
    data = os.urandom(2_000_000)
    other = os.urandom(len(data))
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    FakeXdccBot(env.server, "XX|Due", payload=other, filename="film.mkv", chunk_delay=0.0005,
                support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=15)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert all("WG|Uno" not in f for f in item.failed_sources)
    assert any("XX|Due" in f and ERR_MISMATCH in f for f in item.failed_sources)


def test_mismatch_victim_spares_the_primary():
    a = Segment(0, 0, 10, source="P")
    b = Segment(1, 10, 20, source="X")
    assert mismatch_victim(a, b, "P") is b
    assert mismatch_victim(b, Segment(2, 20, 30, source="P"), "P") is b    # prev side dropped
    c = Segment(3, 20, 30, source="Y")
    assert mismatch_victim(b, c, "P") is c                                  # the following one


async def test_source_without_resume_is_dropped_or_used_for_zero(env):
    data = os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    nores = FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv",
                        support_resume=False)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert nores.requests == [1]
    assert item.failed_sources == [f"Finta/XX|Due/#1: {ERR_NO_RESUME}"]
    assert parts_of(env) == []


async def test_extra_source_in_bot_queue_does_not_block(env):
    data = os.urandom(1_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=0.001)
    FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", queue_position=4,
                support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert State.BOT_QUEUE not in env.history[item.id]
    assert await env.server.wait_received("PRIVMSG XX|Due :xdcc remove #1", timeout=2)


async def test_primary_fails_others_finish(env):
    data = os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW,
                drop_after=600_000)
    FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", chunk_delay=0.001,
                support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert any(f.startswith("Finta/WG|Uno/#1: ") for f in item.failed_sources)


async def test_restart_resumes_all_segments(env):
    env.settings.max_sources = 3
    data = os.urandom(3_000_000)
    for name in ("WG|Uno", "XX|Due", "YY|Tre"):
        FakeXdccBot(env.server, name, payload=data, filename="film.mkv", chunk_delay=SLOW,
                    support_resume=True)
    env.found = [pack_of("XX|Due", data), pack_of("YY|Tre", data)]
    m1 = await env.manager()
    item = m1.add(pack_of("WG|Uno", data))

    def running() -> bool:
        segs = item.segments
        return len(segs) >= 3 and all(s.received > 100_000 for s in segs)
    await env.wait_for(running, timeout=10)
    await m1.shutdown()
    await env.pools[0].close_all()
    sizes = {s.index: (env.dl / ("film.mkv.part" + (f".{s.index}" if s.index else ""))).stat().st_size
             for s in item.segments}
    starts = {s.index: s.start for s in item.segments}
    assert all(0 < n < len(data) for n in sizes.values())
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))["items"][0]
    assert len(saved["segments"]) == len(sizes)
    raw = json.loads(env.queue_path.read_text(encoding="utf-8"))
    for seg in raw["items"][0]["segments"]:              # the saved counts may lag or lie:
        seg["received"] += 50_000                        # the files on disk are the truth
        seg["state"] = "active"
    env.queue_path.write_text(json.dumps(raw), encoding="utf-8")
    env.server.received.clear()

    m2 = await env.manager()
    [again] = m2.items()
    assert {s.index: s.received for s in again.segments} == {
        i: min(n, s.end - s.start + 64 * 1024) for i, n in sizes.items()
        for s in again.segments if s.index == i}
    await env.wait_state(again, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    resumed = " ".join(line for line in env.server.received if "DCC RESUME" in line)
    for i, n in sizes.items():
        assert f" {starts[i] + n}" in resumed          # every piece resumed from its own file
    assert parts_of(env) == []


async def test_stop_closes_all_and_delete_partial_removes_all_parts(env):
    env.settings.max_sources = 3
    data = os.urandom(3_000_000)
    bots = [FakeXdccBot(env.server, name, payload=data, filename="film.mkv", chunk_delay=SLOW,
                        support_resume=True) for name in ("WG|Uno", "XX|Due", "YY|Tre")]
    env.found = [pack_of("XX|Due", data), pack_of("YY|Tre", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_for(lambda: len(item.segments) >= 3 and all(s.received > 0 for s in item.segments),
                       timeout=10)
    m.stop(item.id)
    assert item.state == State.STOPPED
    await asyncio.sleep(0.3)
    sizes = {p.name: p.stat().st_size for p in env.dl.glob("*.part*")}
    assert len(sizes) >= 3
    await asyncio.sleep(0.3)
    assert {p.name: p.stat().st_size for p in env.dl.glob("*.part*")} == sizes   # nothing arrives
    assert m._extra == {}
    for bot in bots:
        for sender in bot.senders:
            await asyncio.wait_for(sender.wait_done(), 2)
    (env.dl / "film.mkv.part.9").write_bytes(b"x")       # stray pieces of older runs
    (env.dl / "film.mkv.part.unione").write_bytes(b"x")
    (env.dl / "film.mkv.part.note").write_bytes(b"x")    # not ours: kept
    m.remove(item.id, delete_partial=True)
    await asyncio.sleep(0.05)
    assert parts_of(env) == ["film.mkv.part.note"]


async def test_multi_source_off_behaves_like_single(env):
    env.settings.multi_source = False
    data = os.urandom(500_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv")
    extra = FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert env.searches == [] and extra.requests == []
    assert item.segments == [] and item.sources == []
    assert env.history[item.id] == [State.WAITING, State.CONNECTING, State.REQUESTED,
                                    State.DOWNLOADING, State.DONE]


async def test_no_other_sources_behaves_like_single(env):
    data = os.urandom(1_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=0.001)
    env.found = [pack_of("Altro", data, filename="altro.mkv")]     # not the same file
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert env.searches == ["film"]
    assert item.segments == [] and item.failed_sources == []
    assert env.history[item.id] == [State.WAITING, State.CONNECTING, State.REQUESTED,
                                    State.DOWNLOADING, State.DONE]


async def test_old_queue_without_multi_source_fields_loads(env):
    data = b"x" * 1000
    entry = {"id": "abc", "pack": {**pack_of("WG|Uno", data).__dict__}, "state": "fermato",
             "total": 1000, "received": 0}
    env.queue_path.write_text(json.dumps({"version": 1, "items": [entry]}), encoding="utf-8")
    m = await env.manager()
    [item] = m.items()
    assert item.segments == [] and item.sources == [] and item.failed_sources == []


async def test_extra_source_skips_a_bot_busy_with_another_item(env):
    film, altro = os.urandom(1_000_000), os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=film, filename="film.mkv", chunk_delay=0.002)
    busy = FakeXdccBot(env.server, "XX|Due", packs={1: ("film.mkv", film), 2: ("altro.mkv", altro)},
                       chunk_delay=SLOW, support_resume=True)
    env.found = [pack_of("XX|Due", film)]
    m = await env.manager()
    other = m.add(pack_of("XX|Due", altro, filename="altro.mkv", number=2))
    await env.wait_state(other, State.DOWNLOADING)
    item = m.add(pack_of("WG|Uno", film))
    await env.wait_state(item, State.DONE, timeout=10)
    assert other.state == State.DOWNLOADING           # still busy: never asked for film.mkv
    assert busy.requests == [2]
    assert (env.dl / "film.mkv").read_bytes() == film
    await env.wait_state(other, State.DONE, timeout=10)
    assert (env.dl / "altro.mkv").read_bytes() == altro


async def test_mismatched_source_is_not_asked_again_on_retry(env):
    data = os.urandom(1_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=0.002)
    bad = FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    key = source_key(pack_of("XX|Due", data))
    entry = {"id": "abc", "pack": {**pack_of("WG|Uno", data).__dict__}, "state": "errore",
             "total": len(data), "failed_sources": [f"{key}: {ERR_MISMATCH}"]}
    env.queue_path.write_text(json.dumps({"version": 1, "items": [entry]}), encoding="utf-8")
    m = await env.manager()
    [item] = m.items()
    await env.wait_state(item, State.DONE, timeout=10)
    assert bad.requests == []
    assert (env.dl / "film.mkv").read_bytes() == data


def test_blame_by_position_inside_a_piece():
    from xdccmule.core.multisource import blame, note_writer
    seg = Segment(1, 1000, 5000, received=4064)
    note_writer(seg, "X", 1000)
    note_writer(seg, "Y", 1300)                      # X failed at 1300, Y resumed there
    assert blame(seg, 1000, 1000 + 64) == {"X"}      # the head (compared with prev) is X's
    assert blame(seg, 5000, 5064) == {"Y"}           # the tail overlap is Y's
    note_writer(seg, "Z", 1200)                      # file cut at 1200: Y owns nothing now
    assert [k for k, _ in seg.writers] == ["X", "Z"]
    old = Segment(2, 0, 10, source="P")              # older queue: only the last source
    assert blame(old, 0, 10) == {"P"}


async def test_bad_source_half_piece_then_good_source_finishes(env):
    """X (other bytes) writes the head of a piece and drops; Y finishes it: X is blamed."""
    env.settings.max_sources = 2
    data = os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    FakeXdccBot(env.server, "XX|Due", payload=os.urandom(len(data)), filename="film.mkv",
                chunk_delay=SLOW, support_resume=True, drop_after=1_300_000)
    FakeXdccBot(env.server, "YY|Tre", payload=data, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    env.found = [pack_of("XX|Due", data), pack_of("YY|Tre", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=15)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert f"Finta/XX|Due/#1: {ERR_MISMATCH}" in item.failed_sources
    assert not any(f.startswith("Finta/YY|Tre/") for f in item.failed_sources)
    assert parts_of(env) == []


async def test_bad_source_half_piece_then_primary_finishes(env):
    data = os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    FakeXdccBot(env.server, "XX|Due", payload=os.urandom(len(data)), filename="film.mkv",
                chunk_delay=SLOW, support_resume=True, drop_after=1_300_000)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=15)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert f"Finta/XX|Due/#1: {ERR_MISMATCH}" in item.failed_sources
    assert not any(f.startswith("Finta/WG|Uno/") for f in item.failed_sources)


async def test_primary_disagreeing_with_itself_is_bounded(env):
    """Pieces from an earlier run hold other bytes than what the primary sends now."""
    from xdccmule.core.multisource import ERR_PRIMARY_CONFLICT
    old, new = os.urandom(1_000_000), os.urandom(1_000_000)
    bot = FakeXdccBot(env.server, "WG|Uno", payload=new, filename="film.mkv", support_resume=True)
    env.dl.mkdir(parents=True)
    part = env.dl / "film.mkv.part"
    part.write_bytes(old[:500_000 + 64 * 1024])         # piece 0 complete, other content
    key = source_key(pack_of("WG|Uno", new))
    segs = [{"index": 0, "start": 0, "end": 500_000, "received": 0, "source": key,
             "state": "done", "writers": [[key, 0]]},
            {"index": 1, "start": 500_000, "end": 1_000_000, "received": 0, "source": "",
             "state": "pending", "writers": []}]
    entry = {"id": "abc", "pack": {**pack_of("WG|Uno", new).__dict__}, "state": "in attesa",
             "total": len(new), "part_file": str(part), "segments": segs}
    env.queue_path.write_text(json.dumps({"version": 1, "items": [entry]}), encoding="utf-8")
    m = await env.manager()
    [item] = m.items()
    await env.wait_state(item, State.ERROR, timeout=10)
    assert item.error == ERR_PRIMARY_CONFLICT
    assert len(bot.requests) == 3                      # first try + 2 re-downloads, then stop
    assert item.failed_sources == []


async def _two_bots(env, data, delay=SLOW):
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv", chunk_delay=delay,
                support_resume=True)
    FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", chunk_delay=delay,
                support_resume=True)
    env.found = [pack_of("XX|Due", data)]


async def test_join_runs_off_the_event_loop_thread(env, monkeypatch):
    import threading
    import xdccmule.core.multisource as ms
    real, threads = ms.join_in_place, []

    def spy(*a):
        threads.append(threading.current_thread() is threading.main_thread())
        return real(*a)

    monkeypatch.setattr(ms, "join_in_place", spy)
    data = os.urandom(2_000_000)
    await _two_bots(env, data)
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=10)
    assert threads == [False]
    assert (env.dl / "film.mkv").read_bytes() == data
    assert parts_of(env) == []


async def test_join_failure_fails_item_then_retry_finishes(env, monkeypatch):
    import xdccmule.core.multisource as ms
    from xdccmule.core.multisource import ERR_JOIN
    real, calls = ms.join_in_place, []

    def once_broken(part0, segs, total):
        calls.append(1)
        if len(calls) == 1:
            with open(part0, "r+b") as f:             # cut and half appended, then disk full
                f.truncate(min(s.end for s in segs))
            raise OSError(28, "No space left on device")
        return real(part0, segs, total)

    monkeypatch.setattr(ms, "join_in_place", once_broken)
    data = os.urandom(2_000_000)
    await _two_bots(env, data)
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.ERROR, timeout=10)
    assert item.error.startswith(ERR_JOIN)
    assert not (env.dl / "film.mkv").exists()
    assert any(p.endswith(".part.1") for p in parts_of(env))
    m.resume(item.id)
    await env.wait_state(item, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data
    assert parts_of(env) == []


async def test_stop_during_join_waits_for_it_and_restart_finishes(env, monkeypatch):
    import threading
    import time
    import xdccmule.core.multisource as ms
    real = ms.join_in_place
    started, finished = threading.Event(), threading.Event()

    def slow(*a):
        started.set()
        time.sleep(0.4)
        real(*a)
        finished.set()

    monkeypatch.setattr(ms, "join_in_place", slow)
    data = os.urandom(2_000_000)
    await _two_bots(env, data)
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    async with asyncio.timeout(10):
        while not started.is_set():
            await asyncio.sleep(0.01)
    run = m._runs[item.id]
    m.stop(item.id)
    await asyncio.wait_for(asyncio.gather(run.task, return_exceptions=True), 3)
    assert finished.is_set()                          # the thread was awaited, not left running
    assert parts_of(env) == ["film.mkv.part"]
    await m.shutdown()
    monkeypatch.setattr(ms, "join_in_place", real)
    m2 = await env.manager()
    [again] = m2.items()
    m2.resume(again.id)
    await env.wait_state(again, State.DONE, timeout=10)
    assert (env.dl / "film.mkv").read_bytes() == data


async def test_extra_source_never_takes_a_bot_the_user_queued(env):
    """altro.mkv from XX|Due waits for a free slot: film.mkv must not use XX|Due meanwhile."""
    env.settings.max_parallel = 1
    film, altro = os.urandom(2_000_000), os.urandom(300_000)
    FakeXdccBot(env.server, "WG|Uno", payload=film, filename="film.mkv", chunk_delay=SLOW)
    bot = FakeXdccBot(env.server, "XX|Due", packs={1: ("film.mkv", film), 2: ("altro.mkv", altro)},
                      chunk_delay=SLOW, support_resume=True)
    env.found = [pack_of("XX|Due", film)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", film))
    other = m.add(pack_of("XX|Due", altro, filename="altro.mkv", number=2))
    assert other.state == State.WAITING
    await env.wait_state(item, State.DONE, timeout=10)
    assert item.segments == [] and 1 not in bot.requests
    await env.wait_state(other, State.DONE, timeout=10)
    assert bot.requests == [2]
    assert (env.dl / "film.mkv").read_bytes() == film
    assert (env.dl / "altro.mkv").read_bytes() == altro


async def test_extra_source_gives_the_bot_back_when_the_user_queues_it(env):
    """XX|Due serves a piece of film.mkv; the user queues altro.mkv from XX|Due: the extra
    source lets the bot go at once (not recorded as failed) and altro starts."""
    film, altro = os.urandom(3_000_000), os.urandom(300_000)
    FakeXdccBot(env.server, "WG|Uno", payload=film, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    bot = FakeXdccBot(env.server, "XX|Due", packs={1: ("film.mkv", film), 2: ("altro.mkv", altro)},
                      chunk_delay=SLOW * 3, support_resume=True)      # its piece takes ~4 s
    env.found = [pack_of("XX|Due", film)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", film))
    await env.wait_for(lambda: any(s.source.startswith("Finta/XX|Due/") and s.received > 50_000
                                   for s in item.segments), timeout=10)
    other = m.add(pack_of("XX|Due", altro, filename="altro.mkv", number=2))
    await env.wait_state(other, State.DOWNLOADING, timeout=1.5)
    assert item.state == State.DOWNLOADING            # film goes on with the primary
    assert ("finta", "xx|due") not in m._extra or m._extra[("finta", "xx|due")].item is not item
    await env.wait_state(other, State.DONE, timeout=10)
    await env.wait_state(item, State.DONE, timeout=15)
    assert (env.dl / "film.mkv").read_bytes() == film
    assert (env.dl / "altro.mkv").read_bytes() == altro
    assert item.failed_sources == []
    assert bot.requests[:2] == [1, 2]


async def test_small_file_skips_source_search(env):
    data = os.urandom(2 * SPLIT - 1)                 # too small to ever be split
    FakeXdccBot(env.server, "WG|Uno", payload=data, filename="film.mkv")
    extra = FakeXdccBot(env.server, "XX|Due", payload=data, filename="film.mkv", support_resume=True)
    env.found = [pack_of("XX|Due", data)]
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    await env.wait_state(item, State.DONE, timeout=5)
    assert env.searches == [] and extra.requests == []
    assert (env.dl / "film.mkv").read_bytes() == data


async def test_offer_without_a_piece_leaves_the_bot_queue(env, monkeypatch):
    """The extra source got its offer but nothing is left to give it: xdcc remove."""
    from xdccmule.core.multisource import MultiSource
    real, refused = MultiSource._take, []

    def take(self, key):
        if key.startswith("Finta/XX|Due/") and not refused:
            refused.append(key)
            return None
        return real(self, key)

    monkeypatch.setattr(MultiSource, "_take", take)
    data = os.urandom(2_000_000)
    await _two_bots(env, data)
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", data))
    assert await env.server.wait_received("PRIVMSG XX|Due :xdcc remove #1", timeout=5)
    await env.wait_state(item, State.DONE, timeout=10)
    assert refused and (env.dl / "film.mkv").read_bytes() == data


async def test_extra_source_waits_while_its_network_is_cooling(env):
    import time
    film = os.urandom(2_000_000)
    FakeXdccBot(env.server, "WG|Uno", payload=film, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    FakeXdccBot(env.server, "XX|Due", payload=film, filename="film.mkv", chunk_delay=SLOW,
                support_resume=True)
    m = await env.manager()
    item = m.add(pack_of("WG|Uno", film))
    await env.wait_state(item, State.DOWNLOADING)
    multi = m._runs[item.id].multi
    assert multi is not None and not multi.workers
    m._cooldown["finta"] = time.monotonic() + 300          # the server limited our sessions
    item.sources = [item.pack, pack_of("XX|Due", film)]
    multi.try_add()
    assert not multi.workers                                # no new connection while cooling
    assert item.sources[-1].bot == "XX|Due"                 # kept for later, not discarded
    m._cooldown.pop("finta")
    multi.try_add()
    assert multi.workers                                    # after the wait it is used
    await env.wait_state(item, State.DONE, timeout=15)
    assert (env.dl / "film.mkv").read_bytes() == film
