"""Download queue: IRC request → DCC transfer → done, with resume and persistence."""
from __future__ import annotations

import asyncio
import contextlib
import glob
import ipaddress
import json
import logging
import math
import os
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from pathlib import Path
from typing import Callable

from xdccmule.core.archive import ArchiveStore
from xdccmule.core.dcc import (
    ERR_ZERO_SIZE, DccError, Progress, finalize, part_path, receive_active, receive_passive,
)
from xdccmule.core.irc.botmsg import BotEvent, classify_bot_message
from xdccmule.core.irc.connection import IrcConnection, IrcError, IrcJoinTimeout
from xdccmule.core.irc.protocol import (
    DccOffer, format_dcc_resume, format_dcc_send_reply, safe_filename,
)
from xdccmule.core.models import Network
from xdccmule.core.multisource import MultiSource, clamp_to_files, useful_bytes
from xdccmule.core.names import SEPARATORS as _SEPARATORS
from xdccmule.core.names import norm_name  # noqa: F401  (re-exported)
from xdccmule.core.netpool import NetworkPool
from xdccmule.core.ratelimit import RateLimiter
from xdccmule.core.search import Pack, search_all
from xdccmule.core.segments import MIN_SPLIT, Segment, segment_path
from xdccmule.core.settings import LOCAL_DESTINATION, Settings, write_json_atomic
from xdccmule.core.uploads import (
    MAX_UPLOADS, RETRY_NOTE, Uploader, category_dir, copy_pending, needs_copy,
)

log = logging.getLogger(__name__)

BOT_QUEUE_TIMEOUT = 3 * 3600.0   # longest wait in a bot queue before giving up
ACCEPT_TIMEOUT = 60.0        # wait for DCC ACCEPT after DCC RESUME
JOIN_TIMEOUT = 20.0
SAVE_INTERVAL = 1.0          # at most one queue save per second during transfers
RETRY_DELAYS = (30.0, 60.0, 120.0)   # automatic retries after a temporary error

ERR_NO_BOT = "bot non presente nel canale"
ERR_NO_ANSWER = "il bot non ha risposto"
ERR_LOST = "connessione al server persa"
ERR_SESSION_LIMIT = ("il server accetta poche connessioni dal tuo indirizzo: "
                     "forse xdccMule è aperto anche su un altro dispositivo")
SESSION_LIMIT_WAIT = 300.0   # seconds between retries when the server limits our sessions
_SESSION_LIMIT_MARKS = ("session limit", "too many connections", "too many sessions",
                        "too many clones", "clone limit",
                        # Hybrid/Solanum/Rizon, InspIRCd
                        "too many host connections", "too many user connections",
                        "no more connections allowed")
_SESSION_LIMIT_WINDOW = 10.0   # a server text counts for the disconnect that follows it
ERR_QUEUE_TOO_LONG = "in coda dal bot da troppo tempo"
ERR_NO_RESUME = "il bot non accetta la ripresa"
ERR_BAD_RESUME = "ripresa non valida dal bot"


def is_session_limit(text: str) -> bool:
    low = text.lower()
    return any(mark in low for mark in _SESSION_LIMIT_MARKS)


class State(StrEnum):
    WAITING = "in attesa"
    CONNECTING = "connessione"
    REQUESTED = "richiesto"
    BOT_QUEUE = "in coda dal bot"
    DOWNLOADING = "in download"
    UPLOADING = "copia"            # downloaded, being copied to its network destination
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
    dest_dir: str = ""             # chosen folder ("" = the download folder in the settings)
    segments: list[Segment] = field(default_factory=list)   # multi-source pieces ([] = one source)
    sources: list[Pack] = field(default_factory=list)       # known sources, the chosen one first
    failed_sources: list[str] = field(default_factory=list)  # "network/bot/#n: reason"
    destination: str = ""          # destination id ("" = local: queued before destinations)
    destination_name: str = ""     # its name when last seen (it may be deleted meanwhile)
    upload_sent: int = 0
    upload_total: int = 0
    upload_speed: float = 0
    remote_path: str = ""          # where the copy landed (shown, never opened)
    upload_failed: bool = False    # ERROR of the copy: Riprova copies again, no download
    upload_temporary: bool = False  # that error was temporary (retried, also after a restart)
    found_local: bool = False      # the local file was already there: kept after the copy
    upload_waiting: bool = False   # UPLOADING, waiting for a free copy slot (not saved)


