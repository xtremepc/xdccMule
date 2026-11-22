"""aiohttp server of the web version: REST API, WebSocket, static page, password access.

Everything runs on the Engine's asyncio loop. The browser gets the full state once
(``hello`` on the WebSocket, or ``GET /api/state``) and then every Engine event.
"""
from __future__ import annotations

import asyncio
import errno
import hmac
import json
import logging
import re
import signal
import socket
import sys
import threading
from collections import deque
from dataclasses import fields, replace
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, Iterable

from aiohttp import WSCloseCode, WSMsgType, web

from xdccmule.core.archive import parse_database_db, read_text_tolerant, validate_channel
from xdccmule.core.archive import disable_failing, validate_network
from xdccmule.core import destinations as dmod
from xdccmule.core.datalock import DataDirLocked
from xdccmule.core.downloads import State
from xdccmule.core.engine import Engine
from xdccmule.core.formatting import ACTIVE
from xdccmule.core.models import Channel, Network
from xdccmule.core.settings import (
    LOCAL_DESTINATION, Settings, SettingsError, add_history, updated_settings,
)
from xdccmule.core.uploads import copy_pending
from xdccmule.web import serialize as ser
from xdccmule.web.auth import (
    COOKIE, SESSION_SECONDS, LoginLimiter, Sessions, hash_password, host_allowed,
    new_setup_code, password_problem, same_origin, verify_password,
)

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
ICONS_DIR = Path(__file__).resolve().parent.parent / "resources" / "icons"
WS_QUEUE_LIMIT = 500        # messages a browser may lag behind before a fresh hello
MAX_TABS = 20               # search tabs kept by the server (the oldest are dropped)
TICK_INTERVAL = 1.0         # status bar refresh (speeds change without events)
MAX_UPLOAD = 8 * 1024 * 1024
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
_PUBLIC_API = {"/api/auth/state", "/api/auth/login", "/api/auth/logout", "/api/auth/setup"}

MSG_ORIGIN = "Richiesta rifiutata: proviene da un altro sito."
MSG_LOGIN = "Accesso richiesto."
MSG_SETUP = "Crea una password per proteggere xdccMule."
MSG_APP_KEY = "Accesso riservato all'app xdccMule."
MSG_APP_NO_PASSWORD = "Nell'app xdccMule la password non serve."
MSG_BAD_REQUEST = "Richiesta non valida."
MSG_TOO_MANY = "Troppi tentativi sbagliati: riprova fra un minuto."
MSG_VERIFYING = "Verifica delle liste in corso: riprova al termine."
MSG_HOST = "Richiesta rifiutata: indirizzo non riconosciuto."
_HOST_NAME = re.compile(r"[A-Za-z0-9.-]{1,253}", re.ASCII)
MSG_TOO_BIG = "File o richiesta troppo grande (max 8 MB)."
MSG_SHUTDOWN = "Servizio in arresto"
_ASCII_CODE = re.compile(r"[0-9]{6}", re.ASCII)
MSG_SETUP_CODE = "Codice di configurazione errato: lo trovi nel registro del servizio."
QUERY_MAX = 200
MAX_PROBES = 3              # connection tests running at the same time
MSG_DEST_UNKNOWN = "Destinazione non trovata."
MSG_DEST_LOCAL = "La cartella locale si cambia nella scheda Download e non si può eliminare."
MSG_PROBES = "Troppe prove di connessione in corso: attendi che finiscano."


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _error(status: int, message: str, **extra) -> web.Response:
    return web.json_response({"error": message, **extra}, status=status)


def _dumps(msg: dict) -> str:
    return json.dumps(msg, ensure_ascii=False)


