"""Web server: REST routes, WebSocket fan-out, serialization and the service lifecycle."""
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import aiohttp
import pytest

from fakes import FakeXdccBot, net_for
from webutil import origin_of
from xdccmule.core import formatting as fmt
from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.engine import Engine
from xdccmule.core.models import Channel, Network
from xdccmule.core.news import News, NewsItem
from xdccmule.core.search import ListOutcome, Pack
from xdccmule.core.segments import Segment
from xdccmule.web import serialize
from xdccmule.web.server import HUB, WS_QUEUE_LIMIT, WsClient, serve

PACK = Pack("Rete", "#film", "Film", "Bot1", 7, "1.4G", 1_503_238_553, "Un Film 2024.mkv", False)


def pack_json(p: Pack = PACK) -> dict:
    return serialize.pack_to_dict(p)


async def receive_until(ws, kind: str, timeout: float = 2.0) -> dict:
    async with asyncio.timeout(timeout):
        while True:
            msg = await ws.receive_json()
            if msg["type"] == kind:
                return msg


async def wait_for(pred, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not pred():
            await asyncio.sleep(0.01)


def test_web_does_not_import_qt():
    code = ("import sys, xdccmule.web.server, xdccmule.web.__main__; "
            "sys.exit(1 if any(m.split('.')[0] in ('PySide6', 'qasync') for m in sys.modules) else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


# ---------------------------------------------------------------------- serialization
def test_serialize_item_with_pieces_and_sources():
    other = Pack("Rete2", "#serie", "Film", "Bot2", 3, "1.4G", PACK.size_bytes, PACK.filename, False)
    it = DownloadItem(id="abc", pack=PACK, state=State.DOWNLOADING, total=4 * 1024**2,
                      received=1024**2, speed=512 * 1024, sources=[PACK, other],
                      failed_sources=["Rete3/Bot9/#1: il bot non ha risposto"])
    it.segments = [Segment(0, 0, 2 * 1024**2, received=1024**2, source="Rete/Bot1/#7",
                           state="active", speed=512 * 1024),
                   Segment(1, 2 * 1024**2, 4 * 1024**2, source="Rete2/Bot2/#3", state="pending")]
    d = serialize.item_to_dict(it)
    json.dumps(d)                                           # plain JSON
    assert d["id"] == "abc" and d["state"] == "in download" and d["state_key"] == "downloading"
    assert d["size_text"] == "4,0 MB" and d["percent"] == 25
    assert d["speed_text"] == "512 KB/s" and d["eta"] == pytest.approx(6.0)
    assert d["eta_text"] == fmt.format_eta(6.0) == "6 s"
    assert d["sources_text"] == fmt.sources_text(it) == "2 (1 attiva)"
    assert d["spans"] == [list(s) for s in fmt.piece_spans(it)]
    assert d["segments"][0]["bot"] == "Bot1" and d["segments"][0]["state_text"] == "in corso"
    assert d["segments"][1]["network"] == "Rete2" and d["segments"][1]["start_text"] == "2,0 MB"
    assert d["failed_sources"] == [{"raw": "Rete3/Bot9/#1: il bot non ha risposto",
                                    "text": "Bot9 su Rete3 (#1): il bot non ha risposto"}]
    assert [s["bot"] for s in d["sources"]] == ["Bot1", "Bot2"]
    assert d["pack"]["kind"] == "video" and d["active"] is True


def test_serialize_pack_news_outcome():
    p = pack_json()
    assert p["size"] == "1,4 GB" and p["key"] == "Rete/Bot1/#7" and p["kind"] == "video"
    assert serialize.pack_from_dict(p) == PACK
    n = serialize.news_to_dict(News([("Film", [NewsItem(1, "Un Film 2024 1080p", "Film")])]))
    assert n == {"categories": [{"name": "Film", "items": [
        {"number": 1, "title": "Un Film 2024 1080p", "category": "Film",
         "query": "Un Film 2024"}]}]}
    o = serialize.outcome_to_dict(ListOutcome("Rete", "#film", False, 0, "timeout"))
    assert o == {"network": "Rete", "channel": "#film", "ok": False, "count": 0,
                 "error": "timeout"}


@pytest.mark.parametrize("bad", [
    {}, {**pack_json(), "number": "7"}, {**pack_json(), "bot": ""},
    {**pack_json(), "size_bytes": -1}, {**pack_json(), "restricted": "no"}, [1],
])
def test_pack_from_dict_rejects_garbage(bad):
    with pytest.raises(ValueError):
        serialize.pack_from_dict(bad)


# ---------------------------------------------------------------------- state
async def test_state_has_everything_but_the_hash(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    c.engine.emit_log("una riga")
    st = await (await c.get("/api/state")).json()
    assert "web_password_hash" not in st["settings"] and st["settings"]["web_password_set"]
    assert "segreta1" not in json.dumps(st) and "scrypt" not in json.dumps(st)
    assert st["queue"] == [] and st["tabs"] == [] and st["news"] is None
    assert st["status"]["text"] == "↓ 0 KB/s · 0 download attivi · 0 reti collegate · liste —"
    assert st["log"][-1] == "una riga"
    assert st["folders"] == [c.engine.settings.download_dir]
    assert st["lists"] == 2


# ---------------------------------------------------------------------- search
async def test_search_tabs_and_events(web):
    gate = asyncio.Event()

    async def fn(targets, q, timeout, on_packs, on_outcome):
        on_packs([PACK])
        on_outcome(ListOutcome("Rete", "#film", True, 1))
        if q == "lento":
            await gate.wait()
        on_outcome(ListOutcome("Rete", "#serie", False, 0, "timeout"))
    c = await web(require=False, search_fn=fn)
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    r = await c.post("/api/search", json={"query": "  "})
    assert r.status == 400 and (await r.json())["error"] == "Scrivi cosa cercare."
    r = await c.post("/api/search", json={"query": "film"})
    sid = (await r.json())["sid"]
    assert (await receive_until(ws, "search_started"))["tab"]["query"] == "film"
    m = await receive_until(ws, "packs_found")
    assert m["sid"] == sid and m["packs"][0]["filename"] == PACK.filename
    await receive_until(ws, "search_finished")
    st = await (await c.get("/api/state")).json()
    [tab] = st["tabs"]
    assert (tab["sid"], tab["state"], tab["ok"], tab["err"], tab["lists"]) == (sid, "finished", 1, 1, 2)
    assert tab["count"] == 1 and "packs" not in tab
    assert len((await (await c.get(f"/api/search/{sid}")).json())["packs"]) == 1
    assert st["status"]["lists_ok"] == 1 and st["status"]["lists_total"] == 2
    assert c.engine.settings.history[0] == "film"
    # a new search stops the running one, cancel stops it too
    r1 = await (await c.post("/api/search", json={"query": "lento"})).json()
    await receive_until(ws, "packs_found")
    r2 = await (await c.post("/api/search", json={"query": "lento"})).json()
    started = await receive_until(ws, "search_started")
    assert started["stopped"] == r1["sid"]
    await c.post("/api/search/cancel")
    assert (await receive_until(ws, "search_stopped"))["sid"] == r2["sid"]
    st = await (await c.get("/api/state")).json()
    assert [t["state"] for t in st["tabs"]] == ["finished", "stopped", "stopped"]
    r = await c.post(f"/api/search/{sid}/close")
    assert r.status == 200 and (await receive_until(ws, "search_closed"))["sid"] == sid
    assert len((await (await c.get("/api/state")).json())["tabs"]) == 2
    assert (await c.post("/api/search/999/close")).status == 404
    gate.set()
    await ws.close()


# ---------------------------------------------------------------------- downloads
async def test_download_add_stop_resume_remove(web):
    c = await web(require=False)
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    r = await c.post("/api/downloads", json={"pack": pack_json()})
    assert r.status == 200
    item = (await r.json())["item"]
    assert item["state"] == "in attesa" and item["pack"]["bot"] == "Bot1"
    assert (await receive_until(ws, "item_changed"))["item"]["id"] == item["id"]
    [it] = c.engine.manager.items()
    r = await c.post(f"/api/downloads/{it.id}/stop", json={})
    assert r.status == 200 and it.state == State.STOPPED
    assert (await r.json())["item"]["state"] == "fermato"
    await c.post(f"/api/downloads/{it.id}/resume", json={})
    assert it.state == State.WAITING
    it.part_file = str(Path(c.engine.settings.download_dir) / "Un Film 2024.mkv.part")
    Path(it.part_file).parent.mkdir(parents=True, exist_ok=True)
    Path(it.part_file).write_bytes(b"x")
    r = await c.post(f"/api/downloads/{it.id}/remove", json={"delete_partial": True})
    assert r.status == 200 and c.engine.manager.items() == []
    assert not Path(it.part_file).exists()
    assert (await receive_until(ws, "item_removed"))["id"] == it.id
    r = await c.post(f"/api/downloads/{it.id}/stop", json={})
    assert r.status == 404 and (await r.json())["error"] == "Download non trovato."
    await ws.close()


async def test_download_bad_requests(web):
    c = await web(require=False)
    r = await c.post("/api/downloads", json={"pack": {"bot": "x"}})
    assert r.status == 400 and (await r.json())["error"] == "Pacchetto non valido."
    r = await c.post("/api/downloads", json={"pack": pack_json(), "dest": "/etc"})
    assert r.status == 400 and (await r.json())["error"] == "Cartella non consentita."
    r = await c.post("/api/downloads", data="{rotto", headers={"Content-Type": "application/json"})
    assert r.status == 400 and (await r.json())["error"] == "Richiesta non valida."
    r = await c.post("/api/downloads", json={"pack": pack_json(),
                                              "dest": c.engine.settings.download_dir})
    assert r.status == 200
    assert c.engine.manager.items()[0].dest_dir == c.engine.settings.download_dir


# ---------------------------------------------------------------------- settings
async def test_settings_validation_and_schedule(web, monkeypatch):
    c = await web(require=False)
    calls = []
    monkeypatch.setattr(c.engine.manager, "schedule", lambda: calls.append(1))
    s = await (await c.get("/api/settings")).json()
    assert "web_password_hash" not in s and s["max_parallel"] == 3
    for body, msg in [
        ({"nick": "due parole"}, "Il nick non può essere vuoto né contenere spazi."),
        ({"max_parallel": 0}, "Download contemporanei: scegli un valore da 1 a 10."),
        ({"max_parallel": True}, "Download contemporanei: scegli un valore da 1 a 10."),
        ({"news_url": "ftp://x"}, "L'indirizzo delle novità deve iniziare con http:// o https://."),
        ({"download_dir": ""}, "Scegli una cartella di destinazione."),
        ({"web_password_hash": "x"}, "Impostazione sconosciuta: web_password_hash."),
        ({"theme": "rosa"}, "Tema non valido."),
        ([1], "Impostazioni non valide."),
    ]:
        r = await c.put("/api/settings", json=body)
        assert r.status == 400 and (await r.json())["error"] == msg, body
    assert calls == [] and c.engine.settings.max_parallel == 3
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    settings_obj = c.engine.settings
    r = await c.put("/api/settings", json={"max_parallel": 5, "nick": "mulo", "news_url": "",
                                           "search_timeout": 7})
    assert r.status == 200 and calls == [1]
    assert c.engine.settings is settings_obj                  # changed in place
    assert (settings_obj.max_parallel, settings_obj.nick, settings_obj.search_timeout) == (5, "mulo", 7.0)
    assert settings_obj.news_url.startswith("http://xdccmule.org")
    saved = json.loads(c.engine.settings_path.read_text(encoding="utf-8"))
    assert saved["max_parallel"] == 5
    assert (await receive_until(ws, "settings_changed"))["settings"]["nick"] == "mulo"
    await ws.close()


# ---------------------------------------------------------------------- archive
async def test_archive_get_put_import_disable(web):
    c = await web(require=False)
    nets = (await (await c.get("/api/archive")).json())["networks"]
    assert nets[0]["name"] == "Rete" and nets[0]["channels"][0]["check_text"] == "—"
    nets[0]["channels"][1]["enabled"] = False
    nets.append({"name": "Nuova", "server": "irc.nuova.example", "port": 6697, "ssl": True,
                 "channels": [{"name": "#x", "list_url": "https://x.example/", "category": "",
                               "restricted": False}]})
    r = await c.put("/api/archive", json={"networks": nets})
    assert r.status == 200 and (await r.json())["count"] == 2
    saved = c.engine.archive.load()
    assert [n.name for n in saved] == ["Rete", "Nuova"] and saved[1].ssl and saved[1].port == 6697
    assert saved[0].channels[1].enabled is False
    for bad, msg in [
        ([{"name": "", "server": "s"}], "Rete 1: Il nome è obbligatorio."),
        ([{"name": "A", "server": "s", "channels": [{"name": "x", "list_url": "http://a"}]}],
         "A, canale x: Il nome del canale deve iniziare con # (senza spazi)."),
        ([{"name": "A", "server": "s", "port": 70000}],
         "A: La porta deve essere un numero da 1 a 65535."),
        ("no", "Archivio non valido."),
    ]:
        r = await c.put("/api/archive", json={"networks": bad})
        assert r.status == 400 and (await r.json())["error"] == msg
    assert len(c.engine.archive.load()) == 2               # untouched
    db = "[Altra]\n0=Altra*irc.altra.example*\n1=#nuovo*http://l.example/*1 Film*public\n"
    form = aiohttp.FormData()
    form.add_field("file", db.encode("latin-1"), filename="DataBase.db")
    r = await c.post("/api/archive/import", data=form)
    body = await r.json()
    assert r.status == 200 and body["added"] == 1 and body["message"] == "Aggiunti 1 canali"
    assert any(n.name == "Altra" for n in c.engine.archive.load())
    r = await c.post("/api/archive/import", data=b"", headers={"Content-Type": "application/json"})
    assert r.status == 400
    nets = c.engine.archive.load()
    nets[0].channels[0].last_ok = False
    c.engine.archive.save(nets)
    r = await c.post("/api/archive/disable-failing")
    assert (await r.json())["disabled"] == 1 and not c.engine.archive.load()[0].channels[0].enabled


async def test_archive_verify_runs_in_background(web, monkeypatch):
    import xdccmule.core.search as search
    gate = asyncio.Event()

    async def check(channel, timeout, client=None):
        await gate.wait()
        return channel.name == "#film"
    monkeypatch.setattr(search, "check_list", check)
    c = await web(require=False)
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    r = await c.post("/api/archive/verify")
    assert r.status == 202
    assert (await c.post("/api/archive/verify")).status == 409
    r = await c.put("/api/archive", json={"networks": []})
    assert r.status == 409 and "Verifica" in (await r.json())["error"]
    gate.set()
    assert await receive_until(ws, "lists_verified") == {"type": "lists_verified", "ok": 1, "total": 2}
    msg = await receive_until(ws, "archive_changed")
    assert msg["networks"][0]["channels"][0]["last_ok"] is True
    await ws.close()


# ---------------------------------------------------------------------- news
async def test_news_refresh(web):
    async def fn(url):
        return News([("Film", [NewsItem(1, "Titolo 2024", "Film")])])
    c = await web(require=False, news_fn=fn)
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    assert (await c.post("/api/news/refresh")).status == 202
    msg = await receive_until(ws, "news_ready")
    assert msg["news"]["categories"][0]["items"][0]["query"] == "Titolo 2024"
    st = await (await c.get("/api/state")).json()
    assert st["news"]["categories"][0]["name"] == "Film"
    ws2 = await c.ws_connect("/ws")
    hello = await receive_until(ws2, "hello")
    assert hello["news"]["categories"][0]["name"] == "Film"
    await ws.close(); await ws2.close()


# ---------------------------------------------------------------------- WebSocket
async def test_ws_hello_then_item_changed(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    c.engine.manager.add(PACK)
    ws = await c.ws_connect("/ws")
    hello = await ws.receive_json()
    assert hello["type"] == "hello" and hello["queue"][0]["pack"]["filename"] == PACK.filename
    assert hello["auth"] == {"require_password": True, "password_set": True, "app": False}
    await c.post("/api/downloads", json={"pack": pack_json(Pack(**{**PACK.__dict__, "number": 8}))})
    assert (await receive_until(ws, "item_changed"))["item"]["pack"]["number"] == 8
    await ws.close()


async def test_two_websockets_both_updated_and_detached(web):
    """Review Focus 3: two tabs get every event; closing one breaks nothing."""
    c = await web(require=False)
    hub = c.app[HUB]
    listeners = len(c.engine._listeners)
    a = await c.ws_connect("/ws")
    b = await c.ws_connect("/ws")
    await receive_until(a, "hello"); await receive_until(b, "hello")
    assert len(hub.clients) == 2
    for i in range(20):
        c.engine.emit_log(f"riga {i}")
    for ws in (a, b):
        lines = [(await receive_until(ws, "log"))["line"] for _ in range(20)]
        assert lines == [f"riga {i}" for i in range(20)]
    await a.close()
    await wait_for(lambda: len(hub.clients) == 1)
    c.engine.emit_log("dopo")
    assert (await receive_until(b, "log"))["line"] == "dopo"
    await b.close()
    await wait_for(lambda: len(hub.clients) == 0)
    assert len(c.engine._listeners) == listeners             # the hub keeps one listener
    c.engine.emit_log("nessuno ascolta")                     # and nothing breaks


async def test_tick_sends_status_only_when_it_changes(web):
    c = await web(require=False, tick=0.02)
    ws = await c.ws_connect("/ws")
    await receive_until(ws, "hello")
    c.engine.manager.add(PACK)
    [it] = c.engine.manager.items()
    it.state, it.speed = State.DOWNLOADING, 2048
    tick = await receive_until(ws, "tick")
    assert tick["status"]["active"] == 1 and tick["status"]["speed_text"] == "2,0 KB/s"
    await asyncio.sleep(0.1)
    it.speed = 0
    msgs = []
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.15):
            while True:
                msgs.append(await ws.receive_json())
    ticks = [m for m in msgs if m["type"] == "tick"]
    assert len(ticks) == 1 and ticks[0]["status"]["speed"] == 0
    await ws.close()


async def test_slow_client_is_resynced_without_stalling_the_engine():
    sent: list[str] = []
    gate = asyncio.Event()
    hellos = [0]

    async def send(text):
        await gate.wait()
        sent.append(text)

    def hello():
        hellos[0] += 1
        return json.dumps({"type": "hello", "n": hellos[0]})
    client = WsClient(send, hello)
    runner = asyncio.ensure_future(client.run())
    await asyncio.sleep(0)
    t0 = time.perf_counter()
    for i in range(WS_QUEUE_LIMIT * 3):
        client.push(json.dumps({"type": "log", "line": str(i)}))
    assert time.perf_counter() - t0 < 0.5                   # never waits for the browser
    assert client.pending() <= WS_QUEUE_LIMIT + 1
    gate.set()
    await wait_for(lambda: client.pending() == 0)
    client.push(json.dumps({"type": "log", "line": "ultimo"}))
    await wait_for(lambda: sent and json.loads(sent[-1]).get("line") == "ultimo")
    types = [json.loads(s)["type"] for s in sent]
    assert types.count("hello") == 2                        # the first and the resync
    assert json.loads(sent[-2])["type"] == "hello"          # what lagged is replaced by it
    assert client.resyncs == 1
    client.close()
    await asyncio.wait_for(runner, 1)


# ---------------------------------------------------------------------- static
async def test_static_and_icons(web):
    c = await web(password="segreta1")
    r = await c.get("/")
    assert r.status == 200 and "xdccMule" in await r.text()
    r = await c.get("/icons/download.png")
    assert r.status == 200 and r.headers["Content-Type"] == "image/png"
    assert (await c.get("/icons/../../web/server.py")).status in (403, 404)
    assert (await c.get("/icons/nessuna.png")).status == 404


# ---------------------------------------------------------------------- Review Focus 5
async def test_sigterm_with_download_and_search_saves_the_queue(fake_server, tmp_path):
    data = bytes(i % 251 for i in range(600_000))
    bot = FakeXdccBot(fake_server, "Bot", payload=data, support_resume=True, hold_after=100_000)

    async def endless(*a):
        await asyncio.sleep(3600)
    e = Engine(tmp_path / "d", tmp_path / "dl", search_fn=endless)
    net = net_for(fake_server)
    net.channels = [Channel("#chan", "", "", False)]
    e.archive.save([net])
    e.settings.web_require_password = False
    e.settings.multi_source = False
    e.settings.news_url = "http://127.0.0.1:9/"
    ready: list[int] = []
    task = asyncio.ensure_future(serve(e, "127.0.0.1", 0, on_ready=ready.append))
    await wait_for(lambda: ready, 5)
    base = f"http://127.0.0.1:{ready[0]}"
    pack = Pack("Finta", "#chan", "", "Bot", 1, "", len(data), "file.bin", False)
    async with aiohttp.ClientSession() as s:
        r = await s.post(base + "/api/downloads", json={"pack": serialize.pack_to_dict(pack)})
        assert r.status == 200
        assert (await s.post(base + "/api/search", json={"query": "x"})).status == 200
        ws = await s.ws_connect(base + "/ws")
        await receive_until(ws, "hello")
        [it] = e.manager.items()
        await wait_for(lambda: it.state == State.DOWNLOADING and it.received > 0, 5)
        os.kill(os.getpid(), signal.SIGTERM)
        assert await asyncio.wait_for(task, 10) == 0
        async with asyncio.timeout(2):
            closed = await ws.receive()
            while closed.type == aiohttp.WSMsgType.TEXT:     # what was sent before closing
                closed = await ws.receive()
        assert closed.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                               aiohttp.WSMsgType.CLOSING)
    saved = json.loads((tmp_path / "d" / "queue.json").read_text(encoding="utf-8"))
    [entry] = saved["items"]
    assert entry["id"] == it.id and entry["part_file"]
    assert 0 < Path(entry["part_file"]).stat().st_size < len(data)
    assert not e._search_tasks                               # the search was cancelled
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    bot.close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _cli(tmp_path, port, *extra):
    data = tmp_path / "dati"
    data.mkdir(exist_ok=True)
    (data / "settings.json").write_text(json.dumps({
        "download_dir": str(tmp_path / "dl"), "nick": "prova",
        "news_url": "http://127.0.0.1:9/", "web_require_password": False}), encoding="utf-8")
    return [sys.executable, "-m", "xdccmule.web", "--host", "127.0.0.1", "--port", str(port),
            "--data-dir", str(data), "--download-dir", str(tmp_path / "dl"), *extra]


def test_service_exits_cleanly_on_sigterm(tmp_path):
    import urllib.request
    port = _free_port()
    proc = subprocess.Popen(_cli(tmp_path, port), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/auth/state", timeout=1) as r:
                    assert json.loads(r.read())["require_password"] is False
                break
            except OSError:
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, out
    assert f"http://127.0.0.1:{port}" in out and "Arresto" in out
    assert (tmp_path / "dati" / "queue.json").exists()


def test_busy_port_is_refused(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        r = subprocess.run(_cli(tmp_path, port), capture_output=True, text=True, timeout=20)
    assert r.returncode == 1
    assert f"La porta {port} è già in uso" in r.stderr
    assert not (tmp_path / "dati" / "queue.json").exists()   # the engine never started


def test_default_paths(monkeypatch, tmp_path):
    from xdccmule.web.__main__ import parse_args
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    a = parse_args([])
    assert (a.host, a.port) == ("0.0.0.0", 9999)
    assert a.data_dir == tmp_path / "xdg" / "xdccmule"
    assert a.download_dir == Path.home() / "Downloads" / "xdccMule"
    monkeypatch.delenv("XDG_DATA_HOME")
    assert parse_args([]).data_dir == Path.home() / ".local" / "share" / "xdccmule"


async def test_too_big_upload_and_long_query(web):
    c = await web(require=False)
    form = aiohttp.FormData()
    import io
    form.add_field("file", io.BytesIO(b"x" * (9 * 1024 * 1024)), filename="DataBase.db")
    r = await c.post("/api/archive/import", data=form)
    assert r.status == 413
    assert (await r.json())["error"] == "File o richiesta troppo grande (max 8 MB)."
    r = await c.post("/api/search", json={"query": "a" * 201})
    assert r.status == 400
    assert (await r.json())["error"] == "La ricerca può avere al massimo 200 caratteri."
    assert (await c.post("/api/search", json={"query": "a" * 200})).status == 200


async def test_shutdown_stops_listening_before_the_engine(tmp_path, monkeypatch):
    e = Engine(tmp_path / "d", tmp_path / "dl")
    e.settings.web_require_password = False
    e.settings.news_url = "http://127.0.0.1:9/"
    ready: list[int] = []
    order: list[str] = []
    real_stop = e.stop

    async def stop():
        try:
            async with aiohttp.ClientSession() as s:
                await s.get(f"http://127.0.0.1:{ready[0]}/api/auth/state")
            order.append("still listening")
        except aiohttp.ClientConnectionError:
            order.append("closed")
        await real_stop()
    monkeypatch.setattr(e, "stop", stop)
    task = asyncio.ensure_future(serve(e, "127.0.0.1", 0, on_ready=ready.append))
    await wait_for(lambda: ready, 5)
    os.kill(os.getpid(), signal.SIGTERM)
    assert await asyncio.wait_for(task, 10) == 0
    assert order == ["closed"]


def test_setup_code_printed_at_start(tmp_path):
    port = _free_port()
    cmd = _cli(tmp_path, port)
    settings = tmp_path / "dati" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["web_require_password"] = True
    settings.write_text(json.dumps(data), encoding="utf-8")
    import re
    import urllib.request
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/auth/state", timeout=1).close()
                break
            except OSError:
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()
    m = re.search(r"Codice di configurazione: (\d{6})$", out, re.MULTILINE)
    assert m, out
