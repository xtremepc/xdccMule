"""The Qt-free engine: owns settings, archive, network pool and download manager.

Both the desktop bridge (Qt signals) and the web server use it; they observe it through
listeners ``cb(event_name, data)``. Events and their data:

    packs_found {sid, packs}       list_outcome {sid, outcome}     search_finished {sid}
    networks_changed {count}       item_changed {item}             item_done {item}
    log {line}                     news_ready {news}               news_failed {reason}
    lists_verified {ok, total}
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

from xdccmule.core import news as _news
from xdccmule.core import search as _search
from xdccmule.core.archive import ArchiveStore
from xdccmule.core.datalock import DataDirLock, DataDirLocked  # noqa: F401
from xdccmule.core.downloads import DownloadManager
from xdccmule.core.models import Channel, Network
from xdccmule.core.netpool import NetworkPool
from xdccmule.core.news import NewsError
from xdccmule.core.settings import Settings, load_settings, save_settings

log = logging.getLogger(__name__)

LOG_BACKLOG = 500           # most recent log lines kept for whoever connects later
VERIFY_CONCURRENCY = 10     # lists checked at the same time by verify_lists()

Listener = Callable[[str, dict], None]


def describe_event(network: str, kind: str, data: dict) -> str | None:
    """Readable Italian log line for server/bot texts; None for other events."""
    text = data.get("text") if isinstance(data, dict) else None
    if not text:
        return None
    who = data.get("bot") or ""
    prefix = f"{network}" + (f"/{who}" if who else "")
    return f"[Rete] {prefix}: {text}"


class Engine:
    def __init__(self, data_dir: Path, default_download_dir: Path, *,
                 search_fn=None, news_fn=None) -> None:
        self._listeners: list[Listener] = []
        self._log_backlog: deque[tuple[str, str]] = deque(maxlen=LOG_BACKLOG)   # (HH:MM:SS, line)
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir = data_dir
        self.settings_path = data_dir / "settings.json"
        self._lock = DataDirLock(data_dir)     # taken by start(), released by stop()
        self._refused = False
        self.archive = ArchiveStore(data_dir / "archive.json")
        self.settings: Settings = load_settings(self.settings_path, default_download_dir)
        self.pool = NetworkPool(lambda: self.settings.nick, self._on_net_event)
        self.manager = DownloadManager(
            self.archive, self.settings, data_dir / "queue.json", self.pool,
            lambda item: self._emit("item_changed", item=item), self.emit_log,
            on_done=lambda item: self._emit("item_done", item=item))
        self._search_task: asyncio.Future | None = None
        self._search_tasks: set[asyncio.Future] = set()     # running or still unwinding
        self._search_seq = 0
        self._search_fn = search_fn
        self._news_fn = news_fn
        self._news_task: asyncio.Future | None = None
        self._connected = 0
        self._last_lists: tuple[int, int] | None = None

    # ------------------------------------------------------------------ listeners
    def add_listener(self, cb: Listener) -> Callable[[], None]:
        """Register ``cb(name, data)``; returns the function that detaches it."""
        self._listeners.append(cb)

        def detach() -> None:
            try:
                self._listeners.remove(cb)
            except ValueError:
                pass
        return detach

    def _emit(self, name: str, **data) -> None:
        for cb in list(self._listeners):
            try:
                cb(name, data)
            except Exception:
                # one broken listener (a closed browser tab…) must not starve the others
                log.exception("ascoltatore dell'evento %s fallito", name)

    # ------------------------------------------------------------------ log
    def emit_log(self, line: str) -> None:
        self._log_backlog.append((datetime.now().strftime("%H:%M:%S"), line))
        self._emit("log", line=line)

    def log_backlog(self) -> list[str]:
        """The most recent log lines (at most LOG_BACKLOG), oldest first."""
        return [line for _, line in self._log_backlog]

    def log_backlog_timed(self) -> list[tuple[str, str]]:
        """The same lines as log_backlog() with the time each was logged (HH:MM:SS)."""
        return list(self._log_backlog)

    # ------------------------------------------------------------------ state
    def _on_net_event(self, network: str, kind: str, data: dict) -> None:
        line = describe_event(network, kind, data)
        if line:
            self.emit_log(line)
        count = self.pool.connected_count()
        if count != self._connected:
            self._connected = count
            self._emit("networks_changed", count=count)

    def connected_networks(self) -> int:
        return self.pool.connected_count()

    def list_count(self) -> int:
        """Number of lists a search queries now."""
        return len(self.archive.enabled_channels())

    def last_lists(self) -> tuple[int, int] | None:
        """(answering, checked) of the last list verification, None before the first one."""
        return self._last_lists

    def save_settings(self) -> None:
        save_settings(self.settings_path, self.settings)

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        """Lock the data folder and resume the queue.

        Raises DataDirLocked (Italian message) when another xdccMule uses the folder:
        nothing is read back or written then, and stop() leaves the folder alone.
        """
        try:
            self._lock.acquire()
        except DataDirLocked:
            self._refused = True
            raise
        self._refused = False
        try:
            await self.manager.start()
        except BaseException:
            self._lock.release()
            raise

    async def stop(self) -> None:
        self.cancel_search()
        news, self._news_task = self._news_task, None
        if news is not None and not news.done():
            news.cancel()
        if news is not None:
            await asyncio.gather(news, return_exceptions=True)
        # every search is cancelled by now, but may still be unwinding (closing its HTTP
        # client): wait for all of them without cancelling them again mid-cleanup
        tasks = list(self._search_tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if not self._refused:            # never save over the other instance's queue
                await self.manager.shutdown()
            await self.pool.close_all()
        finally:
            self._lock.release()

    # ------------------------------------------------------------------ search
    def start_search(self, query: str) -> int:
        """Start a search (cancelling the running one); returns its id."""
        self.cancel_search()
        self._search_seq += 1
        sid = self._search_seq
        task = asyncio.ensure_future(self._search(sid, query))
        self._search_task = task
        self._search_tasks.add(task)
        task.add_done_callback(self._search_tasks.discard)
        return sid

    def cancel_search(self) -> None:
        task, self._search_task = self._search_task, None
        if task is not None and not task.done():
            task.cancel()

    async def _search(self, sid: int, query: str) -> None:
        task = asyncio.current_task()

        def current() -> bool:
            return self._search_task is task      # drop anything from a superseded search

        def on_packs(packs) -> None:
            if current():
                self._emit("packs_found", sid=sid, packs=packs)

        def on_outcome(outcome) -> None:
            if current():
                self._emit("list_outcome", sid=sid, outcome=outcome)
        try:
            targets = self.archive.enabled_channels()
            await (self._search_fn or _search.search_all)(
                targets, query, self.settings.search_timeout, on_packs, on_outcome)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.emit_log(f"[Ricerca] errore: {exc}")
        finally:
            # a cancelled/superseded search has already been detached: no event
            if self._search_task is task:
                self._search_task = None
                self._emit("search_finished", sid=sid)

    # ------------------------------------------------------------------ news
    def refresh_news(self) -> None:
        """Fetch the Novità list; ignored while a fetch is already running."""
        if self._news_task is not None and not self._news_task.done():
            return
        self._news_task = asyncio.ensure_future(self._news())

    async def _news(self) -> None:
        task = asyncio.current_task()
        try:
            # looked up at call time: tests (and the autouse fixture) patch fetch_news
            news = await (self._news_fn or _news.fetch_news)(self.settings.news_url)
        except asyncio.CancelledError:
            raise
        except NewsError as exc:
            self._emit("news_failed", reason=exc.reason)
        except Exception:
            self._emit("news_failed", reason="errore di rete")
        else:
            self._emit("news_ready", news=news)
        finally:
            if self._news_task is task:
                self._news_task = None

    # ------------------------------------------------------------------ lists
    async def verify_lists(self, timeout: float | None = None, *,
                           networks: list[Network] | None = None, check_fn=None,
                           on_progress: Callable[[int, int], None] | None = None,
                           ) -> tuple[int, int]:
        """Check every list (enabled or not) and mark last_ok/last_check; never disables.

        Without ``networks`` the saved archive is checked and saved back; with it (the
        Archive window's working copy) the channels are marked in place and not saved.
        Returns (answering, checked) and emits ``lists_verified``. Cancelling the call
        propagates CancelledError and emits nothing.
        """
        save = networks is None
        if networks is None:
            networks = self.archive.load()
        if timeout is None:
            timeout = self.settings.search_timeout
        check = check_fn or _search.check_list
        channels = [c for n in networks for c in n.channels]
        total = len(channels)
        ok = await self._check_channels(channels, timeout, check, on_progress)
        if save:
            self.archive.save(networks)
        self._last_lists = (ok, total)
        self._emit("lists_verified", ok=ok, total=total)
        return ok, total

    async def _check_channels(self, channels: Iterable[Channel], timeout: float, check,
                              on_progress) -> int:
        channels = list(channels)
        total, done = len(channels), 0
        sem = asyncio.Semaphore(VERIFY_CONCURRENCY)

        def progress() -> None:
            if on_progress is not None:
                on_progress(done, total)
        progress()

        async def one(ch: Channel) -> None:
            nonlocal done
            async with sem:
                try:
                    good = bool(await check(ch, timeout))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("verifica di %s fallita: %s", ch.name, exc, exc_info=True)
                    self.emit_log(f"[Archivio] verifica di {ch.name} fallita: {exc}")
                    good = False
            ch.last_ok = good
            ch.last_check = datetime.now().isoformat(timespec="seconds")
            done += 1
            progress()

        await asyncio.gather(*(one(c) for c in channels))
        return sum(1 for c in channels if c.last_ok)