# ---------------------------------------------------------------------- WebSocket fan-out
class WsClient:
    """One browser: a bounded send queue drained by ``run()``.

    ``push`` never waits, so a slow browser cannot stall the engine. When more than
    ``limit`` messages are waiting they are thrown away and replaced by one fresh
    ``hello`` (built when it is sent, so it already contains everything dropped).
    """

    def __init__(self, send: Callable[[str], Awaitable[None]], hello: Callable[[], str], *,
                 limit: int = WS_QUEUE_LIMIT, on_fail: Callable[[], None] | None = None) -> None:
        self._send = send
        self._hello = hello
        self._limit = limit
        self._on_fail = on_fail
        self._queue: deque[str] = deque()
        self._resync = True                 # the first message is the hello
        self._wake = asyncio.Event()
        self._wake.set()
        self._closed = False
        self.resyncs = 0
        self.token: str | None = None       # session cookie it connected with
        self.ws: web.WebSocketResponse | None = None

    def push(self, text: str) -> None:
        if self._closed or self._resync:    # a pending hello covers it
            return
        if len(self._queue) >= self._limit:
            self._queue.clear()
            self._resync = True
            self.resyncs += 1
            log.info("browser troppo lento: gli rimando lo stato completo")
        else:
            self._queue.append(text)
        self._wake.set()

    def pending(self) -> int:
        return len(self._queue) + (1 if self._resync else 0)

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    async def run(self) -> None:
        try:
            while not self._closed:
                if not self._resync and not self._queue:
                    self._wake.clear()
                    await self._wake.wait()
                    continue
                if self._resync:
                    self._resync = False
                    self._queue.clear()
                    text = self._hello()
                else:
                    text = self._queue.popleft()
                await self._send(text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("invio al browser fallito: %s", exc)
            self._closed = True
            if self._on_fail is not None:
                self._on_fail()


class Hub:
    def __init__(self) -> None:
        self.clients: set[WsClient] = set()

    def add(self, client: WsClient) -> Callable[[], None]:
        self.clients.add(client)
        return lambda: self.clients.discard(client)

    def broadcast(self, msg: dict) -> None:
        if not self.clients:
            return
        text = _dumps(msg)                  # serialized once for every browser
        for c in list(self.clients):
            c.push(text)


# ---------------------------------------------------------------------- server state
class SearchTab:
    def __init__(self, sid: int, query: str, lists: int) -> None:
        self.sid, self.query, self.lists = sid, query, lists
        self.state = "searching"            # searching | finished | stopped
        self.ok = self.err = 0
        self.packs: list[dict] = []

    def to_dict(self) -> dict:
        """The header only: the packs (megabytes with many searches) come from
        ``GET /api/search/{sid}``, so the first message stays light on a phone."""
        return {"sid": self.sid, "query": self.query, "lists": self.lists, "state": self.state,
                "ok": self.ok, "err": self.err, "count": len(self.packs)}


class WebState:
    def __init__(self, engine: Engine, *, secret_path: Path,
                 allowed_hosts: tuple[str, ...] = (), app_key: str | None = None) -> None:
        if app_key is not None and not app_key:
            raise ValueError("app_key vuota")
        self.engine = engine
        self.allowed_hosts = allowed_hosts
        # the Android app: its key (a cookie) is the only way in, the password never counts
        self.app_key = app_key
        for path in (engine.settings_path, engine.archive.path):   # written by older versions
            try:
                if path.exists() and path.stat().st_mode & 0o077:
                    path.chmod(0o600)
            except OSError as e:
                log.warning("impossibile proteggere %s: %s", path.name, e)
        s = engine.settings
        # first start: whoever reaches the page first must also read the service log
        self.shutting_down = False
        self.setup_code: str | None = (
            new_setup_code() if s.web_require_password and not s.web_password_hash
            and app_key is None else None)
        self.hub = Hub()
        self.sessions = Sessions(secret_path)
        self.limiter = LoginLimiter()
        self.tabs: dict[int, SearchTab] = {}
        self.running_sid: int | None = None
        self.latest_sid: int | None = None
        self.lists_ok = self.lists_seen = 0
        self.lists_total: int | None = None
        self.news: dict | None = None
        self.news_error: str | None = None
        self.verify_task: asyncio.Future | None = None
        self.last_status: dict | None = None
        self.detach: Callable[[], None] = lambda: None
        self.ticker: asyncio.Future | None = None
        self._tasks: set[asyncio.Future] = set()
        self.probes = 0                     # connection tests running

    # -------------------------------------------------------------- auth
    @property
    def settings(self) -> Settings:
        return self.engine.settings

    def token_ok(self, token: str | None) -> bool:
        if self.app_key is not None:
            return isinstance(token, str) and hmac.compare_digest(
                token.encode("utf-8", "surrogateescape"), self.app_key.encode("utf-8"))
        s = self.settings
        if not s.web_require_password:
            return True
        return self.sessions.valid(token, s.web_password_hash)

    def authorized(self, request: web.Request) -> bool:
        return self.token_ok(request.cookies.get(COOKIE))

    def login_response(self, request: web.Request, body: dict) -> web.Response:
        resp = web.json_response(body)
        resp.set_cookie(COOKIE, self.sessions.issue(self.settings.web_password_hash),
                        max_age=SESSION_SECONDS, httponly=True, samesite="Strict", path="/",
                        secure=request.secure)
        return resp

    def drop_unauthorized(self) -> None:
        """Close the WebSockets of sessions that are no longer valid."""
        for c in list(self.hub.clients):
            if c.ws is not None and not self.token_ok(c.token):
                c.close()
                self.spawn(c.ws.close(code=4401, message=b"Sessione scaduta"))

    def spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def attempt(self, ip: str, check) -> bool:
        """Run a password/code ``check`` inside the login limits (429 when exceeded)."""
        if not self.limiter.begin(ip):
            raise ApiError(429, MSG_TOO_MANY)
        ok = False
        try:
            ok = bool(await check())
        finally:
            self.limiter.end(ip, ok=ok)
        return ok

    def verifying(self) -> bool:
        return self.verify_task is not None and not self.verify_task.done()

    # -------------------------------------------------------------- snapshot
    def status(self) -> dict:
        items = self.engine.manager.items()
        speed = sum(i.speed for i in items if i.state == State.DOWNLOADING)
        active = sum(i.state in ACTIVE for i in items)
        if self.lists_total is None:
            ok, total = 0, None
        else:
            ok, total = self.lists_ok, max(self.lists_total, self.lists_seen)
        return ser.status_to_dict(speed, active, self.engine.connected_networks(), ok, total)

    def snapshot(self) -> dict:
        s = self.settings
        timed = self.engine.log_backlog_timed()
        return {
            "settings": ser.settings_to_dict(s),
            "queue": [ser.item_to_dict(i) for i in self.engine.manager.items()],
            "status": self.status(),
            "news": self.news,
            "news_error": self.news_error,
            "tabs": [t.to_dict() for t in self.tabs.values()],
            "running": self.running_sid,
            "log": [line for _, line in timed],
            "log_times": [t for t, _ in timed],           # parallel to "log"
            "folders": [s.download_dir],
            "lists": self.engine.list_count(),
            "verifying": self.verifying(),
            # in the app the key is the only way in: no password, nothing to set up
            "auth": {"require_password": s.web_require_password and self.app_key is None,
                     "password_set": bool(s.web_password_hash) and self.app_key is None,
                     "app": self.app_key is not None},
        }

    def hello(self) -> str:
        return _dumps({"type": "hello", **self.snapshot()})

    # -------------------------------------------------------------- engine events
    def on_engine_event(self, name: str, data: dict) -> None:
        msg: dict | None = None
        if name == "packs_found":
            tab = self.tabs.get(data["sid"])
            if tab is None:                     # closed tab: dropped
                return
            packs = [ser.pack_to_dict(p) for p in data["packs"]]
            start = len(tab.packs)          # where they go: the page skips what it already has
            tab.packs.extend(packs)
            msg = {"sid": tab.sid, "packs": packs, "from": start}
        elif name == "list_outcome":
            sid, outcome = data["sid"], data["outcome"]
            tab = self.tabs.get(sid)
            if tab is not None:
                if outcome.ok:
                    tab.ok += 1
                else:
                    tab.err += 1
            if sid == self.latest_sid:
                self.lists_seen += 1
                self.lists_ok += bool(outcome.ok)
            msg = {"sid": sid, "outcome": ser.outcome_to_dict(outcome),
                   "ok": tab.ok if tab else 0, "err": tab.err if tab else 0}
        elif name == "search_finished":
            sid = data["sid"]
            tab = self.tabs.get(sid)
            if tab is not None and tab.state == "searching":
                tab.state = "finished"
            if self.running_sid == sid:
                self.running_sid = None
            msg = {"sid": sid}
        elif name in ("item_changed", "item_done"):
            msg = {"item": ser.item_to_dict(data["item"])}
        elif name == "news_ready":
            self.news, self.news_error = ser.news_to_dict(data["news"]), None
            msg = {"news": self.news}
        elif name == "news_failed":
            self.news_error = data["reason"]
            msg = {"reason": data["reason"]}
        elif name == "log":
            msg = {**data, "time": datetime.now().strftime("%H:%M:%S")}
        elif name == "lists_verified":
            # the status bar shows the checked lists too, as the desktop window does
            self.lists_ok, self.lists_total = data["ok"], data["total"]
            self.lists_seen = data["total"]
            msg = dict(data)
        elif name == "networks_changed":
            msg = dict(data)
        if msg is not None:
            self.hub.broadcast({"type": name, **msg})

    async def tick(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                status = self.status()
                if status != self.last_status:
                    self.last_status = status
                    self.hub.broadcast({"type": "tick", "status": status})
            except Exception:
                log.exception("aggiornamento della barra di stato fallito")


STATE = web.AppKey("state", WebState)
HUB = web.AppKey("hub", Hub)


def _st(request: web.Request) -> WebState:
    return request.app[STATE]


async def _body(request: web.Request) -> object:
    if not request.can_read_body:
        return {}
    try:
        text = await request.text()
        return json.loads(text) if text.strip() else {}
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, MSG_BAD_REQUEST) from None


async def _object(request: web.Request) -> dict:
    body = await _body(request)
    if not isinstance(body, dict):
        raise ApiError(400, MSG_BAD_REQUEST)
    return body


async def _in_thread(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


def _save_settings(st: WebState) -> None:
    try:
        st.engine.save_settings()
    except OSError as e:
        raise ApiError(500, f"Impossibile salvare le impostazioni: {e}") from e


# ---------------------------------------------------------------------- middleware
def _needs_session(path: str, app_key: bool = False) -> bool:
    if path == "/ws" or (app_key and path.startswith("/api/")):
        return True                         # with the app key even the auth routes need it
    return path.startswith("/api/") and path not in _PUBLIC_API


def _host_page_text(host: str | None) -> str:
    """What a person sees opening the page with a name the server does not know."""
    name = (host or "").rsplit(":", 1)[0] if not (host or "").startswith("[") else ""
    shown = name if _HOST_NAME.fullmatch(name) else ""
    lines = [MSG_HOST, ""]
    if shown:
        lines.append(f"Il nome «{shown}» non è tra quelli riconosciuti da xdccMule web.")
    lines.append("Aprilo con l'indirizzo IP del computer oppure riavvia il servizio "
                 "aggiungendo il nome con l'opzione --allowed-host "
                 f"{shown or 'NOME'}.")
    return "\n".join(lines) + "\n"


@web.middleware
async def guard(request: web.Request, handler):
    st = _st(request)
    path = request.path
    if st.shutting_down:                       # keep-alive connections still open after site.stop()
        return _error(503, MSG_SHUTDOWN)
    if not host_allowed(request.host, st.allowed_hosts):
        log.warning("richiesta per un indirizzo sconosciuto rifiutata: Host %s", request.host)
        if path == "/ws" or path.startswith("/api/"):
            return _error(403, MSG_HOST)
        return web.Response(status=403, text=_host_page_text(request.host))
    changes = request.method not in ("GET", "HEAD", "OPTIONS") or path == "/ws"
    if changes and not same_origin(request.headers.get("Origin"),
                                   request.headers.get("Sec-Fetch-Site"), request.host):
        log.warning("richiesta da un altro sito rifiutata: %s %s (Origin %s)", request.method,
                    path, request.headers.get("Origin"))
        return _error(403, MSG_ORIGIN)
    if _needs_session(path, st.app_key is not None) and not st.authorized(request):
        if st.app_key is not None:
            return _error(401, MSG_APP_KEY)
        if not st.settings.web_password_hash:
            return _error(401, MSG_SETUP, setup=True)
        return _error(401, MSG_LOGIN, login=True)
    try:
        return await handler(request)
    except ApiError as e:
        return _error(e.status, e.message)
    except web.HTTPException as e:
        if path.startswith("/api/"):
            text = {404: "Non trovato.", 405: "Metodo non consentito.",
                    413: MSG_TOO_BIG}.get(e.status, e.reason)
            return _error(e.status, text)
        raise


async def _security_headers(request: web.Request, response: web.StreamResponse) -> None:
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Content-Security-Policy", CSP)
    if request.path.startswith("/api/"):
        h["Cache-Control"] = "no-store"
    elif request.path == "/" or request.path.startswith("/static/"):
        h["Cache-Control"] = "no-cache"         # a new version is picked up at once


# ---------------------------------------------------------------------- auth routes
async def auth_state(request: web.Request) -> web.Response:
    st = _st(request)
    s = st.settings
    if st.app_key is not None:              # only reached with the key (see guard)
        return web.json_response({"require_password": False, "password_set": False,
                                  "authenticated": st.authorized(request),
                                  "setup_needed": False})
    return web.json_response({
        "require_password": s.web_require_password,
        "password_set": bool(s.web_password_hash),
        "authenticated": st.authorized(request),
        "setup_needed": s.web_require_password and not s.web_password_hash,
    })


async def auth_login(request: web.Request) -> web.Response:
    st = _st(request)
    s = st.settings
    if not s.web_require_password or st.app_key is not None:
        return web.json_response({"ok": True})
    ip = request.remote or "?"
    if st.limiter.blocked(ip):
        return _error(429, MSG_TOO_MANY)
    if not s.web_password_hash:
        return _error(409, MSG_SETUP, setup=True)
    password = (await _object(request)).get("password")
    stored = s.web_password_hash

    async def check() -> bool:
        return isinstance(password, str) and await _in_thread(verify_password, password, stored)
    if await st.attempt(ip, check):
        log.info("accesso web da %s", ip)
        return st.login_response(request, {"ok": True})
    log.warning("password errata da %s", ip)
    return _error(401, "Password errata.")


async def auth_logout(request: web.Request) -> web.Response:
    resp = web.json_response({"ok": True})
    if _st(request).app_key is not None:
        return resp                         # the key cookie belongs to the app, not the page
    resp.del_cookie(COOKIE, path="/")
    return resp


async def auth_setup(request: web.Request) -> web.Response:
    st = _st(request)
    s = st.settings
    if st.app_key is not None:
        return _error(409, MSG_APP_NO_PASSWORD)
    if not s.web_require_password or s.web_password_hash:
        return _error(409, "La password è già impostata.")
    body = await _object(request)
    code, password = body.get("code"), body.get("password")

    async def check() -> bool:
        return (isinstance(code, str) and st.setup_code is not None
                and _ASCII_CODE.fullmatch(code.strip()) is not None
                and hmac.compare_digest(code.strip().encode("ascii"),
                                        st.setup_code.encode("ascii")))
    if not await st.attempt(request.remote or "?", check):
        return _error(403, MSG_SETUP_CODE)
    problem = password_problem(password)
    if problem:
        return _error(400, problem)
    hashed = await _in_thread(hash_password, password)
    if s.web_password_hash:                  # another browser was quicker
        return _error(409, "La password è già impostata.")
    s.web_password_hash = hashed
    try:
        _save_settings(st)
    except ApiError:
        s.web_password_hash = ""
        raise
    st.sessions.rotate()
    st.setup_code = None
    log.info("password web creata da %s", request.remote)
    st.hub.broadcast({"type": "settings_changed", "settings": ser.settings_to_dict(s)})
    return st.login_response(request, {"ok": True})


# ---------------------------------------------------------------------- state, search
async def get_state(request: web.Request) -> web.Response:
    return web.json_response(_st(request).snapshot())


async def get_log(request: web.Request) -> web.Response:
    return web.json_response({"lines": _st(request).engine.log_backlog()})


async def search_start(request: web.Request) -> web.Response:
    st = _st(request)
    query = (await _object(request)).get("query")
    query = query.strip() if isinstance(query, str) else ""
    if not query:
        raise ApiError(400, "Scrivi cosa cercare.")
    if len(query) > QUERY_MAX:
        raise ApiError(400, f"La ricerca può avere al massimo {QUERY_MAX} caratteri.")
    add_history(st.settings, query)
    try:
        st.engine.save_settings()
    except OSError as e:
        log.warning("cronologia non salvata: %s", e)
    stopped = st.running_sid
    if stopped is not None and stopped in st.tabs:
        st.tabs[stopped].state = "stopped"
    total = st.engine.list_count()
    sid = st.engine.start_search(query)
    tab = SearchTab(sid, query, total)
    st.tabs[sid] = tab
    st.running_sid = st.latest_sid = sid
    st.lists_ok, st.lists_seen, st.lists_total = 0, 0, total
    while len(st.tabs) > MAX_TABS:
        old = next(iter(st.tabs))
        del st.tabs[old]
        st.hub.broadcast({"type": "search_closed", "sid": old})
    st.hub.broadcast({"type": "search_started", "tab": tab.to_dict(), "stopped": stopped})
    return web.json_response({"sid": sid, "tab": tab.to_dict()})


def _tab_of(request: web.Request) -> SearchTab:
    try:
        tab = _st(request).tabs.get(int(request.match_info["sid"]))
    except ValueError:
        tab = None
    if tab is None:
        raise ApiError(404, "Ricerca non trovata.")
    return tab


async def search_packs(request: web.Request) -> web.Response:
    tab = _tab_of(request)
    return web.json_response({"sid": tab.sid, "packs": tab.packs}, dumps=_dumps)


def _stop_running(st: WebState) -> int | None:
    sid, st.running_sid = st.running_sid, None
    st.engine.cancel_search()
    if sid is not None:
        tab = st.tabs.get(sid)
        if tab is not None and tab.state == "searching":
            tab.state = "stopped"
        st.hub.broadcast({"type": "search_stopped", "sid": sid})
    return sid


async def search_cancel(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "sid": _stop_running(_st(request))})


async def search_close(request: web.Request) -> web.Response:
    st = _st(request)
    sid = _tab_of(request).sid
    if sid == st.running_sid:
        _stop_running(st)
    del st.tabs[sid]
    st.hub.broadcast({"type": "search_closed", "sid": sid})
    return web.json_response({"ok": True})


# ---------------------------------------------------------------------- downloads
async def download_add(request: web.Request) -> web.Response:
    st = _st(request)
    body = await _object(request)
    try:
        pack = ser.pack_from_dict(body.get("pack"))
    except ValueError:
        raise ApiError(400, "Pacchetto non valido.") from None
    dest = body.get("dest")
    if dest not in (None, ""):
        allowed = {str(Path(st.settings.download_dir).expanduser())}
        if not isinstance(dest, str) or str(Path(dest).expanduser()) not in allowed:
            raise ApiError(400, "Cartella non consentita.")
    destination = body.get("destination")
    if destination is not None and not isinstance(destination, str):
        raise ApiError(400, MSG_BAD_REQUEST)
    try:
        item = st.engine.manager.add(pack, dest_dir=dest or None, destination=destination or None)
    except ValueError:
        raise ApiError(400, "Destinazione sconosciuta: scegline un'altra.") from None
    return web.json_response({"item": ser.item_to_dict(item)})


def _item(st: WebState, id: str):
    item = next((i for i in st.engine.manager.items() if i.id == id), None)
    if item is None:
        raise ApiError(404, "Download non trovato.")
    return item


async def download_action(request: web.Request) -> web.Response:
    st = _st(request)
    mgr = st.engine.manager
    id, action = request.match_info["id"], request.match_info["action"]
    body = await _object(request)
    item = _item(st, id)
    if action == "stop":
        mgr.stop(id)
    elif action == "resume":
        mgr.resume(id)
    else:
        delete_partial = body.get("delete_partial", False)
        delete_local = body.get("delete_local", False)
        if not isinstance(delete_partial, bool) or not isinstance(delete_local, bool):
            raise ApiError(400, MSG_BAD_REQUEST)
        # delete_local: the complete file of a copy that did not happen (the manager deletes it
        # only for a pending copy, never a file that was already on the disk)
        mgr.remove(id, delete_partial=delete_partial,
                   delete_local=delete_local and copy_pending(item) and not item.found_local)
        st.hub.broadcast({"type": "item_removed", "id": id})
        return web.json_response({"ok": True, "id": id})
    return web.json_response({"item": ser.item_to_dict(item)})


async def download_destination(request: web.Request) -> web.Response:
    """«Copia su…»: another destination for a downloaded file whose copy failed."""
    st = _st(request)
    id = request.match_info["id"]
    body = await _object(request)
    item = _item(st, id)
    destination = body.get("destination")
    if not isinstance(destination, str) or not destination:
        raise ApiError(400, MSG_BAD_REQUEST)
    if dmod.get_destination(st.settings, destination) is None:
        raise ApiError(400, "Destinazione sconosciuta: scegline un'altra.")
    try:
        st.engine.manager.set_destination(id, destination)
    except LookupError:
        raise ApiError(404, "Download non trovato.") from None
    except ValueError as e:
        raise ApiError(409, str(e)) from None
    return web.json_response({"item": ser.item_to_dict(item)})


# ---------------------------------------------------------------------- archive
def _text(d: dict, key: str, default: str = "") -> str:
    v = d.get(key, default)
    if not isinstance(v, str):
        raise ApiError(400, "Archivio non valido.")
    return v


def _flag(d: dict, key: str, default: bool | None) -> bool | None:
    v = d.get(key, default)
    if v is not None and not isinstance(v, bool):
        raise ApiError(400, "Archivio non valido.")
    return v


def networks_from_json(data: object) -> list[Network]:
    """The Archive window's rules applied to a whole list sent by the browser."""
    if not isinstance(data, list):
        raise ApiError(400, "Archivio non valido.")
    networks = []
    for i, n in enumerate(data, 1):
        if not isinstance(n, dict) or not isinstance(n.get("channels", []), list):
            raise ApiError(400, "Archivio non valido.")
        name, server = _text(n, "name"), _text(n, "server")
        port = n.get("port", 6667)
        label = name.strip() or f"Rete {i}"
        problem = validate_network(name, server, port)
        if problem:
            raise ApiError(400, f"{label}: {problem}")
        channels = []
        for j, c in enumerate(n.get("channels", []), 1):
            if not isinstance(c, dict):
                raise ApiError(400, "Archivio non valido.")
            cname, url = _text(c, "name"), _text(c, "list_url")
            problem = validate_channel(cname, url)
            if problem:
                raise ApiError(400, f"{label}, canale {cname.strip() or j}: {problem}")
            check = c.get("last_check")
            if check is not None and not isinstance(check, str):
                raise ApiError(400, "Archivio non valido.")
            channels.append(Channel(
                name=cname.strip(), list_url=url.strip(), category=_text(c, "category").strip(),
                restricted=bool(_flag(c, "restricted", False)),
                enabled=bool(_flag(c, "enabled", True)), last_check=check,
                last_ok=_flag(c, "last_ok", None)))
        networks.append(Network(
            name=name.strip(), server=server.strip(), port=port,
            ssl=bool(_flag(n, "ssl", False)), site=_text(n, "site"),
            nickserv_password=_text(n, "nickserv_password"), channels=channels))
    return networks


def _archive_payload(st: WebState, networks: list[Network] | None = None) -> dict:
    if networks is None:
        networks = st.engine.archive.load()
    return {"networks": [ser.network_to_dict(n) for n in networks],
            "count": sum(c.enabled for n in networks for c in n.channels)}


def _archive_changed(st: WebState) -> dict:
    payload = _archive_payload(st)
    st.hub.broadcast({"type": "archive_changed", **payload})
    return payload


def _not_verifying(st: WebState) -> None:
    if st.verifying():
        raise ApiError(409, MSG_VERIFYING)


def _save_archive(st: WebState, networks: list[Network]) -> None:
    try:
        st.engine.archive.save(networks)
    except OSError as e:
        raise ApiError(500, f"Impossibile salvare l'archivio: {e}") from e


async def archive_get(request: web.Request) -> web.Response:
    return web.json_response(_archive_payload(_st(request)))


async def archive_put(request: web.Request) -> web.Response:
    st = _st(request)
    body = await _object(request)
    _not_verifying(st)
    _save_archive(st, networks_from_json(body.get("networks")))
    return web.json_response(_archive_changed(st))


async def archive_import(request: web.Request) -> web.Response:
    st = _st(request)
    _not_verifying(st)
    field = None
    if request.content_type.startswith("multipart/"):
        form = await request.post()
        field = form.get("file")
    if field is None or not hasattr(field, "file"):
        raise ApiError(400, "Scegli un file DataBase.db.")
    text = read_text_tolerant(field.file.read())
    if not parse_database_db(text):
        raise ApiError(400, "Il file non contiene reti: è un DataBase.db?")
    try:
        added = st.engine.archive.import_db(text)
    except OSError as e:
        raise ApiError(500, f"Impossibile salvare l'archivio: {e}") from e
    payload = _archive_changed(st)
    return web.json_response({"added": added, "message": f"Aggiunti {added} canali", **payload})


async def archive_verify(request: web.Request) -> web.Response:
    st = _st(request)
    if st.verifying():
        raise ApiError(409, "Verifica delle liste già in corso.")

    def progress(done: int, total: int) -> None:
        st.hub.broadcast({"type": "verify_progress", "done": done, "total": total})

    async def run() -> None:
        try:
            await st.engine.verify_lists(on_progress=progress)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("verifica delle liste fallita")
            st.engine.emit_log(f"[Archivio] verifica delle liste non riuscita: {exc}")
            st.hub.broadcast({"type": "verify_failed", "reason": str(exc)})
        else:
            _archive_changed(st)
    st.verify_task = asyncio.ensure_future(run())
    return web.json_response({"started": True}, status=202)


async def archive_disable_failing(request: web.Request) -> web.Response:
    st = _st(request)
    _not_verifying(st)
    networks = st.engine.archive.load()
    n = disable_failing(networks)
    _save_archive(st, networks)
    return web.json_response({"disabled": n, "message": f"Disattivati {n} canali",
                              **_archive_changed(st)})


# ---------------------------------------------------------------------- settings
async def settings_get(request: web.Request) -> web.Response:
    return web.json_response(ser.settings_to_dict(_st(request).settings))


def _apply(s: Settings, new: Settings) -> None:
    for f in fields(Settings):              # in place: the manager holds a reference
        setattr(s, f.name, getattr(new, f.name))


async def settings_put(request: web.Request) -> web.Response:
    st = _st(request)
    s = st.settings
    changes = await _body(request)
    current = changes.pop("current_password", None) if isinstance(changes, dict) else None
    try:
        new = updated_settings(s, changes)
    except SettingsError as e:
        raise ApiError(400, e.message) from None
    if st.app_key is not None:              # the app never asks for a password
        new.web_require_password = s.web_require_password
        new.web_password_hash = s.web_password_hash
    enabling = new.web_require_password and not s.web_require_password
    if enabling and not new.web_password_hash:
        raise ApiError(400, "Imposta prima una password.")
    if s.web_require_password and not new.web_require_password and s.web_password_hash:
        stored = s.web_password_hash          # a forgotten open tab is not enough

        async def check() -> bool:
            return isinstance(current, str) and await _in_thread(
                verify_password, current, stored)
        if not await st.attempt(request.remote or "?", check):
            raise ApiError(403, "Per disattivare la password scrivi quella attuale.")
    old = updated_settings(s, {})
    # destinations may have changed while the password was checked: keep the current ones
    new.destinations = [dict(d) for d in s.destinations]
    if dmod.get_destination(s, new.default_destination) is None:
        new.default_destination = LOCAL_DESTINATION
    _apply(s, new)
    try:
        _save_settings(st)
    except ApiError:
        _apply(s, old)
        raise
    st.engine.manager.schedule()
    body = ser.settings_to_dict(s)
    st.hub.broadcast({"type": "settings_changed", "settings": body})
    if enabling:
        st.sessions.rotate()                # sessions from before it was turned off
        st.drop_unauthorized()
        return st.login_response(request, body)
    return web.json_response(body)


async def settings_password(request: web.Request) -> web.Response:
    st = _st(request)
    s = st.settings
    if st.app_key is not None:
        return _error(409, MSG_APP_NO_PASSWORD)
    body = await _object(request)
    ip = request.remote or "?"
    if st.limiter.blocked(ip):
        return _error(429, MSG_TOO_MANY)
    if s.web_password_hash:
        current, stored = body.get("current"), s.web_password_hash

        async def check() -> bool:
            return isinstance(current, str) and await _in_thread(
                verify_password, current, stored)
        if not await st.attempt(ip, check):
            raise ApiError(400, "La password attuale non è corretta.")
    problem = password_problem(body.get("new"))
    if problem:
        raise ApiError(400, problem)
    old = s.web_password_hash
    s.web_password_hash = await _in_thread(hash_password, body["new"])
    try:
        _save_settings(st)
    except ApiError:
        s.web_password_hash = old
        raise
    st.sessions.rotate()
    st.drop_unauthorized()
    log.info("password web cambiata da %s", ip)
    settings = ser.settings_to_dict(s)
    st.hub.broadcast({"type": "settings_changed", "settings": settings})
    return st.login_response(request, {"ok": True, "settings": settings})


# ---------------------------------------------------------------------- destinations
def _destinations_payload(s: Settings) -> dict:
    return {"destinations": [dmod.public(d) for d in dmod.list_destinations(s)],
            "default_destination": s.default_destination}


def _settings_changed(st: WebState) -> None:
    st.hub.broadcast({"type": "settings_changed", "settings": ser.settings_to_dict(st.settings)})


def _stored(s: Settings, dest_id: str) -> dmod.Destination | None:
    """A saved network destination (never the local folder)."""
    entry = next((d for d in s.destinations if d.get("id") == dest_id), None)
    return dmod.from_stored(entry) if entry is not None else None


def _network_dest(s: Settings, dest_id: str) -> dmod.Destination:
    if dest_id == LOCAL_DESTINATION:
        raise ApiError(400, MSG_DEST_LOCAL)
    dest = _stored(s, dest_id)
    if dest is None:
        raise ApiError(404, MSG_DEST_UNKNOWN)
    return dest


def _same_server(a: dmod.Destination, b: dmod.Destination) -> bool:
    return (a.kind, a.host, dmod.port_of(a)) == (b.kind, b.host, dmod.port_of(b))


def _from_form(previous: dmod.Destination | None, body: dict, s: Settings) -> dmod.Destination:
    """``merged`` of what the page sent; a saved password or key is kept only for the same
    server (and not when FTPS is switched off): it never receives it (it has to be typed again)."""
    ids = {d.get("id") for d in s.destinations}
    dest = dmod.merged(previous, body, ids)
    downgraded = previous is not None and previous.ftps and not dest.ftps   # FTPS -> plain
    if previous is not None and (not _same_server(dest, previous) or downgraded):
        wiped = replace(previous, password="", key="", passphrase="")
        dest = dmod.merged(wiped, body, ids)
    return dest


async def _checked(dest: dmod.Destination) -> None:
    errors = dmod.validate(dest)
    if not errors and dest.kind == "sftp" and dest.key:
        problem = await dmod.key_problem(dest)
        if problem:
            errors = [problem]
    if errors:
        raise ApiError(400, "; ".join(errors) + ".")


def _save_destinations(st: WebState, entries: list[dict], default: str | None = None) -> None:
    s = st.settings
    old, old_default = s.destinations, s.default_destination
    s.destinations = entries
    if default is not None:
        s.default_destination = default
    try:
        _save_settings(st)
    except ApiError:
        s.destinations, s.default_destination = old, old_default
        raise
    _settings_changed(st)


async def destinations_get(request: web.Request) -> web.Response:
    return web.json_response(_destinations_payload(_st(request).settings))


async def destination_create(request: web.Request) -> web.Response:
    st = _st(request)
    body = await _object(request)
    dest = _from_form(None, body, st.settings)
    await _checked(dest)
    s = st.settings
    if dest.id in {d.get("id") for d in s.destinations}:     # taken while the key was read
        dest.id = dmod.new_id({d.get("id") for d in s.destinations})
    _save_destinations(st, [*s.destinations, dmod.to_stored(dest)])
    log.info("destinazione aggiunta: %s (%s)", dest.name, dmod.label(dest))
    return web.json_response({"destination": dmod.public(dest), **_destinations_payload(s)})


async def destination_update(request: web.Request) -> web.Response:
    st = _st(request)
    dest_id = request.match_info["id"]
    body = await _object(request)
    dest = _from_form(_network_dest(st.settings, dest_id), body, st.settings)
    await _checked(dest)
    s = st.settings
    if _stored(s, dest_id) is None:                           # deleted meanwhile
        raise ApiError(404, MSG_DEST_UNKNOWN)
    entries = [dmod.to_stored(dest) if d.get("id") == dest_id else d for d in s.destinations]
    _save_destinations(st, entries)
    log.info("destinazione modificata: %s (%s)", dest.name, dmod.label(dest))
    return web.json_response({"destination": dmod.public(dest), **_destinations_payload(s)})


async def destination_delete(request: web.Request) -> web.Response:
    st = _st(request)
    s = st.settings
    dest = _network_dest(s, request.match_info["id"])
    # items already queued for it keep their place: their copy fails with a clear message
    default = LOCAL_DESTINATION if s.default_destination == dest.id else None
    _save_destinations(st, [d for d in s.destinations if d.get("id") != dest.id], default)
    log.info("destinazione eliminata: %s", dest.name)
    return web.json_response({"ok": True, **_destinations_payload(s)})


def _probe_fn(st: WebState):
    return getattr(st.engine, "probe_destination", None) or dmod.test


async def _probe(st: WebState, dest: dmod.Destination, trust: str | None) -> dmod.ProbeResult:
    if st.probes >= MAX_PROBES:
        raise ApiError(429, MSG_PROBES)
    st.probes += 1
    try:
        probe = _probe_fn(st)
        # a server is trusted only when the person said so for the fingerprint shown
        return await (probe(dest) if trust is None else probe(dest, trust=trust))
    finally:
        st.probes -= 1


def _probe_dict(r: dmod.ProbeResult) -> dict:
    return {"ok": r.ok, "message": r.message, "temporary": r.temporary,
            "fingerprint": r.fingerprint, "needs_trust": r.needs_trust, "pinned": r.pinned}


async def destination_test_unsaved(request: web.Request) -> web.Response:
    """Test what the form holds, before saving it (``id``: the destination being edited,
    whose saved password or key is used when the field is left empty)."""
    st = _st(request)
    body = await _object(request)
    dest_id = body.get("id")
    if dest_id is not None and not isinstance(dest_id, str):
        raise ApiError(400, MSG_BAD_REQUEST)
    previous = _network_dest(st.settings, dest_id) if dest_id else None
    dest = _from_form(previous, body, st.settings)
    r = await _probe(st, dest, None)              # nothing is pinned: it is not saved
    return web.json_response({**_probe_dict(r), "pinned": False})


async def destination_test(request: web.Request) -> web.Response:
    st = _st(request)
    dest_id = request.match_info["id"]
    body = await _object(request)
    trust = body.get("trust")
    if trust is not None and not isinstance(trust, str):
        raise ApiError(400, MSG_BAD_REQUEST)
    dest = _network_dest(st.settings, dest_id)
    before = (dest.host_key, dest.tls_fingerprint)
    r = await _probe(st, dest, trust.strip() if trust and trust.strip() else None)
    pinned = r.pinned and (dest.host_key, dest.tls_fingerprint) != before
    if pinned:
        s = st.settings
        now = _stored(s, dest_id)
        # saved only onto the same server (the form may have been saved meanwhile)
        if now is not None and _same_server(now, dest) and now.ftps == dest.ftps:
            now.host_key, now.tls_fingerprint = dest.host_key, dest.tls_fingerprint
            entries = [dmod.to_stored(now) if d.get("id") == dest_id else d
                       for d in s.destinations]
            _save_destinations(st, entries)
            log.info("impronta del server confermata per %s", dmod.label(now))
        else:
            pinned = False
    return web.json_response({**_probe_dict(r), "pinned": pinned,
                              **_destinations_payload(st.settings)})


async def news_refresh(request: web.Request) -> web.Response:
    _st(request).engine.refresh_news()
    return web.json_response({"started": True}, status=202)


# ---------------------------------------------------------------------- WebSocket, page
async def websocket(request: web.Request) -> web.WebSocketResponse:
    st = _st(request)
    ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=64 * 1024)
    await ws.prepare(request)
    client = WsClient(ws.send_str, st.hello, on_fail=lambda: st.spawn(ws.close()))
    client.token, client.ws = request.cookies.get(COOKIE), ws
    detach = st.hub.add(client)
    writer = asyncio.ensure_future(client.run())
    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT and msg.data == "ping":
                client.push('{"type": "pong"}')
    finally:
        detach()
        client.close()
        await asyncio.gather(writer, return_exceptions=True)
    return ws


