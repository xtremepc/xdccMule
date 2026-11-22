"""The Qt-free engine shared by the desktop bridge and the web server."""
import asyncio
import subprocess
import sys

from xdccmule.core.engine import LOG_BACKLOG, Engine
from xdccmule.core.models import Channel, Network
from xdccmule.core.news import News, NewsError


def make(tmp_path, search_fn=None, news_fn=None):
    return Engine(tmp_path / "d", tmp_path / "dl", search_fn=search_fn, news_fn=news_fn)


def record(engine):
    events = []
    engine.add_listener(lambda name, data: events.append((name, data)))
    return events


def named(events, name):
    return [d for n, d in events if n == name]


def test_core_engine_does_not_import_qt():
    """The web server runs where PySide6 is not installed."""
    code = ("import sys, xdccmule.core.engine; "
            "sys.exit(1 if any(m.split('.')[0] in ('PySide6', 'qasync') for m in sys.modules) else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


async def test_search_has_an_id_and_finishes(tmp_path):
    async def fn(targets, q, timeout, on_packs, on_outcome):
        on_packs([q]); on_outcome("o")
    e = make(tmp_path, fn)
    events = record(e)
    sid = e.start_search("x")
    second = e.start_search("y")
    assert isinstance(sid, int) and second > sid
    await asyncio.sleep(0.05)
    assert named(events, "packs_found") == [{"sid": second, "packs": ["y"]}]
    assert named(events, "list_outcome") == [{"sid": second, "outcome": "o"}]
    assert named(events, "search_finished") == [{"sid": second}]


async def test_superseded_search_is_dropped(tmp_path):
    gate = asyncio.Event()

    async def fn(targets, q, timeout, on_packs, on_outcome):
        if q == "old":
            try:
                await gate.wait()
            finally:
                on_packs(["stale"])
        else:
            on_packs(["new"])
    e = make(tmp_path, fn)
    events = record(e)
    e.start_search("old"); await asyncio.sleep(0.01)
    new = e.start_search("new"); await asyncio.sleep(0.05)
    assert named(events, "packs_found") == [{"sid": new, "packs": ["new"]}]
    assert named(events, "search_finished") == [{"sid": new}]


async def test_cancel_search_is_silent(tmp_path):
    async def fn(*a):
        await asyncio.sleep(10)
    e = make(tmp_path, fn)
    events = record(e)
    e.start_search("x"); await asyncio.sleep(0.01)
    e.cancel_search(); await asyncio.sleep(0.02)
    assert named(events, "search_finished") == []


async def test_search_error_is_logged(tmp_path):
    async def fn(*a):
        raise RuntimeError("boom")
    e = make(tmp_path, fn)
    events = record(e)
    sid = e.start_search("x"); await asyncio.sleep(0.05)
    assert named(events, "log") == [{"line": "[Ricerca] errore: boom"}]
    assert named(events, "search_finished") == [{"sid": sid}]


async def test_two_listeners_and_detach(tmp_path):
    async def fn(targets, q, timeout, on_packs, on_outcome):
        on_packs([q])
    e = make(tmp_path, fn)
    a, b = [], []
    e.add_listener(lambda n, d: a.append(n))
    detach = e.add_listener(lambda n, d: b.append(n))
    e.start_search("x"); await asyncio.sleep(0.05)
    assert a == b == ["packs_found", "search_finished"]
    detach()
    detach()                                  # detaching twice is harmless
    e.emit_log("riga")
    assert a[-1] == "log" and b == ["packs_found", "search_finished"]


async def test_failing_listener_does_not_block_others(tmp_path, caplog):
    async def fn(targets, q, timeout, on_packs, on_outcome):
        on_packs([q])
    e = make(tmp_path, fn)

    def bad(name, data):
        raise RuntimeError("ascoltatore rotto")
    e.add_listener(bad)
    events = record(e)
    sid = e.start_search("x"); await asyncio.sleep(0.05)
    assert named(events, "packs_found") == [{"sid": sid, "packs": ["x"]}]
    assert named(events, "search_finished") == [{"sid": sid}]
    assert "ascoltatore rotto" in caplog.text


async def test_stop_waits_for_searches_and_news(tmp_path):
    ended = []

    async def search(*a):
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.05)          # unwinds slowly, like closing an HTTP client
            ended.append("search")

    async def news(url):
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.05)
            ended.append("news")
    e = make(tmp_path, search, news)
    events = record(e)
    await e.start()
    e.start_search("uno"); await asyncio.sleep(0.01)
    e.start_search("due"); await asyncio.sleep(0.01)    # "uno" is still unwinding
    e.refresh_news(); await asyncio.sleep(0.01)
    await e.stop()
    assert sorted(ended) == ["news", "search", "search"]
    assert named(events, "news_failed") == [] and named(events, "search_finished") == []
    assert (tmp_path / "d" / "queue.json").exists()


