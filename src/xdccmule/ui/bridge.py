"""Bridge from the asyncio engine to Qt signals. Sole owner of the engine objects."""
from __future__ import annotations

import asyncio
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from xdccmule.core.archive import ArchiveStore
from xdccmule.core.downloads import DownloadManager
from xdccmule.core import news as _news
from xdccmule.core.news import NewsError
from xdccmule.core.netpool import NetworkPool
from xdccmule.core.search import search_all
from xdccmule.core.settings import Settings, load_settings, save_settings

LOG_BACKLOG = 500          # lines kept until the log window takes them


def describe_event(network: str, kind: str, data: dict) -> str | None:
    """Readable Italian log line for server/bot texts; None for other events."""
    text = data.get("text") if isinstance(data, dict) else None
    if not text:
        return None
    who = data.get("bot") or ""
    prefix = f"{network}" + (f"/{who}" if who else "")
    return f"[Rete] {prefix}: {text}"


class EngineBridge(QObject):
    # every search signal carries the id returned by start_search()
    packs_found = Signal(int, list)
    list_outcome = Signal(int, object)
    search_finished = Signal(int)
    networks_changed = Signal()        # the number of connected networks changed
    item_changed = Signal(object)
    item_done = Signal(object)
    log = Signal(str)
    news_ready = Signal(object)        # a core.news.News
    news_failed = Signal(str)          # Italian-ready reason
    lists_verified = Signal(int, int)  # (answering, checked) after the archive check

    def __init__(self, data_dir: Path, default_download_dir: Path, parent=None, *,
                 search_fn=search_all, news_fn=None) -> None:
        super().__init__(parent)
        # Lines logged before anyone listens (e.g. during start()) are kept here
        # until drain_log_backlog(); every line is also emitted as usual.
        self._log_backlog: deque[str] | None = deque(maxlen=LOG_BACKLOG)
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = data_dir / "settings.json"
        self.archive = ArchiveStore(data_dir / "archive.json")
        self.settings: Settings = load_settings(self.settings_path, default_download_dir)
        self.pool = NetworkPool(lambda: self.settings.nick, self._on_net_event)
        self.manager = DownloadManager(
            self.archive, self.settings, data_dir / "queue.json", self.pool,
            self.item_changed.emit, self.emit_log, on_done=self.item_done.emit)
        self._search_task: asyncio.Future | None = None
        self._search_tasks: set[asyncio.Future] = set()     # running or still unwinding
        self._search_seq = 0
        self._search_fn = search_fn
        self._news_fn = news_fn
        self._news_task: asyncio.Future | None = None
        self._connected = 0

    def _on_net_event(self, network: str, kind: str, data: dict) -> None:
        line = describe_event(network, kind, data)
        if line:
            self.emit_log(line)
        count = self.pool.connected_count()
        if count != self._connected:
            self._connected = count
            self.networks_changed.emit()

    def connected_networks(self) -> int:
        return self.pool.connected_count()

    def list_count(self) -> int:
        """Number of lists a search queries now."""
        return len(self.archive.enabled_channels())

    def emit_log(self, line: str) -> None:
        if self._log_backlog is not None:
            self._log_backlog.append(line)
        self.log.emit(line)

    def drain_log_backlog(self) -> list[str]:
        """Lines logged so far, once: call it right after connecting to ``log``."""
        lines = list(self._log_backlog or ())
        self._log_backlog = None
        return lines

    async def start(self) -> None:
        await self.manager.start()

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
        await self.manager.shutdown()
        await self.pool.close_all()

    def save_settings(self) -> None:
        save_settings(self.settings_path, self.settings)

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
        try:
            targets = self.archive.enabled_channels()
            def current() -> bool:
                return self._search_task is task      # drop anything from a superseded search

            await self._search_fn(
                targets, query, self.settings.search_timeout,
                lambda packs: current() and self.packs_found.emit(sid, packs),
                lambda o: current() and self.list_outcome.emit(sid, o))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.emit_log(f"[Ricerca] errore: {exc}")
        finally:
            # a cancelled/superseded search has already been detached: no signal
            if self._search_task is task:
                self._search_task = None
                self.search_finished.emit(sid)

    def refresh_news(self) -> None:
        """Fetch the Novità list; ignored while a fetch is already running."""
        if self._news_task is not None and not self._news_task.done():
            return
        self._news_task = asyncio.ensure_future(self._news())

    async def _news(self) -> None:
        task = asyncio.current_task()
        try:
            news = await (self._news_fn or _news.fetch_news)(self.settings.news_url)
        except asyncio.CancelledError:
            raise
        except NewsError as exc:
            self.news_failed.emit(exc.reason)
        except Exception as exc:
            self.news_failed.emit("errore di rete")
        else:
            self.news_ready.emit(news)
        finally:
            if self._news_task is task:
                self._news_task = None