def _page(static_dir: Path):
    async def index(request: web.Request) -> web.FileResponse:
        return web.FileResponse(static_dir / "index.html")
    return index


# ---------------------------------------------------------------------- app
def create_app(engine: Engine, *, static_dir: Path = STATIC_DIR, icons_dir: Path = ICONS_DIR,
               tick_interval: float = TICK_INTERVAL, secret_path: Path | None = None,
               allowed_hosts: Iterable[str] = (), app_key: str | None = None
               ) -> web.Application:
    st = WebState(engine, secret_path=secret_path or engine.data_dir / "web_secret",
                  allowed_hosts=tuple(allowed_hosts), app_key=app_key)
    app = web.Application(middlewares=[guard], client_max_size=MAX_UPLOAD)
    app[STATE] = st
    app[HUB] = st.hub
    r = app.router
    r.add_get("/api/auth/state", auth_state)
    r.add_post("/api/auth/login", auth_login)
    r.add_post("/api/auth/logout", auth_logout)
    r.add_post("/api/auth/setup", auth_setup)
    r.add_get("/api/state", get_state)
    r.add_get("/api/log", get_log)
    r.add_post("/api/search", search_start)
    r.add_post("/api/search/cancel", search_cancel)
    r.add_get("/api/search/{sid}", search_packs)
    r.add_post("/api/search/{sid}/close", search_close)
    r.add_post("/api/downloads", download_add)
    r.add_post("/api/downloads/{id}/{action:stop|resume|remove}", download_action)
    r.add_post("/api/downloads/{id}/destination", download_destination)
    r.add_get("/api/archive", archive_get)
    r.add_put("/api/archive", archive_put)
    r.add_post("/api/archive/import", archive_import)
    r.add_post("/api/archive/verify", archive_verify)
    r.add_post("/api/archive/disable-failing", archive_disable_failing)
    r.add_get("/api/settings", settings_get)
    r.add_put("/api/settings", settings_put)
    r.add_post("/api/settings/password", settings_password)
    r.add_post("/api/news/refresh", news_refresh)
    r.add_get("/api/destinations", destinations_get)
    r.add_post("/api/destinations", destination_create)
    r.add_post("/api/destinations/test", destination_test_unsaved)
    r.add_put("/api/destinations/{id}", destination_update)
    r.add_delete("/api/destinations/{id}", destination_delete)
    r.add_post("/api/destinations/{id}/test", destination_test)
    r.add_get("/ws", websocket)
    r.add_get("/", _page(Path(static_dir)))
    r.add_static("/static", Path(static_dir), follow_symlinks=False)
    r.add_static("/icons", Path(icons_dir), follow_symlinks=False)
    app.on_response_prepare.append(_security_headers)

    async def on_startup(app: web.Application) -> None:
        st.detach = engine.add_listener(st.on_engine_event)
        st.last_status = st.status()
        st.ticker = asyncio.ensure_future(st.tick(tick_interval))

    async def on_shutdown(app: web.Application) -> None:
        for c in list(st.hub.clients):
            c.close()
            if c.ws is not None:
                await c.ws.close(code=WSCloseCode.GOING_AWAY, message=b"Arresto del servizio")

    async def on_cleanup(app: web.Application) -> None:
        st.detach()
        tasks = [t for t in (st.ticker, st.verify_task, *st._tasks) if t is not None]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)
    return app


