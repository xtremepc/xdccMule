"""The first message is light for the phone: search tabs come without their packs, which
the page asks for one tab at a time through GET /api/search/{sid}."""
import asyncio
import json

from xdccmule.core.search import ListOutcome, Pack
from xdccmule.web import serialize
from xdccmule.web.server import STATE, SearchTab

HEADER = {"sid", "query", "lists", "state", "ok", "err", "count"}


def fake_packs(n: int) -> list[dict]:
    return [serialize.pack_to_dict(Pack(
        "Rete", "#film", "Film", f"Bot{i % 50}", i, "1.4G", 1_503_238_553,
        f"Un Film Molto Lungo Da Cercare {i} 2024 1080p WEB-DL x264.mkv", False))
        for i in range(n)]


def fill_tabs(client, tabs: int, per_tab: int) -> list[int]:
    st = client.server.app[STATE]
    packs = fake_packs(per_tab)
    for sid in range(1, tabs + 1):
        tab = SearchTab(sid, f"film {sid}", 2)
        tab.state, tab.ok = "finished", 2
        tab.packs = list(packs)
        st.tabs[sid] = tab
    return list(st.tabs)


async def receive_until(ws, kind: str, timeout: float = 2.0) -> dict:
    async with asyncio.timeout(timeout):
        while True:
            msg = await ws.receive_json()
            if msg["type"] == kind:
                return msg


async def test_hello_with_four_big_tabs_is_under_one_megabyte(web):
    c = await web(require=False)
    fill_tabs(c, 4, 40_000)
    ws = await c.ws_connect("/ws")
    msg = await ws.receive()
    assert len(msg.data.encode("utf-8")) < 1_000_000
    hello = json.loads(msg.data)
    assert hello["type"] == "hello" and len(hello["tabs"]) == 4
    for t in hello["tabs"]:
        assert set(t) == HEADER and t["count"] == 40_000
    await ws.close()


async def test_state_is_light_too(web):
    c = await web(require=False)
    fill_tabs(c, 4, 40_000)
    r = await c.get("/api/state")
    assert len(await r.read()) < 1_000_000
    assert all(set(t) == HEADER for t in (await r.json())["tabs"])


async def test_search_route_gives_the_packs_of_one_tab(web):
    c = await web(require=False)
    [sid, *_] = fill_tabs(c, 2, 300)
    r = await c.get(f"/api/search/{sid}")
    assert r.status == 200
    body = await r.json()
    assert set(body) == {"sid", "packs"} and body["sid"] == sid
    assert body["packs"] == fake_packs(300)


async def test_search_route_unknown_tab_is_404_in_italian(web):
    c = await web(require=False)
    for path in ("/api/search/999", "/api/search/abc"):
        r = await c.get(path)
        assert r.status == 404 and (await r.json())["error"] == "Ricerca non trovata."


async def test_search_route_needs_the_session(web):
    c = await web(require=True, password="segreta1")
    assert (await c.get("/api/search/1")).status == 401
    await c.login("segreta1")
    assert (await c.get("/api/search/1")).status == 404


async def test_search_route_needs_the_app_key(web):
    c = await web(app_key="chiave-app-di-prova")
    assert (await c.get("/api/search/1")).status == 401


async def test_live_packs_say_where_they_start(web):
    """``from`` lets the page join the fetched packs and the live ones without doubles."""
    gate = asyncio.Event()

    async def fn(targets, q, timeout, on_packs, on_outcome):
        on_packs([Pack("Rete", "#film", "Film", "Bot1", 1, "1G", 10**9, "a.mkv", False)])
        await gate.wait()
        on_packs([Pack("Rete", "#film", "Film", "Bot1", 2, "1G", 10**9, "b.mkv", False),
                  Pack("Rete", "#film", "Film", "Bot1", 3, "1G", 10**9, "c.mkv", False)])
        on_outcome(ListOutcome("Rete", "#film", True, 3))
    c = await web(require=False, search_fn=fn)
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    sid = (await (await c.post("/api/search", json={"query": "film"})).json())["sid"]
    started = await receive_until(ws, "search_started")
    assert started["tab"]["count"] == 0 and "packs" not in started["tab"]
    first = await receive_until(ws, "packs_found")
    assert first["from"] == 0 and len(first["packs"]) == 1
    fetched = (await (await c.get(f"/api/search/{sid}")).json())["packs"]
    gate.set()
    second = await receive_until(ws, "packs_found")
    assert second["from"] == len(fetched) == 1 and len(second["packs"]) == 2
    await ws.close()
