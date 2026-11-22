"""Application entry point."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import qasync
from PySide6.QtCore import (QCoreApplication, QEvent, QLibraryInfo, QLocale, QLockFile,
                            QStandardPaths, QTranslator)
from PySide6.QtWidgets import QApplication, QMessageBox

from xdccmule.ui.bridge import EngineBridge
from xdccmule.ui.main_window import MainWindow


def _location(kind: QStandardPaths.StandardLocation) -> Path:
    return Path(QStandardPaths.writableLocation(kind))


def acquire_single_instance(data_dir: Path) -> QLockFile | None:
    """Take the per-user lock; None if another live instance already holds it."""
    data_dir.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(data_dir / "xdccmule.lock"))
    if lock.tryLock(100):
        return lock
    if lock.removeStaleLockFile() and lock.tryLock(100):    # left behind by a crashed run
        return lock
    return None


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
    bridge.refresh_news()
    try:
        window.show()
        if on_shown:
            on_shown(window)
        await done.wait()
    finally:
        # Destroy the widget tree now, while the QApplication and the loop are alive:
        # Python lambdas connected to its signals keep it in a reference cycle, so it
        # would otherwise survive until interpreter teardown and be freed there in
        # arbitrary order with the QApplication ("shared QObject was deleted directly").
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def main() -> None:
    app = QApplication(sys.argv)
    translator = QTranslator()      # Qt's own Italian texts (the dialogs also set explicit labels)
    if translator.load(QLocale("it"), "qtbase", "_",
                       QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    app.setApplicationName("xdccMule")
    app.setOrganizationName("xdccMule")
    app.setQuitOnLastWindowClosed(False)    # we quit ourselves after the async shutdown
    data_dir = _location(QStandardPaths.AppDataLocation)
    lock = acquire_single_instance(data_dir)
    if lock is None:
        box = QMessageBox(QMessageBox.Information, "xdccMule", "xdccMule è già aperto.")
        box.addButton("OK", QMessageBox.AcceptRole)
        box.exec()
        return
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    bridge = EngineBridge(data_dir,
                          _location(QStandardPaths.DownloadLocation) / "xdccMule")
    with loop:
        try:
            loop.run_until_complete(run(bridge))
        finally:
            lock.unlock()


if __name__ == "__main__":
    main()
