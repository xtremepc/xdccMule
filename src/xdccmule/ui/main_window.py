"""Main window: big toolbar switching full-window pages (eMule style) and a status bar."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, QTimer, QProcess, Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QLabel, QMainWindow, QStackedWidget, QSystemTrayIcon, QToolBar,
)

from xdccmule.core.downloads import State
from xdccmule.ui.download_page import ACTIVE, DownloadPage
from xdccmule.ui.icons import icon
from xdccmule.ui.log_page import LogPage
from xdccmule.ui.news_page import NewsPage
from xdccmule.ui.queue_model import format_speed
from xdccmule.ui.search_page import SearchPage
from xdccmule.ui.theme import apply_theme

APP_ICON = Path(__file__).resolve().parent.parent / "resources" / "icon.png"
TRAY_VISIBLE_MS = 10_000
STATUS_REFRESH_MS = 1000
# toolbar: (key, text, icon, page name or None for a dialog)
TOOLBAR = (("novita", "Novità", "news", "novita"), ("cerca", "Cerca", "search", "cerca"),
           ("download", "Download", "download", "download"),
           ("archivio", "Archivio", "archive", None), ("registro", "Registro", "log", "registro"),
           ("impostazioni", "Impostazioni", "settings", None))


def status_line(speed: float, active: int, networks: int, lists_ok: int,
                lists_total: int | None) -> str:
    vel = format_speed(speed) if speed > 0 else "0 KB/s"
    downloads = "1 download attivo" if active == 1 else f"{active} download attivi"
    nets = "1 rete collegata" if networks == 1 else f"{networks} reti collegate"
    lists = "liste —" if lists_total is None else f"liste {lists_ok}/{lists_total}"
    return f"↓ {vel} · {downloads} · {nets} · {lists}"


def applescript_quote(text: str) -> str:
    """``text`` as an AppleScript string literal (backslashes and quotes escaped)."""
    flat = " ".join(text.splitlines()) if text else ""
    return '"' + flat.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notification_script_args(title: str, text: str) -> list[str]:
    script = (f"display notification {applescript_quote(text)} with title \"xdccMule\" "
              f"subtitle {applescript_quote(title)}")
    return ["-e", script]


def _start_detached(program: str, args: list[str]) -> bool:
    return QProcess.startDetached(program, args)


class MainWindow(QMainWindow):
    def __init__(self, bridge, shutdown=None) -> None:
        super().__init__()
        self.bridge = bridge
        self._shutdown = shutdown      # async callable run before the window really closes
        self._closing = False
        self.setWindowTitle("xdccMule")
        self.resize(1100, 760)
        self._tray: QSystemTrayIcon | None = None
        self._tray_timer = QTimer(self)
        self._tray_timer.setSingleShot(True)

        self.search_page = SearchPage(bridge)
        self.download_page = DownloadPage(bridge)
        self.news_page = NewsPage(bridge)
        self.news_page.search_requested.connect(self._search_from_news)
        self.log_page = LogPage()          # created at startup: buffers every line
        bridge.log.connect(self.log_page.append)
        for line in bridge.drain_log_backlog():    # logged during bridge.start()
            self.log_page.append(line)
        self._pages = {"novita": self.news_page, "cerca": self.search_page,
                       "download": self.download_page, "registro": self.log_page}
        self.pages = QStackedWidget()
        for widget in self._pages.values():
            self.pages.addWidget(widget)
        self.setCentralWidget(self.pages)

        # the widgets other code and tests reach through the window
        sp, dp = self.search_page, self.download_page
        self.search_combo, self.network_combo = sp.search_combo, sp.network_combo
        self.category_combo, self.text_filter = sp.category_combo, sp.text_filter
        self.search_action, self.download_action = sp.search_action, sp.download_action
        self.queue_model, self.queue_view = dp.queue_model, dp.queue_view
        self.queue_panel, self.queue_title = dp.queue_panel, dp.queue_title
        self.sources_panel, self.queue_split = dp.sources_panel, dp.queue_split
        self.build_queue_menu, self.show_sources = dp.build_queue_menu, dp.show_sources
        self.build_columns_menu = sp.build_columns_menu

        self.status_label = QLabel()
        self.status_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.statusBar().addPermanentWidget(self.status_label, 1)
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._update_status_bar)
        self._status_timer.start(STATUS_REFRESH_MS)       # speeds change without events
        bridge.item_changed.connect(self._update_status_bar)
        bridge.item_done.connect(self._on_item_done)
        bridge.networks_changed.connect(self._update_status_bar)
        sp.status_changed.connect(self._update_status_bar)
        sp.queued.connect(lambda name: self.statusBar().showMessage(
            f"Aggiunto alla coda: {name}", 3000))
        if hasattr(bridge, "lists_verified"):
            bridge.lists_verified.connect(self._on_lists_verified)

        self._build_menus()
        self._build_toolbar()
        self.show_page("cerca")
        self._update_status_bar()
        apply_theme(QApplication.instance(), bridge.settings.theme)
        self.apply_columns(bridge.settings.hidden_columns)

    def _on_lists_verified(self, ok: int, total: int) -> None:
        self.search_page.lists_ok, self.search_page.lists_total = ok, total
        self.search_page.lists_seen = total
        self._update_status_bar()

    def _search_from_news(self, query: str) -> None:
        self.show_page("cerca")
        self.search_page.start_search(query)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.ApplicationPaletteChange:
            self._refresh_icons()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        if self._shutdown is None or self._closing:
            event.accept()
            return
        self._closing = True
        event.ignore()
        self._status_timer.stop()
        self.search_page.stop_search()        # bridge.stop() then waits for it to unwind
        self.hide()
        import asyncio
        asyncio.ensure_future(self._shutdown())

    # ------------------------------------------------------------------ pages
    def page(self, name: str):
        return self._pages[name]

    def current_page(self) -> str:
        current = self.pages.currentWidget()
        return next(k for k, w in self._pages.items() if w is current)

    def show_page(self, name: str) -> None:
        self.pages.setCurrentWidget(self._pages[name])
        act = getattr(self, "toolbar_actions", {}).get(name)
        if act is not None:
            act.setChecked(True)

    # current search tab (None without searches)
    @property
    def results_view(self):
        tab = self.search_page.current()
        return tab.view if tab else None

    @property
    def model(self):
        tab = self.search_page.current()
        return tab.model if tab else None

    @property
    def proxy(self):
        tab = self.search_page.current()
        return tab.proxy if tab else None

    def empty_state(self) -> str:
        return self.search_page.empty_state()

    def apply_columns(self, hidden: list[str]) -> None:
        self.search_page.apply_columns(hidden)

    # ------------------------------------------------------------------ menus
    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        quit_action = QAction("Esci", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)
        tools = self.menuBar().addMenu("&Strumenti")
        self.tool_actions = {}
        for name in ("Archivio…", "Impostazioni…", "Registro"):
            act = QAction(name, self)
            if name == "Registro":
                act.triggered.connect(lambda: self.show_page("registro"))
            elif name == "Archivio…":
                act.triggered.connect(self._show_archive)
            else:
                act.triggered.connect(self._show_settings)
                act.setMenuRole(QAction.PreferencesRole)
                act.setShortcut(QKeySequence(QKeySequence.Preferences)
                                if QKeySequence.keyBindings(QKeySequence.Preferences)
                                else QKeySequence("Ctrl+,"))
            tools.addAction(act)
            self.tool_actions[name] = act
        tools.setToolTipsVisible(True)

    def _build_toolbar(self) -> None:
        self.toolbar = QToolBar("Principale", self)
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.toolbar.setIconSize(QSize(32, 32))
        self.toolbar.toggleViewAction().setEnabled(False)   # it cannot be hidden
        self.addToolBar(self.toolbar)
        group = QActionGroup(self)
        group.setExclusive(True)
        self.toolbar_actions: dict[str, QAction] = {}
        for key, text, icon_name, page in TOOLBAR:
            act = QAction(icon(icon_name), text, self)
            act.setToolTip(text)
            if page is not None:
                act.setCheckable(True)
                group.addAction(act)
                act.triggered.connect(lambda _=False, n=page: self.show_page(n))
            elif key == "archivio":
                act.triggered.connect(self._show_archive)
            else:
                act.triggered.connect(self._show_settings)
            self.toolbar.addAction(act)
            self.toolbar_actions[key] = act

    def _refresh_icons(self) -> None:
        if not hasattr(self, "toolbar_actions"):
            return
        for key, _text, icon_name, _page in TOOLBAR:
            self.toolbar_actions[key].setIcon(icon(icon_name))
        self.search_page.refresh_icons()
        self.news_page.refresh_icons()
        self.queue_view.viewport().update()

    def _show_archive(self) -> None:
        from xdccmule.ui import archive_dialog
        archive_dialog.ArchiveDialog(self.bridge, self).exec()

    def _show_settings(self) -> None:
        from xdccmule.ui import settings_dialog
        settings_dialog.SettingsDialog(self.bridge, self).exec()

    # ------------------------------------------------------------------ status bar
    def status_text(self) -> str:
        return self.status_label.text()

    def _update_status_bar(self, *_) -> None:
        items = self.bridge.manager.items()
        speed = sum(i.speed for i in items if i.state == State.DOWNLOADING)
        active = sum(i.state in ACTIVE for i in items)
        ok, total = self.search_page.lists_text()
        self.status_label.setText(
            status_line(speed, active, self.bridge.connected_networks(), ok, total))

    # ------------------------------------------------------------------ completion
    def _on_item_done(self, item) -> None:
        s = self.bridge.settings
        if s.notify_done:
            self._notify("Download completato", item.pack.filename)
        if s.sound_done:
            QApplication.beep()

    def _notify(self, title: str, text: str) -> None:
        if sys.platform == "darwin":
            # Qt's tray messages use the deprecated NSUserNotificationCenter and may never show
            _start_detached("osascript", notification_script_args(title, text))
            return
        if self._tray is None:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            self._tray = QSystemTrayIcon(QIcon(str(APP_ICON)), self)
            self._tray_timer.timeout.connect(self._tray.hide)
        self._tray.show()
        self._tray.showMessage(title, text)
        self._tray_timer.start(TRAY_VISIBLE_MS)     # no permanent menu-bar icon
