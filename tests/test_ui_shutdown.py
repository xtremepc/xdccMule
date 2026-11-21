import asyncio

import qasync
from PySide6.QtCore import QTimer

from xdccmule.__main__ import run
from xdccmule.ui.bridge import EngineBridge


def test_window_close_runs_async_shutdown(qapp, tmp_path):
    bridge = EngineBridge(tmp_path / "d", tmp_path / "dl")
    closed = []
    orig = bridge.pool.close_all

    async def close_all():
        closed.append(1)
        await orig()
    bridge.pool.close_all = close_all
    old_loop = asyncio.get_event_loop_policy()._local._loop if hasattr(
        asyncio.get_event_loop_policy(), "_local") else None
    loop = qasync.QEventLoop(qapp)
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(run(bridge, lambda w: QTimer.singleShot(100, w.close)))
    finally:
        asyncio.set_event_loop(old_loop)
        loop.close()
    assert closed == [1]
    assert (tmp_path / "d" / "queue.json").exists()
