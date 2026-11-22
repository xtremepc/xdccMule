"""Qt adapter over the Qt-free core Engine: turns its events into Qt signals."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from xdccmule.core import news as _news  # noqa: F401  (tests patch _news.fetch_news here)
from xdccmule.core.engine import LOG_BACKLOG, Engine, describe_event  # noqa: F401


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
                 search_fn=None, news_fn=None) -> None:
        super().__init__(parent)
        self._log_drained = False
        # search_fn None: the Engine looks search_all up at call time
        self.engine = Engine(data_dir, default_download_dir,
                             search_fn=search_fn, news_fn=news_fn)
        self._signals = {
            "packs_found": lambda d: self.packs_found.emit(d["sid"], d["packs"]),
            "list_outcome": lambda d: self.list_outcome.emit(d["sid"], d["outcome"]),
            "search_finished": lambda d: self.search_finished.emit(d["sid"]),
            "networks_changed": lambda d: self.networks_changed.emit(),
            "item_changed": lambda d: self.item_changed.emit(d["item"]),
            "item_done": lambda d: self.item_done.emit(d["item"]),
            "log": lambda d: self.log.emit(d["line"]),
            "news_ready": lambda d: self.news_ready.emit(d["news"]),
            "news_failed": lambda d: self.news_failed.emit(d["reason"]),
            "lists_verified": lambda d: self.lists_verified.emit(d["ok"], d["total"]),
        }
        self.engine.add_listener(self._on_engine_event)

    def _on_engine_event(self, name: str, data: dict) -> None:
        emit = self._signals.get(name)
        if emit is not None:
            emit(data)

    # the engine objects the pages and dialogs use directly
    @property
    def settings(self):
        return self.engine.settings

    @property
    def settings_path(self) -> Path:
        return self.engine.settings_path

    @property
    def archive(self):
        return self.engine.archive

    @property
    def pool(self):
        return self.engine.pool

    @property
    def manager(self):
        return self.engine.manager

    @property
    def _search_task(self):
        return self.engine._search_task

    @property
    def _news_task(self):
        return self.engine._news_task

    def _on_net_event(self, network: str, kind: str, data: dict) -> None:
        self.engine._on_net_event(network, kind, data)

    def connected_networks(self) -> int:
        return self.engine.connected_networks()

    def list_count(self) -> int:
        """Number of lists a search queries now."""
        return self.engine.list_count()

    def last_lists(self) -> tuple[int, int] | None:
        return self.engine.last_lists()

    def emit_log(self, line: str) -> None:
        self.engine.emit_log(line)

    def drain_log_backlog(self) -> list[str]:
        """Lines logged so far, once: call it right after connecting to ``log``.

        The Engine keeps the last LOG_BACKLOG lines on purpose (every web client that
        connects gets them); only the desktop window takes them once, hence the flag.
        """
        if self._log_drained:
            return []
        self._log_drained = True
        return self.engine.log_backlog()

    async def start(self) -> None:
        await self.engine.start()

    async def stop(self) -> None:
        await self.engine.stop()

    def save_settings(self) -> None:
        self.engine.save_settings()

    def start_search(self, query: str) -> int:
        """Start a search (cancelling the running one); returns its id."""
        return self.engine.start_search(query)

    def cancel_search(self) -> None:
        self.engine.cancel_search()

    def refresh_news(self) -> None:
        """Fetch the Novità list; ignored while a fetch is already running."""
        self.engine.refresh_news()

    async def verify_lists(self, timeout: float | None = None, **kw) -> tuple[int, int]:
        return await self.engine.verify_lists(timeout, **kw)
