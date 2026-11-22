import asyncio

from xdccmule.ui.bridge import EngineBridge, describe_event


def make(tmp_path, fn):
    return EngineBridge(tmp_path / "d", tmp_path / "dl", search_fn=fn)


def test_describe_event():
    assert describe_event("Rete", "bot_text", {"bot": "B", "text": "ciao"}) == "[Rete] Rete/B: ciao"
    assert describe_event("Rete", "server_text", {"text": "x"}) == "[Rete] Rete: x"
    assert describe_event("Rete", "part", {"nick": "n"}) is None


async def test_search_emits_and_finishes(tmp_path):
    async def fn(targets, q, timeout, on_packs, on_outcome):
        on_packs([q]); on_outcome("o")
    b = make(tmp_path, fn)
    got, outs, fin = [], [], []
    b.packs_found.connect(lambda i, p: got.append((i, p)))
    b.list_outcome.connect(lambda i, o: outs.append((i, o)))
    b.search_finished.connect(fin.append)
    sid = b.start_search("x")
    assert isinstance(sid, int)
    await asyncio.sleep(0.05)
    assert got == [(sid, ["x"])] and outs == [(sid, "o")] and fin == [sid]


async def test_search_ids_grow(tmp_path):
    async def fn(*a):
        pass
    b = make(tmp_path, fn)
    first = b.start_search("a")
    second = b.start_search("b")
    assert second > first
    await asyncio.sleep(0.02)


async def test_superseded_search_is_silent(tmp_path):
    gate = asyncio.Event()

    async def fn(targets, q, timeout, on_packs, on_outcome):
        if q == "old":
            try:
                await gate.wait()
            finally:
                on_packs(["stale"])      # even a late callback must be dropped
        else:
            on_packs(["new"])
    b = make(tmp_path, fn)
    got, fin = [], []
    b.packs_found.connect(lambda i, p: got.append((i, p)))
    b.search_finished.connect(fin.append)
    b.start_search("old"); await asyncio.sleep(0.01)
    new = b.start_search("new"); await asyncio.sleep(0.05)
    assert got == [(new, ["new"])] and fin == [new]


async def test_cancel_is_silent(tmp_path):
    async def fn(*a):
        await asyncio.sleep(10)
    b = make(tmp_path, fn)
    fin = []
    b.search_finished.connect(fin.append)
    b.start_search("x"); await asyncio.sleep(0.01)
    b.cancel_search(); await asyncio.sleep(0.02)
    assert fin == []


async def test_stop_waits_for_the_running_search(tmp_path):
    ended = []

    async def fn(*a):
        try:
            await asyncio.sleep(10)
        finally:
            ended.append(1)
    b = make(tmp_path, fn)
    b.start_search("x"); await asyncio.sleep(0.01)
    task = b._search_task
    await b.stop()
    assert task.done() and ended == [1]


async def test_search_error_is_logged(tmp_path):
    async def fn(*a):
        raise RuntimeError("boom")
    b = make(tmp_path, fn)
    logs, fin = [], []
    b.log.connect(logs.append); b.search_finished.connect(fin.append)
    sid = b.start_search("x"); await asyncio.sleep(0.05)
    assert logs == ["[Ricerca] errore: boom"] and fin == [sid]


def test_list_count_and_connected_networks(tmp_path):
    from types import SimpleNamespace
    b = make(tmp_path, None)
    assert b.list_count() == len(b.archive.enabled_channels())
    assert b.connected_networks() == 0
    seen = []
    b.networks_changed.connect(lambda: seen.append(b.connected_networks()))
    b.pool._current["a"] = SimpleNamespace(connected=True)
    b.pool._current["b"] = SimpleNamespace(connected=False)
    b._on_net_event("A", "names", {})
    assert seen == [1]
    b._on_net_event("A", "names", {})          # unchanged count: no signal
    assert seen == [1]
    b.pool._current["a"].connected = False
    b._on_net_event("A", "disconnected", {"reason": "x"})
    assert seen == [1, 0]


async def test_log_lines_before_the_window_are_kept(tmp_path):
    async def fn(*a):
        pass
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "queue.json").write_text("{rotto", encoding="utf-8")
    b = make(tmp_path, fn)
    await b.start()                       # logs "coda salvata illeggibile" with nobody listening
    try:
        seen = []
        b.log.connect(seen.append)
        backlog = b.drain_log_backlog()
        assert any("coda salvata illeggibile" in line for line in backlog)
        assert seen == []
        b.manager._log("dopo")            # later lines go straight to the signal
        assert seen == ["dopo"]
        assert b.drain_log_backlog() == []
    finally:
        await b.stop()
