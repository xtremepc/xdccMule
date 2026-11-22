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
        windows.extend([w, w.log_page])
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


def test_quit_with_a_running_search_leaves_no_task(qapp, tmp_path):
    ended = []

    async def endless(*a):
        try:
            await asyncio.sleep(3600)
        finally:
            ended.append(1)
    bridge = EngineBridge(tmp_path / "d", tmp_path / "dl", search_fn=endless)
    tasks = []

    def on_shown(w):
        w.search_page.start_search("qualcosa")
        tasks.append(bridge._search_task)
        QTimer.singleShot(100, w.close)

    loop = qasync.QEventLoop(qapp)
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run(bridge, on_shown))
        assert tasks and tasks[0].done() and ended == [1]
        assert bridge._search_task is None
    finally:
        _close_loop(loop)


def test_quit_waits_for_a_search_that_unwinds_slowly(qapp, tmp_path):
    """Like search_all closing its HTTP client: awaits inside the finally."""
    ended = []

    async def endless(*a):
        try:
            await asyncio.sleep(3600)
        finally:
            for _ in range(5):
                await asyncio.sleep(0.04)
            ended.append(1)
    bridge = EngineBridge(tmp_path / "d", tmp_path / "dl", search_fn=endless)
    tasks = []

    def on_shown(w):
        def second():
            w.search_page.start_search("due")      # "uno" starts unwinding (200 ms)
            tasks.append(bridge._search_task)
        w.search_page.start_search("uno")
        tasks.append(bridge._search_task)
        QTimer.singleShot(30, second)
        QTimer.singleShot(100, w.close)            # quit while "uno" is still unwinding

    loop = qasync.QEventLoop(qapp)
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run(bridge, on_shown))
        assert all(t.done() for t in tasks) and ended == [1, 1]
    finally:
        _close_loop(loop)