# ---------------------------------------------------------------------- service
def _lan_address() -> str | None:
    """The address other devices at home use (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


async def serve(engine: Engine, host: str, port: int, *, static_dir: Path = STATIC_DIR,
                on_ready: Callable[[int], None] | None = None,
                allowed_hosts: Iterable[str] = (), stop: asyncio.Event | None = None,
                app_key: str | None = None,
                on_error: Callable[[str], None] | None = None) -> int:
    """Run server and engine until SIGINT/SIGTERM or ``stop``; returns the exit code.

    The port is taken before the engine starts: a busy port starts no download. Port 0
    takes a free one (``on_ready`` gets the real one). Signals are only handled on the
    main thread; elsewhere (the Android service) ``stop`` is the way to end. ``on_error``
    gets the Italian message when it cannot start (busy port, locked data folder).
    """
    def fail(msg: str) -> int:
        print(msg, file=sys.stderr, flush=True)
        if on_error is not None:
            try:
                on_error(msg)
            except Exception:
                log.exception("on_error fallito")
        return 1
    app = create_app(engine, static_dir=static_dir, allowed_hosts=allowed_hosts,
                     app_key=app_key)
    runner = web.AppRunner(app, handle_signals=False, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    try:
        await site.start()
    except OSError as e:
        await runner.cleanup()
        if e.errno == errno.EADDRINUSE:
            msg = (f"La porta {port} è già in uso: chiudi il programma che la usa "
                   f"oppure avvia xdccMule web con un'altra porta (--port).")
        else:
            msg = f"Impossibile mettersi in ascolto su {host}:{port}: {e.strerror or e}"
        return fail(msg)
    bound = site._server.sockets[0].getsockname()[1] if site._server else port
    if stop is None:
        stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed = []
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
                installed.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                pass
    try:
        try:
            await engine.start()
        except DataDirLocked as e:            # the Mac app or another service on this folder
            return fail(str(e))       # stop() below leaves that folder alone
        engine.refresh_news()
        log.info("xdccMule web in ascolto su http://%s:%d", host, bound)
        if host in ("0.0.0.0", "::"):
            lan = _lan_address()
            if lan:
                log.info("dagli altri dispositivi di casa: http://%s:%d", lan, bound)
        code = app[STATE].setup_code
        if code:
            print(f"Codice di configurazione: {code}", flush=True)
            log.info("Prima di usare xdccMule web crea una password: la pagina chiede "
                     "il codice di configurazione %s", code)
        if on_ready is not None:
            on_ready(bound)
        await stop.wait()
        log.info("Arresto in corso: salvo la coda e chiudo le connessioni…")
    finally:
        for sig in installed:
            loop.remove_signal_handler(sig)
        try:
            app[STATE].shutting_down = True
            await site.stop()                 # no new requests while the engine stops
            await engine.stop()
        finally:
            await runner.cleanup()
    log.info("xdccMule web fermato")
    return 0
