"""Copy of finished downloads to their network destination (state UPLOADING).

The file is always downloaded to the local disk first; when it is complete (and moved
into its category folder) the DownloadManager hands it to the Uploader, which copies it
with ``destinations.upload`` (at most MAX_UPLOADS at a time, independent of the download
slots), then deletes the local file unless the destination keeps it, and only then
marks the item DONE. A failed copy leaves the item in ERROR with ``upload_failed``; a
temporary failure is retried with the manager's retry delays (counted apart from the
download retries).
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

from xdccmule.core import destinations as _dest
from xdccmule.core.irc.protocol import safe_filename
from xdccmule.core.settings import LOCAL_DESTINATION

if TYPE_CHECKING:
    from xdccmule.core.downloads import DownloadItem, DownloadManager

log = logging.getLogger(__name__)

MAX_UPLOADS = 2            # copies running at the same time
SPEED_WINDOW = 3.0         # seconds of progress the copy speed is measured on
ERR_COPY = "copia non riuscita su {name}: {reason}"
ERR_GONE = "la destinazione «{name}» non esiste più"
RETRY_NOTE = " · nuovo tentativo tra "     # appended to the error while a retry waits


def needs_copy(item: DownloadItem) -> bool:
    """The item goes to a network destination ("" = queued before destinations existed)."""
    return item.destination not in ("", LOCAL_DESTINATION)


def copy_pending(item: DownloadItem) -> bool:
    """Downloaded but not yet copied (copying, waiting, failed or stopped during the copy)."""
    from xdccmule.core.downloads import State
    return needs_copy(item) and bool(item.final_file) and item.state != State.DONE


def category_dir(settings, category: str) -> str:
    """The category subfolder a finished file goes in ("" = none)."""
    if not settings.category_subfolders:
        return ""
    cat = safe_filename(category or "")
    return "" if cat == "file" else cat       # empty or nothing left after cleaning


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


class Uploader:
    def __init__(self, mgr: DownloadManager, max_uploads: int = MAX_UPLOADS) -> None:
        self._mgr = mgr
        self._max = max(1, max_uploads)
        self._tasks: dict[str, asyncio.Task] = {}
        self._attempts: dict[str, int] = {}                 # automatic copy retries used
        self._timers: dict[str, asyncio.TimerHandle] = {}

    # ------------------------------------------------------------------ manager side
    def running(self) -> int:
        return len(self._tasks)

    def begin(self, item: DownloadItem, **changes) -> None:
        """Put a downloaded item in UPLOADING (from scratch) and start it when a slot is free."""
        from xdccmule.core.downloads import State
        self._mgr._set(item, State.UPLOADING, speed=0, queue_position=None, error="",
                       upload_sent=0, upload_total=_size(Path(item.final_file)),
                       upload_speed=0, upload_failed=False, upload_temporary=False,
                       remote_path="", upload_waiting=True, **changes)
        self.pump()

    def restart(self, item: DownloadItem) -> None:
        """Manual Riprova/Riprendi of a copy: the attempts count starts again."""
        self.forget_retry(item.id)
        self.begin(item)

    def pump(self) -> None:
        """Start the copies of UPLOADING items, in queue order, while slots are free."""
        from xdccmule.core.downloads import State
        mgr = self._mgr
        if not mgr._started or mgr._shutting_down:
            return
        for item in mgr._items:
            if len(self._tasks) >= self._max:
                break
            if item.state == State.UPLOADING and item.id not in self._tasks:
                self._tasks[item.id] = asyncio.create_task(self._copy(item))
                if item.upload_waiting:
                    item.upload_waiting = False
                    mgr._changed(item)

    def cancel(self, item: DownloadItem) -> asyncio.Task | None:
        """Drop a pending retry and cancel a running copy (the backend removes its temp file)."""
        self.forget_retry(item.id)
        task = self._tasks.get(item.id)
        if task is not None and not task.done():
            task.cancel()
        return task

    def forget_retry(self, id: str) -> None:
        handle = self._timers.pop(id, None)
        if handle is not None:
            handle.cancel()
        self._attempts.pop(id, None)

    async def shutdown(self) -> None:
        for handle in self._timers.values():
            handle.cancel()
        self._timers.clear()
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # ------------------------------------------------------------------ one copy
    async def _copy(self, item: DownloadItem) -> None:
        from xdccmule.core.downloads import State
        mgr = self._mgr
        me = asyncio.current_task()
        samples: deque[tuple[float, int]] = deque()

        def progress(sent: int, total: int) -> None:
            if item.state != State.UPLOADING or self._tasks.get(item.id) is not me:
                return
            now = time.monotonic()
            samples.append((now, sent))
            while len(samples) > 2 and now - samples[1][0] >= SPEED_WINDOW:
                samples.popleft()
            t0, s0 = samples[0]
            item.upload_sent, item.upload_total = sent, total
            item.upload_speed = (sent - s0) / (now - t0) if now > t0 else item.upload_speed
            mgr._changed(item)

        dest = None
        try:
            dest = _dest.get_destination(mgr._settings, item.destination)
            if dest is None:
                self._failed(item, ERR_GONE.format(name=item.destination_name or item.destination),
                             temporary=False)
                return
            if item.destination_name != dest.name:
                item.destination_name = dest.name
                mgr._changed(item)
            samples.append((time.monotonic(), 0))
            remote = await _dest.upload(Path(item.final_file), dest,
                                        category_dir(mgr._settings, item.pack.category),
                                        progress, name=self._remote_name(item))
        except asyncio.CancelledError:
            raise                      # stopped, removed or shutting down: they set the state
        except _dest.UploadError as e:
            self._failed(item, ERR_COPY.format(name=dest.name, reason=e.reason),
                         temporary=e.temporary)
        except Exception as e:
            log.exception("copia di %s non riuscita", item.id)
            name = dest.name if dest is not None else item.destination_name
            self._failed(item, ERR_COPY.format(name=name, reason=f"errore imprevisto: {e}"),
                         temporary=False)
        else:
            if item.state == State.UPLOADING and mgr._find(item.id) is item:
                self._succeeded(item, dest, remote)
        finally:
            if self._tasks.get(item.id) is me:
                del self._tasks[item.id]
            self.pump()

    @staticmethod
    def _remote_name(item: DownloadItem) -> str:
        """The clean pack name (the local one may carry a " (1)" from the category move)."""
        name = safe_filename(item.pack.filename or "")
        return name if name != "file" else Path(item.final_file).name

    def _succeeded(self, item: DownloadItem, dest: _dest.Destination, remote: str) -> None:
        from xdccmule.core.downloads import State
        mgr = self._mgr
        self._attempts.pop(item.id, None)
        local = Path(item.final_file)
        item.remote_path = remote
        mgr._save()                       # where the copy is, before the local file goes
        if not (dest.keep_local or item.found_local):
            mgr._unlink(local)
        mgr._log(f"copiato su {dest.name}: {remote}")
        mgr._set(item, State.DONE, remote_path=remote, upload_sent=item.upload_total,
                 upload_speed=0, upload_failed=False, upload_temporary=False, error="",
                 upload_waiting=False, final_file=str(local) if local.exists() else "")
        mgr._done(item)

    def _failed(self, item: DownloadItem, text: str, *, temporary: bool) -> None:
        from xdccmule.core.downloads import State
        mgr = self._mgr
        if mgr._find(item.id) is not item or item.state != State.UPLOADING:
            return
        used = self._attempts.get(item.id, 0)
        delays = mgr._retry_delays
        error = text
        if temporary and mgr._settings.auto_retry and not mgr._shutting_down \
                and used < len(delays):
            delay = delays[used]
            self._attempts[item.id] = used + 1
            error = f"{text}{RETRY_NOTE}{max(1, math.ceil(delay))} s " \
                    f"({used + 1}/{len(delays)})"
            self._timers[item.id] = asyncio.get_running_loop().call_later(
                delay, self._retry_due, item.id)
        else:
            self._attempts.pop(item.id, None)
        mgr._log(f"errore su {item.pack.filename}: {error}")
        mgr._set(item, State.ERROR, error=error, upload_failed=True,
                 upload_temporary=temporary, upload_speed=0, upload_waiting=False)

    def _retry_due(self, id: str) -> None:
        from xdccmule.core.downloads import State
        self._timers.pop(id, None)
        item = self._mgr._find(id)
        if item is not None and item.state == State.ERROR and item.upload_failed:
            self.begin(item)
