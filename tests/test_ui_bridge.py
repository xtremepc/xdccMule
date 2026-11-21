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
    got, fin = [], []
    b.packs_found.connect(got.append); b.search_finished.connect(lambda: fin.append(1))
    b.start_search("x")
    await asyncio.sleep(0.05)
    assert got == [["x"]] and fin == [1]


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
    b.packs_found.connect(got.append); b.search_finished.connect(lambda: fin.append(1))
    b.start_search("old"); await asyncio.sleep(0.01)
    b.start_search("new"); await asyncio.sleep(0.05)
    assert got == [["new"]] and fin == [1]


async def test_cancel_is_silent(tmp_path):
    async def fn(*a):
        await asyncio.sleep(10)
    b = make(tmp_path, fn)
    fin = []
    b.search_finished.connect(lambda: fin.append(1))
    b.start_search("x"); await asyncio.sleep(0.01)
    b.cancel_search(); await asyncio.sleep(0.02)
    assert fin == []


async def test_search_error_is_logged(tmp_path):
    async def fn(*a):
        raise RuntimeError("boom")
    b = make(tmp_path, fn)
    logs, fin = [], []
    b.log.connect(logs.append); b.search_finished.connect(lambda: fin.append(1))
    b.start_search("x"); await asyncio.sleep(0.05)
    assert logs == ["[Ricerca] errore: boom"] and fin == [1]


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
