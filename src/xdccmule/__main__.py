"""Application entry point."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from xdccmule.core.datalock import DataDirLocked

MSG_NO_DESKTOP = ("La versione desktop di xdccMule non è installata (mancano PySide6 o qasync).\n"
                  "Installa la versione desktop con: pip install -e '.[desktop]'")

try:
    import qasync
    from PySide6.QtCore import (QCoreApplication, QEvent, QLibraryInfo, QLocale, QLockFile,
                                QStandardPaths, QTranslator)
    from PySide6.QtWidgets import QApplication, QMessageBox

    from xdccmule.ui.bridge import EngineBridge
    from xdccmule.ui.main_window import MainWindow
except ModuleNotFoundError as _exc:          # web-only install: explain instead of a traceback
    if (_exc.name or "").split(".")[0] not in ("PySide6", "shiboken6", "qasync"):
        raise
    _MISSING_DESKTOP = True
else:
    _MISSING_DESKTOP = False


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


def _message(text: str) -> None:
    box = QMessageBox(QMessageBox.Information, "xdccMule", text)
    box.addButton("OK", QMessageBox.AcceptRole)
    box.exec()


def main() -> None:
    if _MISSING_DESKTOP:
        print(MSG_NO_DESKTOP, file=sys.stderr)
        raise SystemExit(1)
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
        _message("xdccMule è già aperto.")
        return
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    bridge = EngineBridge(data_dir,
                          _location(QStandardPaths.DownloadLocation) / "xdccMule")
    refused: DataDirLocked | None = None
    with loop:
        try:
            loop.run_until_complete(run(bridge))
        except DataDirLocked as e:     # xdccmule-web pointed at this folder (engine.lock)
            refused = e
        finally:
            lock.unlock()
    if refused is not None:
        _message(str(refused))


if __name__ == "__main__":
    main()
