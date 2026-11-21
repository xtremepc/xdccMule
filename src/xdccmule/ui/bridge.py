"""Bridge from the asyncio engine to Qt signals. Sole owner of the engine objects."""
from __future__ import annotations

import asyncio
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from xdccmule.core.archive import ArchiveStore
from xdccmule.core.downloads import DownloadManager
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
    packs_found = Signal(list)
    list_outcome = Signal(object)
    search_finished = Signal()
    item_changed = Signal(object)
    item_done = Signal(object)
    log = Signal(str)

    def __init__(self, data_dir: Path, default_download_dir: Path, parent=None, *,
                 search_fn=search_all) -> None:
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
        self._search_fn = search_fn

    def _on_net_event(self, network: str, kind: str, data: dict) -> None:
        line = describe_event(network, kind, data)
        if line:
            self.emit_log(line)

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
        await self.manager.shutdown()
        await self.pool.close_all()

    def save_settings(self) -> None:
        save_settings(self.settings_path, self.settings)

    def start_search(self, query: str) -> None:
        self.cancel_search()
        self._search_task = asyncio.ensure_future(self._search(query))

    def cancel_search(self) -> None:
        task, self._search_task = self._search_task, None
        if task is not None and not task.done():
            task.cancel()

    async def _search(self, query: str) -> None:
        task = asyncio.current_task()
        try:
            targets = self.archive.enabled_channels()
            def current() -> bool:
                return self._search_task is task      # drop anything from a superseded search

            await self._search_fn(
                targets, query, self.settings.search_timeout,
                lambda packs: current() and self.packs_found.emit(packs),
                lambda o: current() and self.list_outcome.emit(o))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.emit_log(f"[Ricerca] errore: {exc}")
        finally:
            # a cancelled/superseded search has already been detached: no signal
            if self._search_task is task:
                self._search_task = None
                self.search_finished.emit()