class _Fail(Exception):
    def __init__(self, reason: str, *, temporary: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.temporary = temporary          # worth an automatic retry


class _PartInUse(Exception):
    """The offered file would land on a .part another run is writing: wait for it."""

    def __init__(self, part: Path) -> None:
        super().__init__(str(part))
        self.part = part


@dataclass
class _Run:
    item: DownloadItem
    network: str
    inbox: asyncio.Queue = field(default_factory=asyncio.Queue)
    task: asyncio.Task | None = None
    conn: IrcConnection | None = None
    part: Path | None = None       # the .part this run writes (once the offer arrived)
    fail_reason: str = ""          # set before cancelling: the item goes to ERROR
    fail_temporary: bool = False
    fail_wait: float | None = None   # fixed delay before the retry (session limit)
    pack: Pack | None = None       # the bot asked (another source of the item, or the item's)
    report: bool = True            # this run's request phases are the item's state
    asking: bool = False           # between connecting and the offer
    receiving: bool = False
    req: asyncio.Task | None = None          # a request to cancel instead of the whole task
    multi: MultiSource | None = None

    def __post_init__(self) -> None:
        if self.pack is None:
            self.pack = self.item.pack


def _ip_int(ip: str) -> int:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if not isinstance(addr, ipaddress.IPv4Address):
        raise _Fail("indirizzo locale non IPv4: trasferimento passivo impossibile")
    return int(addr)


def _tolerate_upload_fields(item: DownloadItem) -> None:
    """Copy fields of a saved item with a wrong type (or an older queue) get defaults."""
    for name in ("destination", "destination_name", "remote_path"):
        if not isinstance(getattr(item, name), str):
            setattr(item, name, "")
    for name in ("upload_sent", "upload_total"):
        value = getattr(item, name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            setattr(item, name, 0)
    for name in ("upload_failed", "upload_temporary", "found_local"):
        if not isinstance(getattr(item, name), bool):
            setattr(item, name, False)
    item.upload_speed = 0
    item.upload_waiting = False


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class DownloadManager:
    def __init__(self, archive: ArchiveStore, settings: Settings, queue_path: Path,
                 pool: NetworkPool, on_change: Callable[[DownloadItem], None],
                 on_log: Callable[[str], None], *,
                 offer_timeout: float | None = None, accept_timeout: float = ACCEPT_TIMEOUT,
                 join_timeout: float = JOIN_TIMEOUT, save_interval: float = SAVE_INTERVAL,
                 bot_queue_timeout: float = BOT_QUEUE_TIMEOUT,
                 retry_delays: tuple[float, ...] = RETRY_DELAYS,
                 on_done: Callable[[DownloadItem], None] | None = None,
                 search_fn: Callable | None = None, min_split: int = MIN_SPLIT,
                 max_uploads: int = MAX_UPLOADS) -> None:
        self._archive = archive
        self._settings = settings
        self._queue_path = Path(queue_path)
        self._pool = pool
        self._on_change = on_change
        self._on_log = on_log
        self._offer_timeout = offer_timeout   # None: settings.offer_timeout, read per request
        self._on_done = on_done
        self._limiter = RateLimiter(lambda: self._settings.speed_limit_kbps * 1024)
        self._accept_timeout = accept_timeout
        self._join_timeout = join_timeout
        self._save_interval = save_interval
        self._bot_queue_timeout = bot_queue_timeout
        self._retry_delays = tuple(retry_delays)
        self._attempts: dict[str, int] = {}                   # automatic retries used
        self._retry_timers: dict[str, asyncio.TimerHandle] = {}
        self._part_wait: dict[str, str] = {}                  # item id → .part it waits for
        self._items: list[DownloadItem] = []
        self._runs: dict[str, _Run] = {}
        self._extra: dict[tuple[str, str], _Run] = {}   # bot → run of another item's extra source
        self._search_fn = search_fn or search_all
        self._min_split = min_split
        self._session_limit_seen: dict[str, float] = {}   # network -> when the server said so
        self._cooldown: dict[str, float] = {}             # network -> monotonic deadline
        self._cooldown_timers: dict[str, asyncio.TimerHandle] = {}
        self._join_failed: set[str] = set()       # networks whose last join timed out
        self._background: set[asyncio.Task] = set()
        self._started = False
        self._shutting_down = False
        self._last_save = 0.0
        self._save_handle: asyncio.TimerHandle | None = None
        self._uploads = Uploader(self, max_uploads)
        pool.add_listener(self._on_net_event)

    # ------------------------------------------------------------------ public API
    def items(self) -> list[DownloadItem]:
        return list(self._items)

    def add(self, pack: Pack, dest_dir: str | None = None,
            destination: str | None = None) -> DownloadItem:
        """Queue a pack; ``destination`` is a destination id (None/"" = the default one,
        or the local folder when the default is gone). Raises ValueError for an unknown
        explicit destination."""
        from xdccmule.core.destinations import get_destination
        dest = get_destination(self._settings, destination or self._settings.default_destination)
        if dest is None:
            if destination:
                raise ValueError("Destinazione sconosciuta.")
            dest = get_destination(self._settings, LOCAL_DESTINATION)
        for it in self._items:
            p = it.pack
            if (p.network.lower(), p.bot.lower(), p.number) == \
                    (pack.network.lower(), pack.bot.lower(), pack.number) and it.state != State.DONE:
                if it.state in (State.STOPPED, State.ERROR):
                    self.resume(it.id)
                return it
        item = DownloadItem(id=uuid.uuid4().hex[:12], pack=pack, state=State.WAITING,
                            total=pack.size_bytes, dest_dir=dest_dir or "",
                            destination=dest.id, destination_name=dest.name)
        self._items.append(item)
        self._log(f"in coda: {pack.filename} (#{pack.number} da {pack.bot} su {pack.network})")
        self._changed(item, save=True)
        self.schedule()
        return item

    def stop(self, id: str) -> None:
        item = self._find(id)
        if item is None or item.state in (State.DONE, State.STOPPED):
            return
        self._forget_retry(item.id)
        self._uploads.cancel(item)
        self._cancel_run(item)
        self._set(item, State.STOPPED, speed=0, upload_speed=0, upload_failed=False,
                  queue_position=None, error="")
        self.schedule()

    def resume(self, id: str) -> None:
        """Manual Riprendi/Riprova (also starts a pending automatic retry right away)."""
        item = self._find(id)
        if item is None:
            return
        retry_pending = item.state == State.WAITING and item.id in self._retry_timers
        if item.state not in (State.STOPPED, State.ERROR) and not retry_pending:
            return
        self._forget_retry(item.id)
        if copy_pending(item):                 # downloaded already: only the copy again
            if Path(item.final_file).is_file():
                self._uploads.restart(item)
                return
            self._log(f"{Path(item.final_file).name} non è più sul disco: lo riscarico")
            self._uploads.forget_retry(item.id)
            item.final_file, item.found_local, item.received = "", False, 0
            item.segments = []
            item.upload_sent = item.upload_total = 0
            item.remote_path = ""
            item.upload_failed = item.upload_temporary = False
        self._set(item, State.WAITING, error="")
        self.schedule()

    def set_destination(self, id: str, destination: str) -> DownloadItem:
        """«Copia su…»: a downloaded file whose copy failed or was stopped (e.g. its
        destination was deleted) goes to ``destination`` instead, right away. The local
        folder ends the item there. Raises LookupError (no such item) or ValueError."""
        from xdccmule.core.destinations import get_destination
        item = self._find(id)
        if item is None:
            raise LookupError(id)
        if not copy_pending(item) or item.state not in (State.ERROR, State.STOPPED):
            raise ValueError("Si può cambiare destinazione solo a un file già scaricato "
                             "la cui copia non è riuscita o è ferma.")
        dest = get_destination(self._settings, destination)
        if dest is None:
            raise ValueError("Destinazione sconosciuta.")
        local = Path(item.final_file)
        to_local = dest.id == LOCAL_DESTINATION
        if to_local and not local.is_file():         # nothing would be there: say so
            raise ValueError("il file scaricato non c'è più sul disco: riscaricalo")
        self._forget_retry(item.id)
        self._uploads.forget_retry(item.id)
        item.destination, item.destination_name = dest.id, dest.name
        self._log(f"{item.pack.filename}: ora la copia va su {dest.name}")
        if to_local:
            # no copy any more: nothing of the failed one stays (found_local still says
            # whether the file was there before; the local folder keeps it either way)
            self._set(item, State.DONE, error="", upload_failed=False, upload_temporary=False,
                      upload_sent=0, upload_total=0, upload_speed=0, remote_path="",
                      upload_waiting=False)
            self._done(item)
            return item
        self._changed(item, save=True)
        self.resume(item.id)
        return item

    def remove(self, id: str, delete_partial: bool = False, delete_local: bool = False) -> None:
        """Drop an item. ``delete_partial`` deletes only its ``.part`` pieces, never a
        complete file; ``delete_local`` (its own, clearly labelled action) deletes the
        downloaded file of a copy still pending, unless that file was there before."""
        item = self._find(id)
        if item is None:
            return
        self._forget_retry(item.id)
        self._part_wait.pop(item.id, None)
        pending = copy_pending(item)
        copy = self._uploads.cancel(item)
        run = self._cancel_run(item)
        self._items.remove(item)
        if delete_local and pending and not item.found_local:     # "elimina file locale"
            final = Path(item.final_file)
            if copy is not None and not copy.done():
                copy.add_done_callback(lambda _t: self._unlink(final))
            else:
                self._unlink(final)
        if delete_partial and item.part_file:
            part = Path(item.part_file)

            def unlink(_t=None) -> None:
                self._unlink_part(part, item)
                for seg in item.segments:
                    if seg.index >= 1:
                        self._unlink(segment_path(part, seg.index))
                for stray in self._stray_pieces(part):
                    self._unlink(stray)
            if run is not None and run.task is not None and not run.task.done():
                run.task.add_done_callback(unlink)
            else:
                unlink()
        self._save()
        self.schedule()

    def schedule(self) -> None:
        """Start WAITING items while slots are free: one at a time per bot, and never
        two runs on the same file name (they would write the same .part)."""
        if not self._started or self._shutting_down:
            return
        self._release_extra_bots()
        runs = list(self._runs.values())
        busy = {self._bot_key(r.item) for r in runs} | set(self._extra)
        names = {norm_name(r.item.pack.filename) for r in runs}
        parts = {str(r.part) for r in runs if r.part is not None}
        for item in self._items:
            if len(self._runs) >= max(1, self._settings.max_parallel):
                break
            if item.state != State.WAITING or item.id in self._retry_timers:
                continue
            if self._cooling(item):
                continue
            name = norm_name(item.pack.filename)
            if self._bot_key(item) in busy or name in names or self._part_wait.get(item.id) in parts:
                continue
            self._part_wait.pop(item.id, None)
            busy.add(self._bot_key(item))
            names.add(name)
            run = _Run(item=item, network=item.pack.network.lower())
            run.multi = self._multi_for(run)
            self._runs[item.id] = run
            run.task = asyncio.create_task(self._run(run))
        for run in list(self._runs.values()):
            if run.multi is not None:
                run.multi.try_add()
        self._uploads.pump()

    def _multi_for(self, run: _Run) -> MultiSource | None:
        """Multi-source helper of a run: when other sources can be searched (lists with
        an address) or the item already has pieces to finish."""
        targets = []
        item = run.item
        sizes = [n for n in (item.total, item.pack.size_bytes) if n > 0]
        splittable = not any(n < 2 * self._min_split for n in sizes)
        if self._settings.multi_source and self._settings.max_sources >= 2 and splittable:
            try:
                targets = [(n, c) for n, c in self._archive.enabled_channels() if c.list_url]
            except (OSError, ValueError):
                targets = []
        if not targets and not run.item.segments:
            return None
        return MultiSource(self, run, targets)

    def _bot_busy(self, pack: Pack) -> bool:
        """True when an extra source must not use this bot: another of our downloads uses
        it, or one of the user's items waits for it (the user's queue comes first)."""
        key = (pack.network.lower(), pack.bot.lower())
        return key in self._extra or key in self._waiting_bots() \
            or any(self._bot_key(r.item) == key for r in self._runs.values())

    def _waiting_bots(self) -> set[tuple[str, str]]:
        return {self._bot_key(i) for i in self._items if i.state == State.WAITING}

    def _release_extra_bots(self) -> None:
        """An extra source holding a bot one of the user's items waits for lets it go now:
        its piece goes back to the other sources (the bot is not marked as failed)."""
        for key in self._waiting_bots() & set(self._extra):
            srun = self._extra[key]
            task = srun.task
            if task is None or task.done() or task.cancelling():
                continue
            self._log(f"{srun.pack.bot} serve a un altro download in coda: lascia "
                      f"{srun.item.pack.filename}")
            if srun.asking and srun.conn is not None:
                self._spawn(self._send_remove(srun.conn, srun.pack))
            task.cancel()

    async def start(self) -> None:
        self._load()
        self._started = True
        self.schedule()

    async def shutdown(self) -> None:
        self._shutting_down = True
        for handle in self._retry_timers.values():
            handle.cancel()
        self._retry_timers.clear()
        for handle in self._cooldown_timers.values():
            handle.cancel()
        self._cooldown_timers.clear()
        runs = list(self._runs.values())
        for run in runs:
            if run.task is not None:
                run.task.cancel()
        tasks = [r.task for r in runs if r.task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._uploads.shutdown()          # UPLOADING stays saved: the copy restarts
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

    @staticmethod
    def _stray_pieces(part: Path) -> list[Path]:
        """``<name>.part.<n>`` and ``<name>.part.unione`` left by older runs."""
        try:
            found = list(part.parent.glob(glob.escape(part.name) + ".*"))
        except OSError:
            return []
        return [p for p in found
                if (tail := p.name[len(part.name) + 1:]).isdigit() or tail == "unione"]

    def _unlink_part(self, part: Path, owner: DownloadItem) -> None:
        """Delete a removed item's .part unless another active run is writing it."""
        if any(r.item is not owner and r.part == part for r in self._runs.values()):
            self._log(f"{part.name} è in uso da un altro download: non cancellato")
            return
        self._unlink(part)

    # ------------------------------------------------------------------ automatic retries
    def _forget_retry(self, id: str) -> None:
        """Cancel a pending automatic retry and reset the attempt counter."""
        handle = self._retry_timers.pop(id, None)
        if handle is not None:
            handle.cancel()
        self._attempts.pop(id, None)

    def _retry_due(self, id: str) -> None:
        self._retry_timers.pop(id, None)
        self.schedule()

    def _cancel_run(self, item: DownloadItem) -> _Run | None:
        run = self._runs.get(item.id)
        if run is None or run.task is None or run.task.done():
            return run
        if (item.state in _ASKED_STATES or (not run.report and run.asking)) and run.conn is not None:
            self._spawn(self._send_remove(run.conn, run.pack))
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
            {**asdict(i), "state": i.state.value, "speed": 0, "upload_speed": 0,
             "upload_waiting": False}
            for i in self._items]}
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
        seg_fields = {f.name for f in fields(Segment)}
        item_fields = {f.name for f in fields(DownloadItem)} - {"pack", "segments", "sources"}

        def pack_of(d: dict) -> Pack:
            return Pack(**{k: v for k, v in d.items() if k in pack_fields})
        for entry in entries:
            try:
                values = {k: v for k, v in entry.items() if k in item_fields}
                item = DownloadItem(**{**values, "pack": pack_of(entry["pack"]),
                                       "state": State(entry["state"])})
                item.segments = [Segment(**{k: v for k, v in d.items() if k in seg_fields})
                                 for d in entry.get("segments") or []]
                for seg in item.segments:          # [[key, position], ...] from the JSON
                    seg.speed = 0
                    raw_w = seg.writers if isinstance(seg.writers, list) else []
                    seg.writers = [(w[0], w[1]) for w in raw_w if isinstance(w, list) and len(w) == 2
                                   and isinstance(w[0], str) and isinstance(w[1], int)]
                item.sources = [pack_of(d) for d in entry.get("sources") or []]
                item.failed_sources = [f for f in item.failed_sources or [] if isinstance(f, str)]
                if not isinstance(item.dest_dir, str):
                    item.dest_dir = ""
                _tolerate_upload_fields(item)
                if self._copy_on_load(item):
                    pass
                elif item.state not in (State.DONE, State.STOPPED):
                    item.state = State.WAITING if self._settings.autostart_queue else State.STOPPED
                    item.speed, item.queue_position, item.error = 0, None, ""
                    self._received_from_disk(item)    # a corrupt piece fails here
            except (KeyError, TypeError, ValueError, AttributeError, OSError) as e:
                self._log(f"elemento della coda ignorato ({e})")
                continue
            self._items.append(item)
        for item in self._items:
            self._changed(item)

    def _copy_on_load(self, item: DownloadItem) -> bool:
        """An item saved during its copy (or after a temporary copy error) copies again
        from scratch, without downloading again. False for every other item."""
        copying = item.state == State.UPLOADING
        if not (copying or (item.state == State.ERROR and item.upload_failed)) \
                or not copy_pending(item):
            if copying:               # unusable (no file or no destination): download again
                item.final_file = ""
            return False
        item.upload_sent, item.upload_speed, item.queue_position = 0, 0, None
        item.error = item.error.split(RETRY_NOTE)[0]      # no timer survives a restart
        if copying or item.upload_temporary:
            if self._settings.autostart_queue:
                item.state, item.error, item.upload_failed = State.UPLOADING, "", False
                item.upload_waiting = True
            elif copying:
                item.state, item.error = State.STOPPED, ""
        return True

    def _received_from_disk(self, item: DownloadItem) -> None:
        """The files on disk are the truth: each piece resumes from its own file size."""
        if item.segments and item.part_file:
            clamp_to_files(item.segments, Path(item.part_file), item.total)
            item.received = useful_bytes(item.segments)
        elif item.part_file:
            item.received = _size(Path(item.part_file))

    # ------------------------------------------------------------------ IRC events
    def _run_for(self, network: str, bot: str) -> _Run | None:
        key = (network.lower(), bot.lower())
        run = next((r for r in self._runs.values() if self._bot_key(r.item) == key), None)
        return run if run is not None else self._extra.get(key)

    @staticmethod
    def _talking(run: _Run) -> bool:
        """True while the run depends on the IRC server (not yet in a DCC transfer)."""
        if not run.report:
            return run.asking
        state = run.item.state
        return state in _ASKED_STATES or (state == State.CONNECTING and run.conn is not None)

    def _on_net_event(self, network: str, kind: str, data: dict) -> None:
        if kind == "disconnected":
            self._log(f"[{network}] disconnesso: {data.get('reason', '')}")
            seen = self._session_limit_seen.pop(network.lower(), None)
            limited = is_session_limit(data.get("reason", "") or "") or (
                seen is not None and time.monotonic() - seen <= _SESSION_LIMIT_WINDOW)
            if limited:
                self._start_cooldown(network)
            # A DCC transfer has its own socket: only runs still talking to the
            # server (joining, requesting, in the bot queue) are lost.
            for run in list(self._runs.values()) + list(self._extra.values()):
                if run.network == network.lower() and self._talking(run):
                    run.fail_reason, run.fail_temporary = ERR_LOST, True
                    if limited:
                        run.fail_reason, run.fail_wait = ERR_SESSION_LIMIT, SESSION_LIMIT_WAIT
                    task = run.req if run.req is not None and not run.req.done() else run.task
                    if task is not None:
                        task.cancel()
            return
        if kind == "server_text":
            self._log(f"[{network}] {data.get('text', '')}")
            if is_session_limit(data.get("text", "") or ""):
                self._session_limit_seen[network.lower()] = time.monotonic()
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
            if item.state in (State.DONE, State.UPLOADING):
                self._attempts.pop(item.id, None)
        except asyncio.CancelledError:
            if self._shutting_down:
                pass
            elif item.state == State.STOPPED or self._find(item.id) is not item:
                raise                     # stopped or removed meanwhile: nothing to report
            elif run.fail_reason:
                self._fail(item, run.fail_reason, temporary=run.fail_temporary, wait=run.fail_wait)
            else:
                raise
        except _PartInUse as e:
            self._log(f"{e.part.name} è già in download da un altro bot: {item.pack.filename} attende")
            self._part_wait[item.id] = str(e.part)
            self._set(item, State.WAITING, speed=0, queue_position=None)
        except (_Fail, IrcError, DccError) as e:
            if isinstance(e, IrcError) and self._refused_by_limit(item.pack.network, e.reason):
                self._start_cooldown(item.pack.network)
                self._fail(item, ERR_SESSION_LIMIT, temporary=True, wait=SESSION_LIMIT_WAIT)
            else:
                self._fail(item, e.reason, temporary=e.temporary)
        except OSError as e:
            self._fail(item, f"errore di scrittura: {e.strerror or e}")
        except Exception as e:
            log.exception("download %s failed", item.id)
            self._fail(item, f"errore imprevisto: {e}")
        finally:
            if run.multi is not None:
                with contextlib.suppress(asyncio.CancelledError):   # cancelled again meanwhile
                    await run.multi.close()
            if acquired:
                self._pool.release(item.pack.network)
            if self._runs.get(item.id) is run:
                del self._runs[item.id]
            self.schedule()

    def _refused_by_limit(self, network: str, reason: str) -> bool:
        """The server refused our connection because of its session limit."""
        seen = self._session_limit_seen.pop(network.lower(), None)
        return is_session_limit(reason) or (
            seen is not None and time.monotonic() - seen <= _SESSION_LIMIT_WINDOW)

    def _start_cooldown(self, network: str) -> None:
        """No new connection to this network for SESSION_LIMIT_WAIT: one shared deadline."""
        key = network.lower()
        now = time.monotonic()
        if self._cooldown.get(key, 0.0) > now:
            return
        self._cooldown[key] = now + SESSION_LIMIT_WAIT
        old = self._cooldown_timers.pop(key, None)
        if old is not None:
            old.cancel()
        self._cooldown_timers[key] = asyncio.get_running_loop().call_later(
            SESSION_LIMIT_WAIT, self._cooldown_over, key)

    def _cooldown_over(self, key: str) -> None:
        self._cooldown.pop(key, None)
        self._cooldown_timers.pop(key, None)
        self.schedule()

    def network_cooling(self, network: str) -> bool:
        """No new connection to this network now (the server limited our sessions)."""
        return self._cooldown.get(network.lower(), 0.0) > time.monotonic()

    def _cooling(self, item: DownloadItem) -> bool:
        key = item.pack.network.lower()
        left = self._cooldown.get(key, 0.0) - time.monotonic()
        if left <= 0:
            return False
        if ERR_SESSION_LIMIT not in item.error:
            self._set(item, State.WAITING, error=f"nuovo tentativo tra {math.ceil(left)} s: "
                      f"{ERR_SESSION_LIMIT}", speed=0, queue_position=None)
        return True

    def _fail(self, item: DownloadItem, reason: str, *, temporary: bool = False,
              wait: float | None = None) -> None:
        self._received_from_disk(item)
        used = self._attempts.get(item.id, 0)
        if temporary and self._settings.auto_retry and not self._shutting_down \
                and used < len(self._retry_delays):
            delay = wait if wait is not None else self._retry_delays[used]
            self._attempts[item.id] = used + 1
            # WAITING with the reason in the error text: the queue shows
            # "in attesa: nuovo tentativo tra 30 s (1/3): trasferimento interrotto"
            text = f"nuovo tentativo tra {max(1, math.ceil(delay))} s ({used + 1}/{len(self._retry_delays)}): {reason}"
            self._log(f"errore su {item.pack.filename}: {reason} ({text.split(':')[0]})")
            self._retry_timers[item.id] = asyncio.get_running_loop().call_later(
                delay, self._retry_due, item.id)
            self._set(item, State.WAITING, error=text, speed=0, queue_position=None)
            return
        self._attempts.pop(item.id, None)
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

    def _copy_source_of_other(self, item: DownloadItem, final: Path) -> bool:
        """``final`` is the downloaded file of another item whose copy is pending: it
        will be deleted after that copy, so it cannot count as this item's file."""
        for other in self._items:
            if other is item or not copy_pending(other):
                continue
            theirs = Path(other.final_file)
            try:
                if theirs == final or os.path.samefile(theirs, final):
                    return True
            except OSError:
                continue
        return False

    def _already_done(self, item: DownloadItem, final: Path, size: int) -> bool:
        if size > 0 and final.is_file() and _size(final) == size:
            if self._copy_source_of_other(item, final):
                self._log(f"{final.name} è già presente ma è in copia per un altro "
                          "download: lo scarico con un altro nome")
                return False
            self._log(f"{final.name} è già presente: niente da scaricare")
            if needs_copy(item):          # copied, but a file we did not write stays here
                item.final_file = str(final)
                self._uploads.begin(item, total=size, received=size, part_file="",
                                    found_local=True)
                return True
            self._set(item, State.DONE, total=size, received=size, final_file=str(final),
                      part_file="", error="", queue_position=None)
            return True
        return False

    async def _process(self, run: _Run, network: Network) -> None:
        item, pack = run.item, run.item.pack
        dest = Path(item.dest_dir or self._settings.download_dir).expanduser()
        if item.part_file and Path(item.part_file).is_file():
            dest = Path(item.part_file).parent      # resume (and finish) where the .part is
        dest.mkdir(parents=True, exist_ok=True)
        if self._already_done(item, dest / safe_filename(pack.filename), pack.size_bytes):
            return
        multi = run.multi
        if multi is not None and item.segments:      # pieces from an earlier run
            part = await multi.resume(run, network)
        else:
            conn, offer = await self._request(run, network)
            if offer.size <= 0:
                raise _Fail(ERR_ZERO_SIZE)          # nothing to resume against: keep the .part
            item.total = offer.size
            part = part_path(dest, offer.filename)
            if any(r is not run and r.part == part for r in self._runs.values()):
                raise _PartInUse(part)
            run.part = part
            item.part_file = str(part)
            if self._already_done(item, dest / safe_filename(offer.filename), offer.size):
                return
            offset = await self._resume_offset(run, conn, offer, part)

            self._set(item, State.DOWNLOADING, received=offset, speed=0, queue_position=None)

            def on_progress(p: Progress) -> None:
                if multi is not None and multi.primary_progress(p):
                    return
                item.received, item.speed = p.received, p.speed
                if p.total > 0:
                    item.total = p.total
                self._changed(item)

            if multi is None:
                await self._receive(run, conn, offer, part, offset, on_progress)
            else:
                multi.primary_receiving(part, offer.size, offset)
                error: Exception | None = None
                try:
                    await self._receive(run, conn, offer, part, offset, on_progress,
                                        stop_at=multi.primary_stop)
                except (_Fail, IrcError, DccError, OSError) as e:
                    if not item.segments:
                        raise
                    error = e                         # other sources may finish the file
                if item.segments:
                    part = await multi.finish(run, network, error)

        final = self._into_category(finalize(part), pack)
        if needs_copy(item):                  # DONE (and on_done) only after the copy
            self._log(f"scaricato: {final.name}, ora la copia su {item.destination_name}")
            item.final_file = str(final)
            self._uploads.begin(item, received=item.total, part_file="", found_local=False)
            return
        self._log(f"completato: {final.name}")
        self._set(item, State.DONE, received=item.total, speed=0, part_file="",
                  final_file=str(final))
        self._done(item)

    async def _request(self, run: _Run, network: Network) -> tuple[IrcConnection, DccOffer]:
        """Connect, join, ask the bot for the pack, wait for its offer (bot queue included)."""
        item, pack = run.item, run.pack
        run.asking = True
        try:
            if run.report:
                self._set(item, State.CONNECTING, error="", queue_position=None)
            key = network.name.lower()
            others = list(self._runs.values()) + list(self._extra.values())
            if key in self._join_failed and not any(r is not run and r.network == key for r in others):
                await self._pool.drop(network.name)    # we may be in the channel without knowing it
            conn = await self._pool.get(network)
            run.conn = conn
            try:
                nicks = await conn.join(pack.channel, timeout=self._join_timeout)
            except IrcJoinTimeout:
                self._join_failed.add(key)
                raise
            self._join_failed.discard(key)
            if pack.bot.lower() not in {n.lower() for n in nicks}:
                raise _Fail(ERR_NO_BOT)

            while not run.inbox.empty():           # replies to an older request are not ours
                run.inbox.get_nowait()
            await conn.privmsg(pack.bot, f"xdcc send #{pack.number}")
            if run.report:
                self._set(item, State.REQUESTED)
            return conn, await self._wait_offer(run)
        finally:
            run.asking = False

    async def _receive(self, run: _Run, conn: IrcConnection, offer: DccOffer, part: Path,
                       offset: int, on_progress: Callable[[Progress], None], *,
                       stop_at=None, base: int = 0) -> None:
        run.receiving = True
        try:
            if offer.passive:
                async def announce(port: int) -> None:
                    await conn.ctcp(run.pack.bot, format_dcc_send_reply(
                        offer.filename, _ip_int(conn.local_ip), port, offer.size, offer.token))
                await receive_passive(offer, part, offset, on_progress, announce,
                                      limiter=self._limiter, stop_at=stop_at, base=base)
            else:
                await receive_active(offer, part, offset, on_progress, limiter=self._limiter,
                                     stop_at=stop_at, base=base)
        finally:
            run.receiving = False

    def _done(self, item: DownloadItem) -> None:
        if self._on_done is None:
            return
        try:
            self._on_done(item)
        except Exception:
            log.exception("on_done failed")

    def _into_category(self, final: Path, pack: Pack) -> Path:
        """With category_subfolders, move the finished file into ``<folder>/<category>/``
        (never overwriting); on any error the file stays where it is."""
        cat = category_dir(self._settings, pack.category)
        if not cat:
            return final
        folder = final.parent / cat
        try:
            folder.mkdir(exist_ok=True)
            target = folder / final.name
            n = 1
            while target.exists():
                target = folder / f"{final.stem} ({n}){final.suffix}"
                n += 1
            final.rename(target)
        except OSError as e:
            self._log(f"impossibile spostare {final.name} nella cartella {cat}: {e.strerror or e}")
            return final
        return target

    async def _wait_offer(self, run: _Run) -> DccOffer:
        item = run.item
        loop = asyncio.get_running_loop()
        timeout = self._offer_timeout if self._offer_timeout is not None else self._settings.offer_timeout
        deadline = loop.time() + float(timeout)
        queued = False
        while True:
            try:
                async with asyncio.timeout_at(deadline):
                    kind, data = await run.inbox.get()
            except TimeoutError:
                if run.conn is not None:          # a late answer would hit the next request
                    await self._send_remove(run.conn, run.pack)
                if queued:
                    raise _Fail(ERR_QUEUE_TOO_LONG) from None
                raise _Fail(ERR_NO_ANSWER, temporary=True) from None
            if kind == "offer":
                if self._offer_is_ours(run, data):
                    return data
                continue
            if kind != "text":
                continue
            ev: BotEvent = data
            if ev.kind != "info" and self._names_other_item(run, ev.text):
                self._log(f"messaggio ignorato: riguarda un altro pacchetto ({ev.text})")
                continue
            if ev.kind in ("invalid_pack", "denied", "removed"):
                raise _Fail(ev.text)
            if ev.kind in ("queued", "already_queued"):
                if not queued:                        # the bot sends it when our turn comes
                    queued = True
                    deadline = loop.time() + self._bot_queue_timeout
                if run.report:
                    position = ev.position if ev.position is not None else item.queue_position
                    self._set(item, State.BOT_QUEUE, queue_position=position)

    def _siblings(self, run: _Run) -> list[DownloadItem]:
        """Our other items asking the bot of this run."""
        key = (run.pack.network.lower(), run.pack.bot.lower())
        return [i for i in self._items if i is not run.item and self._bot_key(i) == key]

    def _offer_is_ours(self, run: _Run, offer: DccOffer) -> bool:
        offered, expected = norm_name(offer.filename), norm_name(run.pack.filename)
        if offered == expected:
            return True
        if any(norm_name(o.pack.filename) == offered for o in self._siblings(run)):
            self._log(f"offerta ignorata: riguarda un altro pacchetto ({offer.filename})")
            return False
        self._log(f"il bot offre {offer.filename} invece di {run.pack.filename}")
        return True

    def _names_other_item(self, run: _Run, text: str) -> bool:
        """True when a bot text names another pack of ours from this bot and not this one."""
        clean = _SEPARATORS.sub(" ", text.casefold())
        if norm_name(run.pack.filename) in clean:
            return False
        return any(norm_name(o.pack.filename) in clean for o in self._siblings(run))

    async def _resume_offset(self, run: _Run, conn: IrcConnection, offer: DccOffer, part: Path) -> int:
        size = _size(part)
        if size <= 0:
            return 0
        if size >= offer.size:
            self._log(f"{part.name} è più grande del file offerto: riparto da zero")
            self._unlink(part)
            return 0
        # drop stale events, then ask the bot to continue from what is really on disk
        while not run.inbox.empty():
            run.inbox.get_nowait()
        return await self._ask_resume(run, conn, offer, _size(part), part.name)

    async def _ask_resume(self, run: _Run, conn: IrcConnection, offer: DccOffer,
                          offset: int, name: str) -> int:
        """DCC RESUME from ``offset`` and wait for the bot's ACCEPT of that offset."""
        while not run.inbox.empty():
            run.inbox.get_nowait()
        await conn.ctcp(run.pack.bot, format_dcc_resume(offer.filename, offer.port, offset, offer.token))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._accept_timeout
        while True:
            try:
                async with asyncio.timeout_at(deadline):
                    kind, data = await run.inbox.get()
            except TimeoutError:
                raise _Fail(ERR_NO_RESUME) from None      # the .part stays for a later try
            if kind == "accept":
                accepted = data.get("offset")
                if accepted == offset:
                    self._log(f"ripresa di {name} da {accepted} byte")
                    return offset
                self._log(f"{run.pack.bot} accetta la ripresa da {accepted} invece che da {offset}")
                raise _Fail(ERR_BAD_RESUME)
