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


async def _run(app: QApplication) -> None:
    quit_event = asyncio.Event()
    app.aboutToQuit.connect(quit_event.set)
    data_dir = _location(QStandardPaths.AppDataLocation)
    bridge = EngineBridge(data_dir, _location(QStandardPaths.DownloadLocation) / "xdccMule")
    await bridge.start()
    window = MainWindow(bridge)
    window.show()
    try:
        await quit_event.wait()
    finally:
        await bridge.stop()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("xdccMule")
    app.setOrganizationName("xdccMule")
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    with loop:
        loop.run_until_complete(_run(app))


if __name__ == "__main__":
    main()
