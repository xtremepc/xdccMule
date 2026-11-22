"""Python side of the Android app: Servizio (engine + server on its own thread) and app key."""
import asyncio
import json
import logging
import threading
import urllib.error
import urllib.request

from xdccmule.core.datalock import DataDirLock
from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.engine import Engine
from xdccmule.core.search import Pack
from xdccmule.web.auth import COOKIE, hash_password
from xdccmule.web.server import serve

PACK = Pack("Rete", "#film", "Film", "Bot1", 7, "1.4G", 1_503_238_553, "Un Film 2024.mkv", False)
KEY = "chiave-di-prova-abbastanza-lunga-0123456789"


def _get(port: int, path: str, cookie: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if cookie is not None:
        req.add_header("Cookie", f"{COOKIE}={cookie}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def _in_thread(fn, *args):
    """Run ``fn`` on a thread that is not the main one, like the Android service does."""
    out: dict = {}

    def run():
        out["value"] = fn(*args)
    t = threading.Thread(target=run)
    t.start()
    t.join(90)
    assert not t.is_alive()
    return out.get("value")


def _servizio(tmp_path, name="dati", **kw):
    from xdccmule.android import Servizio
    return Servizio(str(tmp_path / name), str(tmp_path / "scaricati"), **kw)


def _on_loop(s, fn):
    """Run ``fn()`` inside the engine loop and wait for it."""
    done = threading.Event()
    out = {}

    def call():
        out["v"] = fn()
        done.set()
    s._loop.call_soon_threadsafe(call)
    assert done.wait(10)
    return out["v"]


# ---------------------------------------------------------------------- serve(stop=...)
async def test_serve_exits_when_the_external_stop_is_set(tmp_path):
    engine = Engine(tmp_path / "dati", tmp_path / "scaricati")
    stop = asyncio.Event()
    ports = []

    def ready(port: int) -> None:
        ports.append(port)
        stop.set()
    code = await asyncio.wait_for(
        serve(engine, "127.0.0.1", 0, on_ready=ready, stop=stop), 20)
    assert code == 0 and ports and ports[0] > 0
    lock = DataDirLock(tmp_path / "dati")
    lock.acquire()                                  # released by the engine
    lock.release()


async def test_serve_reports_a_locked_folder_through_on_error(tmp_path):
    lock = DataDirLock(tmp_path / "dati")
    lock.acquire()
    try:
        engine = Engine(tmp_path / "dati", tmp_path / "scaricati")
        errors = []
        code = await asyncio.wait_for(serve(engine, "127.0.0.1", 0, stop=asyncio.Event(),
                                            on_error=errors.append), 20)
        assert code == 1 and errors and "Un altro xdccMule" in errors[0]
    finally:
        lock.release()


# ---------------------------------------------------------------------- app key
async def test_app_key_is_the_only_way_in(web):
    c = await web(password="segreta1", app_key=KEY)    # password on in the saved settings
    for path in ("/api/state", "/api/settings", "/api/auth/state", "/api/log"):
        r = await c.get(path)
        assert r.status == 401, path
        body = await r.json()
        assert set(body) <= {"error"} and body["error"]     # no data leaks out
    r = await c.get("/")
    assert r.status == 200                                   # the page itself needs no key
    c.session.cookie_jar.update_cookies({COOKIE: KEY + "x"})
    assert (await c.get("/api/state")).status == 401
    c.session.cookie_jar.update_cookies({COOKIE: KEY})
    assert (await c.get("/api/state")).status == 200
    st = await (await c.get("/api/auth/state")).json()
    assert st["authenticated"] is True and st["require_password"] is False
    assert st["setup_needed"] is False


async def test_app_key_ignores_password_sessions(web):
    c = await web(password="segreta1", app_key=KEY)
    other = await c.another()
    r = await other.post("/api/auth/login", json={"password": "segreta1"})
    assert r.status == 401                                    # a login is no way around the key
    assert (await other.get("/api/state")).status == 401


async def test_app_key_websocket_needs_the_key(web):
    import aiohttp
    import pytest
    c = await web(require=True, app_key=KEY)
    with pytest.raises(aiohttp.WSServerHandshakeError) as e:
        await c.ws_connect("/ws")
    assert e.value.status == 401
    c.session.cookie_jar.update_cookies({COOKIE: KEY})
    ws = await c.ws_connect("/ws")
    msg = json.loads((await ws.receive()).data)
    assert msg["type"] == "hello"
    assert msg["auth"]["require_password"] is False
    await ws.close()


async def test_app_key_login_logout_and_password_settings_keep_the_key(web):
    c = await web(password="segreta1", app_key=KEY)
    c.session.cookie_jar.update_cookies({COOKIE: KEY})
    r = await c.post("/api/auth/login", json={"password": "sbagliata"})
    assert r.status == 200 and (await r.json())["ok"] is True
    assert COOKIE not in r.cookies                           # the key cookie stays as it is
    r = await c.post("/api/auth/setup", json={"code": "x", "password": "nuovissima"})
    assert r.status == 409 and "password" in (await r.json())["error"]
    r = await c.post("/api/settings/password", json={"current": "segreta1", "new": "altra123"})
    assert r.status == 409
    r = await c.put("/api/settings", json={"web_require_password": True, "nick": "mulo"})
    assert r.status == 200, await r.text()
    assert COOKIE not in r.cookies
    assert c.engine.settings.nick == "mulo"
    r = await c.post("/api/auth/logout")
    assert r.status == 200 and COOKIE not in r.cookies
    assert (await c.get("/api/state")).status == 200          # still in with the key


async def test_app_key_hello_says_app_and_matches_auth_state(web):
    """In the app the page hides Accesso web: no password toggle, no "rete di casa" warning."""
    c = await web(password="segreta1", app_key=KEY)      # a hash is saved from an earlier install
    c.session.cookie_jar.update_cookies({COOKIE: KEY})
    ws = await c.ws_connect("/ws")
    hello = json.loads((await ws.receive()).data)
    await ws.close()
    assert hello["auth"] == {"require_password": False, "password_set": False, "app": True}
    st = await (await c.get("/api/auth/state")).json()
    assert st["password_set"] == hello["auth"]["password_set"]
    assert st["require_password"] == hello["auth"]["require_password"]
    state = await (await c.get("/api/state")).json()
    assert state["auth"]["app"] is True


async def test_without_app_key_hello_says_not_app(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    ws = await c.ws_connect("/ws")
    hello = json.loads((await ws.receive()).data)
    await ws.close()
    assert hello["auth"] == {"require_password": True, "password_set": True, "app": False}


# ---------------------------------------------------------------------- Servizio
def test_servizio_starts_and_stops_from_another_thread(tmp_path):
    # the saved settings ask for a password: the app must get in with its key all the same
    Engine(tmp_path / "dati", tmp_path / "scaricati").save_settings()
    path = tmp_path / "dati" / "settings.json"
    saved = json.loads(path.read_text())
    saved["web_require_password"] = True
    saved["web_password_hash"] = hash_password("segreta1")
    path.write_text(json.dumps(saved))

    s = _servizio(tmp_path)
    out = _in_thread(s.avvia)
    assert set(out) == {"porta", "chiave"}, out
    port, key = out["porta"], out["chiave"]
    assert isinstance(port, int) and port > 0 and len(key) >= 43
    assert _get(port, "/api/state")[0] == 401
    assert _get(port, "/api/state", "sbagliata")[0] == 401
    code, body = _get(port, "/api/state", key)
    assert code == 200 and "queue" in body
    assert json.loads(path.read_text())["web_require_password"] is True   # file untouched

    item = DownloadItem("x1", PACK, State.STOPPED, PACK.size_bytes)
    _on_loop(s, lambda: s.motore.manager._items.append(item))
    _in_thread(s.ferma)
    assert not s._thread.is_alive()
    lock = DataDirLock(tmp_path / "dati")
    lock.acquire()                                  # engine.lock released
    lock.release()
    queue = json.loads((tmp_path / "dati" / "queue.json").read_text())
    assert [i["id"] for i in queue["items"]] == ["x1"]   # queue saved on the way out
    assert s.stato() == {"attivi": 0, "in_coda": 0, "velocita": "0 KB/s"}


def test_servizio_new_key_at_every_start(tmp_path):
    s = _servizio(tmp_path)
    first = _in_thread(s.avvia)["chiave"]
    _in_thread(s.ferma)
    second = _in_thread(s.avvia)
    try:
        assert "chiave" in second and second["chiave"] != first
    finally:
        _in_thread(s.ferma)


def test_second_servizio_on_the_same_folder_gets_an_italian_error(tmp_path):
    a = _servizio(tmp_path)
    b = _servizio(tmp_path)
    try:
        assert "porta" in _in_thread(a.avvia)
        out = _in_thread(b.avvia)
        assert set(out) == {"errore"} and "Un altro xdccMule" in out["errore"]
    finally:
        _in_thread(b.ferma)
        _in_thread(a.ferma)


def test_stato_reflects_downloads(tmp_path):
    s = _servizio(tmp_path)
    assert s.stato() == {"attivi": 0, "in_coda": 0, "velocita": "0 KB/s"}   # not started
    assert "porta" in _in_thread(s.avvia)
    try:
        assert s.stato() == {"attivi": 0, "in_coda": 0, "velocita": "0 KB/s"}
        running = DownloadItem("a", PACK, State.DOWNLOADING, PACK.size_bytes, speed=1_258_291)
        waiting = DownloadItem("b", PACK, State.WAITING, PACK.size_bytes)
        _on_loop(s, lambda: s.motore.manager._items.extend([running, waiting]))
        assert _in_thread(s.stato) == {"attivi": 1, "in_coda": 1, "velocita": "1,2 MB/s"}
    finally:
        _on_loop(s, lambda: s.motore.manager._items.clear())
        _in_thread(s.ferma)


def test_on_file_done_gets_the_local_path_and_its_errors_are_logged(tmp_path, caplog):
    seen = []
    got = threading.Event()

    def cb(path: str) -> None:
        seen.append(path)
        got.set()
        raise RuntimeError("scanner rotto")
    s = _servizio(tmp_path, on_file_done=cb)
    assert "porta" in _in_thread(s.avvia)
    try:
        f = tmp_path / "scaricati" / "Un Film 2024.mkv"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
        item = DownloadItem("a", PACK, State.DONE, 1, final_file=str(f))
        gone = DownloadItem("b", PACK, State.DONE, 1, final_file=str(tmp_path / "copiato.mkv"))
        with caplog.at_level(logging.ERROR):
            _on_loop(s, lambda: s.motore._emit("item_done", item=gone))   # copied away
            _on_loop(s, lambda: s.motore._emit("item_done", item=item))
            assert got.wait(10)
        assert seen == [str(f)]
        assert "scanner rotto" in caplog.text
        assert _get(s._porta, "/api/state", s._chiave)[0] == 200   # engine still fine
    finally:
        _in_thread(s.ferma)



def test_ferma_says_whether_the_engine_stopped(tmp_path):
    s = _servizio(tmp_path)
    assert _in_thread(s.ferma) is True                       # never started: nothing running
    assert "porta" in _in_thread(s.avvia)
    assert _in_thread(s.ferma) is True
    assert _in_thread(s.ferma) is True                       # twice is fine


def test_ferma_false_while_the_engine_is_still_stopping(tmp_path, monkeypatch):
    from xdccmule.android import Servizio

    async def stubborn(self, on_ready, on_error):          # ignores the stop for a while
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        on_ready(1234)
        await asyncio.sleep(1.5)
    monkeypatch.setattr(Servizio, "_main", stubborn)
    s = _servizio(tmp_path)
    assert "porta" in _in_thread(s.avvia)
    assert _in_thread(s.ferma, 0.1) is False
    assert _in_thread(s.ferma, 10) is True


def test_stato_reports_an_engine_that_stopped_by_itself(tmp_path):
    s = _servizio(tmp_path)
    assert "porta" in _in_thread(s.avvia)
    _on_loop(s, lambda: s._stop.set())                       # not through ferma()
    s._thread.join(30)
    assert not s._thread.is_alive()
    st = s.stato()
    assert st["attivi"] == 0 and st["in_coda"] == 0
    assert "fermato" in st["errore"]
    assert "porta" in _in_thread(s.avvia)                    # a new start clears it
    try:
        assert "errore" not in s.stato()
    finally:
        _in_thread(s.ferma)
    assert "errore" not in s.stato()                         # stopped on purpose


def test_avvia_does_not_wait_much_past_its_timeout(tmp_path, monkeypatch):
    import time
    from xdccmule.android import Servizio

    async def never_ready(self, on_ready, on_error):
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        await self._stop.wait()
    monkeypatch.setattr(Servizio, "_main", never_ready)
    s = _servizio(tmp_path)
    t0 = time.monotonic()
    out = _in_thread(s.avvia, 0.5)
    assert time.monotonic() - t0 < 4
    assert set(out) == {"errore"} and "0.5 secondi" in out["errore"]
    assert not s._thread.is_alive()


# ---------------------------------------------------------------------- download folder
def test_avvia_creates_the_download_folder(tmp_path):
    from xdccmule.android import Servizio
    dest = tmp_path / "Download" / "xdccMule"                # parents missing too
    s = Servizio(str(tmp_path / "dati"), str(dest))
    assert "porta" in _in_thread(s.avvia)
    try:
        assert dest.is_dir()
        assert list(dest.iterdir()) == []                    # the probe file is gone
    finally:
        _in_thread(s.ferma)


def test_avvia_refuses_a_download_folder_it_cannot_write(tmp_path):
    import os
    from xdccmule.android import Servizio
    dest = tmp_path / "solo-lettura"
    dest.mkdir()
    dest.chmod(0o500)
    try:
        if os.access(dest, os.W_OK):                         # e.g. running as root
            import pytest
            pytest.skip("la cartella resta scrivibile")
        s = Servizio(str(tmp_path / "dati"), str(dest))
        out = _in_thread(s.avvia)
        assert set(out) == {"errore"}
        assert "Download" in out["errore"] and str(dest) in out["errore"]
        assert s._thread is None                             # the engine never started
    finally:
        dest.chmod(0o700)


def test_avvia_refuses_a_download_folder_it_cannot_create(tmp_path):
    from xdccmule.android import Servizio
    (tmp_path / "file").write_text("x")                      # a file where a folder should be
    dest = tmp_path / "file" / "xdccMule"
    out = _in_thread(Servizio(str(tmp_path / "dati"), str(dest)).avvia)
    assert set(out) == {"errore"} and str(dest) in out["errore"]


def test_avvia_checks_the_folder_chosen_in_settings_too(tmp_path):
    """A folder chosen in Impostazioni that cannot be written: said in the Log, engine up."""
    from xdccmule.android import Servizio
    (tmp_path / "file").write_text("x")
    scelta = tmp_path / "file" / "altrove"                   # cannot be created
    Engine(tmp_path / "dati", tmp_path / "scaricati").save_settings()
    path = tmp_path / "dati" / "settings.json"
    saved = json.loads(path.read_text())
    saved["download_dir"] = str(scelta)
    path.write_text(json.dumps(saved))
    s = Servizio(str(tmp_path / "dati"), str(tmp_path / "scaricati"))
    out = _in_thread(s.avvia)
    try:
        assert "porta" in out                                 # still reachable, to change it
        status, log = _get(out["porta"], "/api/log", out["chiave"])
        assert status == 200
        text = json.dumps(log, ensure_ascii=False)
        assert str(scelta) in text and "Impostazioni" in text, log
    finally:
        _in_thread(s.ferma)


def test_avvia_says_nothing_when_the_chosen_folder_is_fine(tmp_path):
    from xdccmule.android import Servizio
    s = Servizio(str(tmp_path / "dati"), str(tmp_path / "scaricati"))
    out = _in_thread(s.avvia)
    try:
        _, log = _get(out["porta"], "/api/log", out["chiave"])
        assert "Attenzione" not in json.dumps(log, ensure_ascii=False)
    finally:
        _in_thread(s.ferma)
