"""Download queue: IRC request → DCC transfer → done, with resume and persistence."""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import re
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from pathlib import Path
from typing import Callable

from xdccmule.core.archive import ArchiveStore
from xdccmule.core.dcc import (
    DccError, Progress, finalize, part_path, receive_active, receive_passive,
)
from xdccmule.core.irc.botmsg import BotEvent, classify_bot_message
from xdccmule.core.irc.connection import IrcConnection, IrcError
from xdccmule.core.irc.protocol import (
    DccOffer, format_dcc_resume, format_dcc_send_reply, safe_filename,
)
from xdccmule.core.models import Network
from xdccmule.core.netpool import NetworkPool
from xdccmule.core.search import Pack
from xdccmule.core.settings import Settings, write_json_atomic

log = logging.getLogger(__name__)

OFFER_TIMEOUT = 120.0        # wait for DCC SEND after "xdcc send" (suspended in the bot queue)
ACCEPT_TIMEOUT = 15.0        # wait for DCC ACCEPT after DCC RESUME
JOIN_TIMEOUT = 20.0
SAVE_INTERVAL = 1.0          # at most one queue save per second during transfers

ERR_NO_BOT = "bot non presente nel canale"
ERR_NO_ANSWER = "il bot non ha risposto"
ERR_LOST = "connessione al server persa"


class State(StrEnum):
    WAITING = "in attesa"
    CONNECTING = "connessione"
    REQUESTED = "richiesto"
    BOT_QUEUE = "in coda dal bot"
    DOWNLOADING = "in download"
    DONE = "completato"
    ERROR = "errore"
    STOPPED = "fermato"


IDLE_STATES = {State.WAITING, State.DONE, State.ERROR, State.STOPPED}
_ASKED_STATES = {State.REQUESTED, State.BOT_QUEUE}


@dataclass
class DownloadItem:
    id: str
    pack: Pack
    state: State
    total: int
    received: int = 0
    speed: float = 0
    queue_position: int | None = None
    error: str = ""
    part_file: str = ""
    final_file: str = ""


