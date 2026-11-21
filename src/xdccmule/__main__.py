"""Application entry point."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import qasync
from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication

from xdccmule.ui.bridge import EngineBridge
from xdccmule.ui.main_window import MainWindow


def _location(kind: QStandardPaths.StandardLocation) -> Path:
    return Path(QStandardPaths.writableLocation(kind))


async def run(bridge: EngineBridge, on_shown=None) -> None:
    """Run the UI until the window is closed; shutdown happens while the loop is alive."""
    done = asyncio.Event()

    async def shutdown() -> None:
        try:
            await bridge.stop()
        finally:
            done.set()

    await bridge.start()
    window = MainWindow(bridge, shutdown)
    window.show()
    if on_shown:
        on_shown(window)
    await done.wait()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("xdccMule")
    app.setOrganizationName("xdccMule")
    app.setQuitOnLastWindowClosed(False)    # we quit ourselves after the async shutdown
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    bridge = EngineBridge(_location(QStandardPaths.AppDataLocation),
                          _location(QStandardPaths.DownloadLocation) / "xdccMule")
    with loop:
        loop.run_until_complete(run(bridge))


if __name__ == "__main__":
    main()