async def test_news_ready_failed_and_one_at_a_time(tmp_path):
    calls = []

    async def ok(url):
        calls.append(url)
        await asyncio.sleep(0.03)
        return News()
    e = make(tmp_path, news_fn=ok)
    events = record(e)
    e.refresh_news(); e.refresh_news()
    await asyncio.sleep(0.1)
    assert len(calls) == 1 and len(named(events, "news_ready")) == 1

    async def bad(url):
        raise NewsError("errore 404")
    e2 = make(tmp_path / "2", news_fn=bad)
    ev2 = record(e2)
    e2.refresh_news(); await asyncio.sleep(0.05)
    assert named(ev2, "news_failed") == [{"reason": "errore 404"}]


async def test_log_backlog_keeps_the_last_lines(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "queue.json").write_text("{rotto", encoding="utf-8")
    e = make(tmp_path)
    await e.start()                           # logged before anybody listens
    try:
        assert any("coda salvata illeggibile" in line for line in e.log_backlog())
        events = record(e)
        for i in range(LOG_BACKLOG + 10):
            e.emit_log(f"riga {i}")
        backlog = e.log_backlog()
        assert len(backlog) == LOG_BACKLOG == 500
        assert backlog[-1] == f"riga {LOG_BACKLOG + 9}"
        assert len(named(events, "log")) == LOG_BACKLOG + 10
    finally:
        await e.stop()


def test_networks_changed_counts(tmp_path):
    from types import SimpleNamespace
    e = make(tmp_path)
    events = record(e)
    assert e.connected_networks() == 0
    e.pool._current["a"] = SimpleNamespace(connected=True)
    e._on_net_event("A", "names", {})
    e._on_net_event("A", "names", {})
    e._on_net_event("A", "bot_text", {"bot": "B", "text": "ciao"})
    assert named(events, "networks_changed") == [{"count": 1}]
    assert {"line": "[Rete] A/B: ciao"} in named(events, "log")


async def test_verify_lists_saves_the_archive(tmp_path):
    e = make(tmp_path)
    e.archive.save([Network("Rete", "irc.r.org", channels=[
        Channel("#a", "http://a/", "Film", False), Channel("#b", "http://b/", "Film", False)])])
    events = record(e)
    assert e.last_lists() is None
    assert e.list_count() == 2

    async def fake(channel, timeout, client=None):
        if channel.name == "#b":
            raise RuntimeError("boom")
        return True
    assert await e.verify_lists(1.0, check_fn=fake) == (1, 2)
    a, b = e.archive.load()[0].channels
    assert (a.last_ok, b.last_ok) == (True, False) and a.last_check and b.last_check
    assert a.enabled and b.enabled
    assert named(events, "lists_verified") == [{"ok": 1, "total": 2}]
    assert e.last_lists() == (1, 2)
    assert any("#b" in d["line"] and "boom" in d["line"] for d in named(events, "log"))


async def test_verify_lists_on_a_working_copy(tmp_path):
    e = make(tmp_path)
    nets = [Network("Rete", "irc.r.org", channels=[Channel("#a", "http://a/", "", False)])]
    progress = []

    async def fake(channel, timeout, client=None):
        return False
    got = await e.verify_lists(1.0, networks=nets, check_fn=fake,
                               on_progress=lambda d, t: progress.append((d, t)))
    assert got == (0, 1) and nets[0].channels[0].last_ok is False
    assert progress == [(0, 1), (1, 1)]
    assert e.archive.load() != nets                 # the working copy is not saved