class _Fail(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Run:
    item: DownloadItem
    network: str
    inbox: asyncio.Queue = field(default_factory=asyncio.Queue)
    task: asyncio.Task | None = None
    conn: IrcConnection | None = None
    fail_reason: str = ""          # set before cancelling: the item goes to ERROR


def _ip_int(ip: str) -> int:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if not isinstance(addr, ipaddress.IPv4Address):
        raise _Fail("indirizzo locale non IPv4: trasferimento passivo impossibile")
    return int(addr)


_SEPARATORS = re.compile(r"[\s._\-]+")


def norm_name(name: str) -> str:
    """Compare file names loosely: lists truncate and swap spaces, dots, _ and -."""
    return _SEPARATORS.sub(" ", safe_filename(name).casefold()).strip()


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class DownloadManager:
    def __init__(self, archive: ArchiveStore, settings: Settings, queue_path: Path,
                 pool: NetworkPool, on_change: Callable[[DownloadItem], None],
                 on_log: Callable[[str], None], *,
                 offer_timeout: float = OFFER_TIMEOUT, accept_timeout: float = ACCEPT_TIMEOUT,
                 join_timeout: float = JOIN_TIMEOUT, save_interval: float = SAVE_INTERVAL) -> None:
        self._archive = archive
        self._settings = settings
        self._queue_path = Path(queue_path)
        self._pool = pool
        self._on_change = on_change
        self._on_log = on_log
        self._offer_timeout = offer_timeout
        self._accept_timeout = accept_timeout
        self._join_timeout = join_timeout
        self._save_interval = save_interval
        self._items: list[DownloadItem] = []
        self._runs: dict[str, _Run] = {}
        self._join_failed: set[str] = set()       # networks whose last join timed out
        self._background: set[asyncio.Task] = set()
        self._started = False
        self._shutting_down = False
        self._last_save = 0.0
        self._save_handle: asyncio.TimerHandle | None = None
        pool.add_listener(self._on_net_event)

    # ------------------------------------------------------------------ public API
    def items(self) -> list[DownloadItem]:
        return list(self._items)

    def add(self, pack: Pack) -> DownloadItem:
        for it in self._items:
            p = it.pack
            if (p.network.lower(), p.bot.lower(), p.number) == \
                    (pack.network.lower(), pack.bot.lower(), pack.number) and it.state != State.DONE:
                if it.state in (State.STOPPED, State.ERROR):
                    self.resume(it.id)
                return it
        item = DownloadItem(id=uuid.uuid4().hex[:12], pack=pack, state=State.WAITING,
                            total=pack.size_bytes)
        self._items.append(item)
        self._log(f"in coda: {pack.filename} (#{pack.number} da {pack.bot} su {pack.network})")
        self._changed(item, save=True)
        self.schedule()
        return item

    def stop(self, id: str) -> None:
        item = self._find(id)
        if item is None or item.state in (State.DONE, State.STOPPED):
            return
        self._cancel_run(item)
        self._set(item, State.STOPPED, speed=0, queue_position=None)
        self.schedule()

    def resume(self, id: str) -> None:
        item = self._find(id)
        if item is None or item.state not in (State.STOPPED, State.ERROR):
            return
        self._set(item, State.WAITING, error="")
        self.schedule()

    def remove(self, id: str, delete_partial: bool = False) -> None:
        item = self._find(id)
        if item is None:
            return
        run = self._cancel_run(item)
        self._items.remove(item)
        if delete_partial and item.part_file:
            part = Path(item.part_file)
            if run is not None and run.task is not None and not run.task.done():
                run.task.add_done_callback(lambda _t: self._unlink(part))
            else:
                self._unlink(part)
        self._save()
        self.schedule()

    def schedule(self) -> None:
        """Start WAITING items while slots are free (one at a time per bot)."""
        if not self._started or self._shutting_down:
            return
        busy = {self._bot_key(r.item) for r in self._runs.values()}
        for item in self._items:
            if len(self._runs) >= max(1, self._settings.max_parallel):
                break
            if item.state != State.WAITING or self._bot_key(item) in busy:
                continue
            busy.add(self._bot_key(item))
            run = _Run(item=item, network=item.pack.network.lower())
            self._runs[item.id] = run
            run.task = asyncio.create_task(self._run(run))

    async def start(self) -> None:
        self._load()
        self._started = True
        self.schedule()

    async def shutdown(self) -> None:
        self._shutting_down = True
        runs = list(self._runs.values())
        for run in runs:
            if run.task is not None:
                run.task.cancel()
        tasks = [r.task for r in runs if r.task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
        self._save()

    # ------------------------------------------------------------------ helpers
    def _find(self, id: str) -> DownloadItem | None:
        return next((i for i in self._items if i.id == id), None)

    @staticmethod
    def _bot_key(item: DownloadItem) -> tuple[str, str]:
        return item.pack.network.lower(), item.pack.bot.lower()

    def _log(self, text: str) -> None:
        try:
            self._on_log(text)
        except Exception:
            log.exception("on_log failed")

    def _set(self, item: DownloadItem, state: State, **changes) -> None:
        item.state = state
        for k, v in changes.items():
            setattr(item, k, v)
        self._changed(item, save=True)

    def _changed(self, item: DownloadItem, save: bool = False) -> None:
        try:
            self._on_change(item)
        except Exception:
            log.exception("on_change failed")
        if save:
            self._save()
        else:
            self._save_soon()

    def _unlink(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            self._log(f"impossibile cancellare {path.name}: {e}")

    def _cancel_run(self, item: DownloadItem) -> _Run | None:
        run = self._runs.get(item.id)
        if run is None or run.task is None or run.task.done():
            return run
        if item.state in _ASKED_STATES and run.conn is not None:
            self._spawn(self._send_remove(run.conn, item.pack))
        run.task.cancel()
        return run

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _send_remove(self, conn: IrcConnection, pack: Pack) -> None:
        with contextlib.suppress(IrcError):
            await conn.privmsg(pack.bot, f"xdcc remove #{pack.number}")
            self._log(f"richiesta annullata: xdcc remove #{pack.number} a {pack.bot}")

    # ------------------------------------------------------------------ persistence
    def _save_soon(self) -> None:
        if self._save_handle is not None:
            return
        wait = self._last_save + self._save_interval - time.monotonic()
        if wait <= 0:
            self._save()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._save()
            return
        self._save_handle = loop.call_later(wait, self._save)

    def _save(self) -> None:
        if self._save_handle is not None:
            self._save_handle.cancel()
            self._save_handle = None
        self._last_save = time.monotonic()
        data = {"version": 1, "items": [
            {**asdict(i), "state": i.state.value, "speed": 0} for i in self._items]}
        try:
            write_json_atomic(self._queue_path, data)
        except OSError as e:
            self._log(f"impossibile salvare la coda: {e}")

    def _load(self) -> None:
        try:
            raw = json.loads(self._queue_path.read_text(encoding="utf-8"))
            entries = raw["items"]
            if not isinstance(entries, list):
                raise ValueError("items non è una lista")
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as e:
            self._log(f"coda salvata illeggibile, riparto da una coda vuota ({e})")
            return
        pack_fields = {f.name for f in fields(Pack)}
        item_fields = {f.name for f in fields(DownloadItem)}
        for entry in entries:
            try:
                pack = Pack(**{k: v for k, v in entry["pack"].items() if k in pack_fields})
                values = {k: v for k, v in entry.items() if k in item_fields and k != "pack"}
                item = DownloadItem(**{**values, "pack": pack, "state": State(entry["state"])})
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                self._log(f"elemento della coda ignorato ({e})")
                continue
            if item.state not in (State.DONE, State.STOPPED):
                item.state = State.WAITING if self._settings.autostart_queue else State.STOPPED
                item.speed, item.queue_position = 0, None
                if item.part_file:
                    item.received = _size(Path(item.part_file))
            self._items.append(item)
        for item in self._items:
            self._changed(item)

    # ------------------------------------------------------------------ IRC events
    def _run_for(self, network: str, bot: str) -> _Run | None:
        key = (network.lower(), bot.lower())
        return next((r for r in self._runs.values() if self._bot_key(r.item) == key), None)

    def _on_net_event(self, network: str, kind: str, data: dict) -> None:
        if kind == "disconnected":
            self._log(f"[{network}] disconnesso: {data.get('reason', '')}")
            for run in list(self._runs.values()):
                if run.network == network.lower() and run.item.state in (
                        State.REQUESTED, State.BOT_QUEUE, State.DOWNLOADING):
                    run.fail_reason = ERR_LOST
                    if run.task is not None:
                        run.task.cancel()
            return
        if kind == "server_text":
            self._log(f"[{network}] {data.get('text', '')}")
            return
        bot = data.get("nick") if kind in ("part", "quit") else data.get("bot")
        if not bot:
            return
        run = self._run_for(network, bot)
        if kind == "bot_text":
            self._log(f"[{network}] {bot}: {data.get('text', '')}")
            if run is not None:
                run.inbox.put_nowait(("text", classify_bot_message(data.get("text", ""))))
        elif kind == "dcc_send":
            if run is None:
                self._log(f"[{network}] offerta non richiesta da {bot} ignorata")
            else:
                run.inbox.put_nowait(("offer", data["offer"]))
        elif kind == "dcc_accept":
            if run is not None:
                run.inbox.put_nowait(("accept", data))
        elif kind in ("part", "quit") and run is not None and run.item.state in _ASKED_STATES:
            self._log(f"[{network}] {bot} ha lasciato il canale: attendo che rientri")

    # ------------------------------------------------------------------ one download
    async def _run(self, run: _Run) -> None:
        item = run.item
        acquired = False
        try:
            network = self._network(item.pack.network)
            self._pool.acquire(network.name)
            acquired = True
            await self._process(run, network)
        except asyncio.CancelledError:
            if run.fail_reason and not self._shutting_down:
                self._fail(item, run.fail_reason)
            elif not self._shutting_down:
                raise
        except _Fail as e:
            self._fail(item, e.reason)
        except (IrcError, DccError) as e:
            self._fail(item, e.reason)
        except OSError as e:
            self._fail(item, f"errore di scrittura: {e.strerror or e}")
        except Exception as e:
            log.exception("download %s failed", item.id)
            self._fail(item, f"errore imprevisto: {e}")
        finally:
            if acquired:
                self._pool.release(item.pack.network)
            if self._runs.get(item.id) is run:
                del self._runs[item.id]
            self.schedule()

    def _fail(self, item: DownloadItem, reason: str) -> None:
        if item.part_file:
            item.received = _size(Path(item.part_file))
        self._log(f"errore su {item.pack.filename}: {reason}")
        self._set(item, State.ERROR, error=reason, speed=0, queue_position=None)

    def _network(self, name: str) -> Network:
        try:
            networks = self._archive.load()
        except (OSError, ValueError) as e:
            raise _Fail(f"archivio illeggibile: {e}") from e
        net = next((n for n in networks if n.name.lower() == name.lower()), None)
        if net is None:
            raise _Fail(f"rete sconosciuta: {name}")
        return net

    def _already_done(self, item: DownloadItem, final: Path, size: int) -> bool:
        if size > 0 and final.is_file() and _size(final) == size:
            self._log(f"{final.name} è già presente: niente da scaricare")
            self._set(item, State.DONE, total=size, received=size, final_file=str(final),
                      part_file="", error="", queue_position=None)
            return True
        return False

    async def _process(self, run: _Run, network: Network) -> None:
        item, pack = run.item, run.item.pack
        dest = Path(self._settings.download_dir).expanduser()
        dest.mkdir(parents=True, exist_ok=True)
        if self._already_done(item, dest / safe_filename(pack.filename), pack.size_bytes):
            return

        self._set(item, State.CONNECTING, error="", queue_position=None)
        key = network.name.lower()
        if key in self._join_failed and not any(
                r is not run and r.network == key for r in self._runs.values()):
            await self._pool.drop(network.name)        # we may be in the channel without knowing it
        conn = await self._pool.get(network)
        run.conn = conn
        try:
            nicks = await conn.join(pack.channel, timeout=self._join_timeout)
        except IrcError as e:
            if e.reason.startswith("Timeout"):
                self._join_failed.add(key)
            raise
        self._join_failed.discard(key)
        if pack.bot.lower() not in {n.lower() for n in nicks}:
            raise _Fail(ERR_NO_BOT)

        while not run.inbox.empty():           # replies to an older request are not ours
            run.inbox.get_nowait()
        await conn.privmsg(pack.bot, f"xdcc send #{pack.number}")
        self._set(item, State.REQUESTED)
        offer = await self._wait_offer(run)

        if offer.size > 0:
            item.total = offer.size
        part = part_path(dest, offer.filename)
        item.part_file = str(part)
        if self._already_done(item, dest / safe_filename(offer.filename), offer.size):
            return
        offset = await self._resume_offset(run, conn, offer, part)

        self._set(item, State.DOWNLOADING, received=offset, speed=0, queue_position=None)

        def on_progress(p: Progress) -> None:
            item.received, item.speed = p.received, p.speed
            if p.total > 0:
                item.total = p.total
            self._changed(item)

        if offer.passive:
            async def announce(port: int) -> None:
                await conn.ctcp(pack.bot, format_dcc_send_reply(
                    offer.filename, _ip_int(conn.local_ip), port, offer.size, offer.token))
            await receive_passive(offer, part, offset, on_progress, announce)
        else:
            await receive_active(offer, part, offset, on_progress)

        final = finalize(part)
        self._log(f"completato: {final.name}")
        self._set(item, State.DONE, received=item.total, speed=0, part_file="",
                  final_file=str(final))

    async def _wait_offer(self, run: _Run) -> DccOffer:
        item = run.item
        loop = asyncio.get_running_loop()
        deadline: float | None = loop.time() + self._offer_timeout
        while True:
            try:
                if deadline is None:
                    kind, data = await run.inbox.get()
                else:
                    kind, data = await asyncio.wait_for(run.inbox.get(), max(0.0, deadline - loop.time()))
            except TimeoutError:
                if run.conn is not None:          # a late answer would hit the next request
                    await self._send_remove(run.conn, item.pack)
                raise _Fail(ERR_NO_ANSWER) from None
            if kind == "offer":
                if self._offer_is_ours(item, data):
                    return data
                continue
            if kind != "text":
                continue
            ev: BotEvent = data
            if ev.kind in ("queued", "already_queued") and self._names_other_item(item, ev.text):
                self._log(f"messaggio ignorato: riguarda un altro pacchetto ({ev.text})")
                continue
            if ev.kind in ("invalid_pack", "denied"):
                raise _Fail(ev.text)
            if ev.kind in ("queued", "already_queued"):
                deadline = None                       # the bot will send it when our turn comes
                position = ev.position if ev.position is not None else item.queue_position
                self._set(item, State.BOT_QUEUE, queue_position=position)

    def _siblings(self, item: DownloadItem) -> list[DownloadItem]:
        key = self._bot_key(item)
        return [i for i in self._items if i is not item and self._bot_key(i) == key]

    def _offer_is_ours(self, item: DownloadItem, offer: DccOffer) -> bool:
        offered, expected = norm_name(offer.filename), norm_name(item.pack.filename)
        if offered == expected:
            return True
        if any(norm_name(o.pack.filename) == offered for o in self._siblings(item)):
            self._log(f"offerta ignorata: riguarda un altro pacchetto ({offer.filename})")
            return False
        self._log(f"il bot offre {offer.filename} invece di {item.pack.filename}")
        return True

    def _names_other_item(self, item: DownloadItem, text: str) -> bool:
        """True when a bot text names another pack of ours from this bot and not this one."""
        clean = _SEPARATORS.sub(" ", text.casefold())
        if norm_name(item.pack.filename) in clean:
            return False
        return any(norm_name(o.pack.filename) in clean for o in self._siblings(item))

    async def _resume_offset(self, run: _Run, conn: IrcConnection, offer: DccOffer, part: Path) -> int:
        size = _size(part)
        if size <= 0:
            return 0
        if offer.size <= 0 or size >= offer.size:
            self._unlink(part)          # unknown size, or bigger than the file: start over
            return 0
        # drop stale events, then ask the bot to continue from what is really on disk
        while not run.inbox.empty():
            run.inbox.get_nowait()
        offset = _size(part)
        await conn.ctcp(run.item.pack.bot, format_dcc_resume(offer.filename, offer.port, offset, offer.token))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._accept_timeout
        while True:
            try:
                kind, data = await asyncio.wait_for(run.inbox.get(), max(0.0, deadline - loop.time()))
            except TimeoutError:
                self._log(f"{run.item.pack.bot} non accetta la ripresa: riparto da zero")
                self._unlink(part)
                return 0
            if kind == "accept":
                accepted = int(data.get("offset", 0))
                if 0 < accepted <= _size(part):
                    self._log(f"ripresa di {part.name} da {accepted} byte")
                    return accepted
                self._unlink(part)
                return 0
