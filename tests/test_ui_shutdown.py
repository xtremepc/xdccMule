import asyncio

import qasync
import shiboken6
from PySide6.QtCore import QTimer

from xdccmule.__main__ import run
from xdccmule.ui.bridge import EngineBridge


def _close_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Same teardown as asyncio.run(): cancel leftovers, finish async generators, close."""
    try:
        pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.run_until_complete(loop.shutdown_default_executor())
    finally:
        asyncio.set_event_loop(None)
        loop.close()


def test_window_close_runs_async_shutdown(qapp, tmp_path):
    bridge = EngineBridge(tmp_path / "d", tmp_path / "dl")
    closed = []
    orig = bridge.pool.close_all

    async def close_all():
        closed.append(1)
        await orig()
    bridge.pool.close_all = close_all
    windows = []

    def on_shown(w):
        windows.extend([w, w.log_window])
        QTimer.singleShot(100, w.close)

    loop = qasync.QEventLoop(qapp)
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run(bridge, on_shown))
    finally:
        _close_loop(loop)
    assert closed == [1]
    assert (tmp_path / "d" / "queue.json").exists()
    # run() destroys the whole widget tree (log window included) before returning,
    # so nothing Qt-owned is left for interpreter teardown
    assert len(windows) == 2
    assert not any(shiboken6.isValid(w) for w in windows)
