"""Main window: search box, filters, results table, queue area."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QProcess, QSize, QTimer, QUrl, Qt
from PySide6.QtGui import QAction, QDesktopServices, QFont, QIcon, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QMainWindow,
    QApplication, QFileDialog, QMenu, QSplitter, QSystemTrayIcon, QTableView, QToolBar,
    QVBoxLayout, QWidget, QLineEdit, QLabel,
)

from xdccmule.core.downloads import State
from xdccmule.core.settings import add_history
from xdccmule.ui.icons import icon
from xdccmule.ui.log_window import LogWindow
from xdccmule.ui.pieces_delegate import PiecesDelegate
from xdccmule.ui.sources_panel import SourcesPanel
from xdccmule.ui.queue_model import QueueModel
from xdccmule.ui.results_model import COLUMNS as RESULT_COLUMNS, ResultsFilter, ResultsModel
from xdccmule.ui.theme import apply_theme

ALL = "Tutte"
EMPTY_INITIAL = "Scrivi un titolo e premi Invio"
EMPTY_SEARCHING = "Ricerca in corso…"
EMPTY_FILTERS = "Nessun risultato con questi filtri"
EMPTY_STOPPED = "Ricerca interrotta"
APP_ICON = Path(__file__).resolve().parent.parent / "resources" / "icon.png"
TRAY_VISIBLE_MS = 10_000
_ACTIVE = {State.CONNECTING, State.REQUESTED, State.DOWNLOADING}
_QUEUED = {State.WAITING, State.BOT_QUEUE}
_STOPPABLE = {State.WAITING, State.CONNECTING, State.REQUESTED, State.BOT_QUEUE, State.DOWNLOADING}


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
        self._searching = False
        self._finished = False      # the last search ran to its end
        self._stopped = False       # the last search was stopped by hand
        self._tray: QSystemTrayIcon | None = None
        self._tray_timer = QTimer(self)
        self._tray_timer.setSingleShot(True)
        self._query = ""
        self._ok = 0
        self._err = 0
        self._networks: set[str] = set()
        self._categories: set[str] = set()

        self.model = ResultsModel(self)
        self.proxy = ResultsFilter(self)
        self.proxy.setSourceModel(self.model)

        # search row
        self.search_combo = QComboBox(editable=True)
        self.search_combo.setInsertPolicy(QComboBox.NoInsert)
        self.search_combo.addItems(bridge.settings.history)
        self.search_combo.setEditText("")
        big = self.search_combo.font()
        big.setPointSizeF(big.pointSizeF() * 1.2)
        self.search_combo.setFont(big)
        self.search_combo.setMinimumHeight(32)
        self.search_combo.lineEdit().setPlaceholderText("Cerca un file…")
        self.search_combo.lineEdit().returnPressed.connect(self._start_search)
        self._search_icon_action = self.search_combo.lineEdit().addAction(
            icon("search"), QLineEdit.LeadingPosition)
        self.network_combo = QComboBox(); self.network_combo.addItem(ALL)
        self.category_combo = QComboBox(); self.category_combo.addItem(ALL)
        self.network_combo.currentIndexChanged.connect(
            lambda: self.proxy.set_network(self._sel(self.network_combo)))
        self.category_combo.currentIndexChanged.connect(
            lambda: self.proxy.set_category(self._sel(self.category_combo)))
        self.text_filter = QLineEdit(placeholderText="Filtra per nome file")
        self.text_filter.textChanged.connect(self.proxy.set_text)

        row1 = QHBoxLayout()
        row1.addWidget(self.search_combo, 1)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Rete:")); row2.addWidget(self.network_combo)
        row2.addWidget(QLabel("Categoria:")); row2.addWidget(self.category_combo)
        row2.addWidget(self.text_filter, 1)

        # results table
        self.results_view = QTableView()
        self.results_view.setModel(self.proxy)
        self.results_view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.results_view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.results_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results_view.setSortingEnabled(False)   # the model sorts itself (fast native keys)
        self._style_table(self.results_view)
        hdr = self.results_view.horizontalHeader()
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        hdr.sortIndicatorChanged.connect(self.model.sort)
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)      # File takes the free space
        hdr.setStretchLastSection(False)
        hdr.setContextMenuPolicy(Qt.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self._columns_context_menu)
        self.results_view.doubleClicked.connect(self._download_index)

        # empty-state message centred over the results
        self.empty_label = QLabel(self.results_view.viewport())
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setForegroundRole(QPalette.PlaceholderText)
        self.empty_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        font = QFont(self.empty_label.font()); font.setPointSizeF(font.pointSizeF() * 1.25)
        self.empty_label.setFont(font)
        self.results_view.viewport().installEventFilter(self)
        for sig in (self.proxy.rowsInserted, self.proxy.rowsRemoved, self.proxy.modelReset,
                    self.proxy.layoutChanged, self.model.rowsInserted, self.model.modelReset):
            sig.connect(self._update_empty_state)

        top = QWidget()
        lay = QVBoxLayout(top)
        lay.addLayout(row1); lay.addLayout(row2); lay.addWidget(self.results_view, 1)

        self.queue_model = QueueModel(self)
        self.queue_view = QTableView()
        self.queue_view.setModel(self.queue_model)
        self.queue_view.setItemDelegateForColumn(2, PiecesDelegate(self.queue_view))
        self.queue_view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.queue_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._style_table(self.queue_view)
        qh = self.queue_view.horizontalHeader()
        qh.setSectionResizeMode(QHeaderView.Interactive)
        qh.setSectionResizeMode(0, QHeaderView.Stretch)
        qh.setStretchLastSection(False)
        self.queue_view.setColumnWidth(2, 150)
        self.queue_view.setColumnWidth(5, 220)
        self.queue_view.setColumnWidth(6, 110)
        self.queue_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.queue_view.customContextMenuRequested.connect(self._queue_context_menu)
        self.queue_panel = QWidget()
        self.queue_panel.setObjectName("queuePanel")
        qlay = QVBoxLayout(self.queue_panel)
        qlay.setContentsMargins(0, 0, 0, 0)
        self.queue_title = QLabel()
        tf = QFont(self.queue_title.font()); tf.setBold(True)
        self.queue_title.setFont(tf)
        self.queue_title.setContentsMargins(4, 4, 4, 0)
        qlay.addWidget(self.queue_title)
        qlay.addWidget(self.queue_view)
        self.sources_panel = SourcesPanel()
        self.queue_split = QSplitter(Qt.Vertical)      # queue + sources: moves as one block
        self.queue_split.addWidget(self.queue_panel)
        self.queue_split.addWidget(self.sources_panel)
        self.queue_split.setStretchFactor(0, 3)
        self.queue_split.setStretchFactor(1, 2)
        self.queue_split.setSizes([600, 400])
        self.queue_split.setCollapsible(1, False)
        self.queue_view.selectionModel().selectionChanged.connect(self._sync_sources_panel)
        self.queue_model.rowsRemoved.connect(self._sync_sources_panel)
        for it in bridge.manager.items():
            self.queue_model.upsert(it)
        bridge.item_changed.connect(self._on_item_changed)
        bridge.item_done.connect(self._on_item_done)
        self._update_queue_title()

        self.log_window = LogWindow(self)   # created hidden at startup: buffers every line
        bridge.log.connect(self.log_window.append)
        for line in bridge.drain_log_backlog():    # logged during bridge.start()
            self.log_window.append(line)

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(top)
        self.splitter.addWidget(self.queue_split)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.setCentralWidget(self.splitter)

        self._build_menus()
        self._build_toolbar()
        self._update_status()
        self._update_empty_state()
        apply_theme(QApplication.instance(), bridge.settings.theme)
        self.apply_columns(bridge.settings.hidden_columns)

        bridge.packs_found.connect(self._on_packs)
        bridge.list_outcome.connect(self._on_outcome)
        bridge.search_finished.connect(self._on_finished)

    @staticmethod
    def _style_table(view: QTableView) -> None:
        view.verticalHeader().hide()
        view.verticalHeader().setDefaultSectionSize(26)
        view.setAlternatingRowColors(True)
        view.setShowGrid(False)
        view.setWordWrap(False)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.results_view.viewport() and event.type() == QEvent.Resize:
            self._place_empty_label()
        return super().eventFilter(obj, event)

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
        self.hide()
        import asyncio
        asyncio.ensure_future(self._shutdown())

    # ------------------------------------------------------------------ menus
    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        quit_action = QAction("Esci", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)
        tools = self.menuBar().addMenu("&Strumenti")
        self.tool_actions = {}
        for name in ("Archivio…", "Impostazioni…", "Registro…"):
            act = QAction(name, self)
            if name == "Registro…":
                act.triggered.connect(self._show_log)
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
        self.toolbar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.toolbar.setIconSize(QSize(22, 22))
        self.addToolBar(self.toolbar)
        spec = (("search", "Cerca", "search", self._toggle_search),
                ("download", "Scarica", "download", self._download_selected),
                ("settings", "Impostazioni", "settings", self._show_settings),
                ("archive", "Archivio", "archive", self._show_archive),
                ("log", "Registro", "log", self._show_log))
        self.toolbar_actions: dict[str, QAction] = {}
        for key, text, icon_name, slot in spec:
            act = QAction(icon(icon_name), text, self)
            act.setToolTip(text)
            act.triggered.connect(lambda _=False, f=slot: f())
            if key == "settings":
                self.toolbar.addSeparator()
            self.toolbar.addAction(act)
            self.toolbar_actions[key] = act
        self.search_action = self.toolbar_actions["search"]
        self.download_action = self.toolbar_actions["download"]

    def _refresh_icons(self) -> None:
        if not hasattr(self, "toolbar_actions"):
            return
        names = {"search": "stop" if self._searching else "search", "download": "download",
                 "settings": "settings", "archive": "archive", "log": "log"}
        for key, act in self.toolbar_actions.items():
            act.setIcon(icon(names[key]))
        self._search_icon_action.setIcon(icon("search"))
        for view in (self.results_view, self.queue_view):    # file-type icons: asked at paint
            view.viewport().update()

    def _show_archive(self) -> None:
        from xdccmule.ui.archive_dialog import ArchiveDialog
        ArchiveDialog(self.bridge, self).exec()

    def _show_settings(self) -> None:
        from xdccmule.ui.settings_dialog import SettingsDialog
        SettingsDialog(self.bridge, self).exec()

    def _show_log(self) -> None:
        self.log_window.show()
        self.log_window.raise_()
        self.log_window.activateWindow()

    # ------------------------------------------------------------------ columns
    def apply_columns(self, hidden: list[str]) -> None:
        """Hide the results columns named in ``hidden`` ("File" can never be hidden)."""
        for i, name in enumerate(RESULT_COLUMNS):
            self.results_view.setColumnHidden(i, name != "File" and name in hidden)

    def build_columns_menu(self) -> QMenu:
        menu = QMenu(self)
        hidden = self.bridge.settings.hidden_columns
        for i, name in enumerate(RESULT_COLUMNS):
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(name not in hidden)
            act.setEnabled(name != "File")
            act.toggled.connect(lambda on, n=name: self._toggle_column(n, on))
        return menu

    def _toggle_column(self, name: str, visible: bool) -> None:
        hidden = self.bridge.settings.hidden_columns
        if visible and name in hidden:
            hidden.remove(name)
        elif not visible and name not in hidden and name != "File":
            hidden.append(name)
        self.apply_columns(hidden)
        self.bridge.save_settings()

    def _columns_context_menu(self, pos: QPoint) -> None:
        hdr = self.results_view.horizontalHeader()
        menu = self.build_columns_menu()
        menu.exec(hdr.mapToGlobal(pos))
        menu.deleteLater()

    # ------------------------------------------------------------------ empty state
    def empty_state(self) -> str:
        """The message currently shown over the results ("" when hidden)."""
        return "" if self.empty_label.isHidden() else self.empty_label.text()

    def _update_empty_state(self) -> None:
        if self.proxy.rowCount() > 0:
            text = ""
        elif self.model.rowCount() > 0:
            text = EMPTY_FILTERS
        elif self._searching:
            text = EMPTY_SEARCHING
        elif self._stopped:
            text = EMPTY_STOPPED
        elif self._finished and self._query:
            text = (f"Nessun risultato per «{self._query}». "
                    "Prova con meno parole o parole diverse.")
        else:
            text = EMPTY_INITIAL
        self.empty_label.setText(text)
        self.empty_label.setHidden(not text)
        self._place_empty_label()

    def _place_empty_label(self) -> None:
        vp = self.results_view.viewport()
        self.empty_label.setGeometry(vp.rect().adjusted(24, 24, -24, -24))
        self.empty_label.raise_()

    # ------------------------------------------------------------------ queue
    def _on_item_changed(self, item) -> None:
        if any(i.id == item.id for i in self.bridge.manager.items()):
            self.queue_model.upsert(item)
        self.sources_panel.update_item(item)
        self._update_queue_title()

    def _sync_sources_panel(self, *_) -> None:
        """The panel shows the one selected download (by item, not by row), else nothing."""
        items = self._selected_items()
        self.sources_panel.show_item(items[0] if len(items) == 1 else None)

    def show_sources(self, item) -> SourcesPanel:
        """Select the row of ``item`` and give the focus to the sources panel."""
        for row in range(self.queue_model.rowCount()):
            if self.queue_model.item_at(row).id == item.id:
                self.queue_view.selectRow(row)
                break
        self.sources_panel.show_item(item)
        self.sources_panel.setFocus()
        return self.sources_panel

    def _update_queue_title(self) -> None:
        states = [self.queue_model.item_at(r).state for r in range(self.queue_model.rowCount())]
        active = sum(s in _ACTIVE for s in states)
        queued = sum(s in _QUEUED for s in states)
        done = sum(s == State.DONE for s in states)
        self.queue_title.setText(
            f"Download — {active} attivi · {queued} in coda · {done} completati")

    def _selected_items(self) -> list:
        rows = sorted({i.row() for i in self.queue_view.selectionModel().selectedRows()})
        return [self.queue_model.item_at(r) for r in rows]

    def _queue_context_menu(self, pos: QPoint) -> None:
        idx = self.queue_view.indexAt(pos)
        if idx.isValid() and not self.queue_view.selectionModel().isRowSelected(idx.row()):
            self.queue_view.selectRow(idx.row())
        items = self._selected_items()
        if items:
            self.build_queue_menu(items).exec(self.queue_view.viewport().mapToGlobal(pos))

    def build_queue_menu(self, items: list) -> QMenu:
        """Context menu for the given items; each action applies to those where it is enabled."""
        mgr = self.bridge.manager
        menu = QMenu(self)

        def add(text, applies, run):
            targets = [i for i in items if applies(i)]
            act = menu.addAction(text)
            act.setEnabled(bool(targets))
            act.triggered.connect(lambda _=False, t=targets: [run(i) for i in t])
            return act

        add("Ferma", lambda i: i.state in _STOPPABLE, lambda i: mgr.stop(i.id))
        add("Riprendi", lambda i: i.state == State.STOPPED, lambda i: mgr.resume(i.id))
        add("Riprova", lambda i: i.state == State.ERROR, lambda i: mgr.resume(i.id))
        menu.addSeparator()
        add("Rimuovi", lambda i: True, lambda i: self._remove(i, False))
        add("Rimuovi ed elimina file parziale", lambda i: i.state != State.DONE,
            lambda i: self._remove(i, True))
        menu.addSeparator()
        add("Apri file", lambda i: i.state == State.DONE and i.final_file
            and Path(i.final_file).exists(), lambda i: self._open(Path(i.final_file)))
        add("Apri cartella", lambda i: True, lambda i: self._open(self._folder_of(i)))
        menu.addSeparator()
        add("Dettagli fonti…", lambda i: bool(i.segments) or len(i.sources) > 1,
            self.show_sources)
        return menu

    def _remove(self, item, delete_partial: bool) -> None:
        self.bridge.manager.remove(item.id, delete_partial)
        self.queue_model.remove(item.id)
        shown = self.sources_panel.item
        if shown is not None and shown.id == item.id:
            self.sources_panel.show_item(None)
        self._update_queue_title()

    def _folder_of(self, item) -> Path:
        if item.state == State.DONE and item.final_file:
            return Path(item.final_file).parent
        if item.part_file:
            return Path(item.part_file).parent
        return Path(self.bridge.settings.download_dir)

    @staticmethod
    def _open(path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ------------------------------------------------------------------ search
    @staticmethod
    def _sel(combo: QComboBox) -> str | None:
        return None if combo.currentIndex() <= 0 else combo.currentText()

    def _toggle_search(self) -> None:
        if self._searching:
            self.bridge.cancel_search()
            self._stopped = True
            self._set_searching(False)
            return
        self._start_search()

    def _start_search(self) -> None:
        """Start a search with the current text, cancelling any running one."""
        query = self.search_combo.currentText().strip()
        if not query:
            return
        if self._searching:
            self.bridge.cancel_search()
        add_history(self.bridge.settings, query)
        self.bridge.save_settings()
        self.search_combo.blockSignals(True)
        self.search_combo.clear()
        self.search_combo.addItems(self.bridge.settings.history)
        self.search_combo.setEditText(query)
        self.search_combo.blockSignals(False)
        self._finished = self._stopped = False     # before clearing: the model reset refreshes the empty state
        self._query = query
        self.model.clear()
        self._ok = self._err = 0
        self._reset_filter_combos()
        self._update_status()
        self._set_searching(True)
        self.bridge.start_search(query)

    def _set_searching(self, on: bool) -> None:
        self._searching = on
        if hasattr(self, "toolbar_actions"):
            self.toolbar_actions["search"].setText("Ferma" if on else "Cerca")
            self.toolbar_actions["search"].setIcon(icon("stop" if on else "search"))
        self._update_empty_state()

    def _reset_filter_combos(self) -> None:
        for combo, known in ((self.network_combo, self._networks),
                             (self.category_combo, self._categories)):
            combo.blockSignals(True)
            combo.clear(); combo.addItem(ALL)
            combo.blockSignals(False)
            known.clear()
        self.proxy.set_network(None); self.proxy.set_category(None)

    def _on_packs(self, packs: list) -> None:
        self.model.append(packs)     # the proxy insert-sorts each batch
        for combo, known, attr in ((self.network_combo, self._networks, "network"),
                                   (self.category_combo, self._categories, "category")):
            new = {getattr(p, attr) for p in packs} - known
            if new:
                known |= new
                combo.blockSignals(True)
                cur = combo.currentText()
                combo.clear(); combo.addItem(ALL); combo.addItems(sorted(known))
                combo.setCurrentText(cur if cur in known else ALL)
                combo.blockSignals(False)
        self._update_status()

    def _on_outcome(self, outcome) -> None:
        if outcome.ok:
            self._ok += 1
        else:
            self._err += 1
        self._update_status()

    def _on_finished(self) -> None:
        self._finished = True
        self._set_searching(False)
        self._update_status()

    def _update_status(self) -> None:
        if self._finished and self.model.rowCount() == 0:
            self.statusBar().showMessage(
                f"Nessun risultato — liste: {self._ok} risposte, {self._err} in errore")
            return
        self.statusBar().showMessage(
            f"Liste: {self._ok} risposte, {self._err} in errore — "
            f"{self.model.rowCount()} risultati")

    # ------------------------------------------------------------------ download
    def _pack_of(self, proxy_index):
        src = self.proxy.mapToSource(proxy_index)
        return self.model.pack_at(src.row()) if src.isValid() else None

    def _download_index(self, proxy_index) -> None:
        pack = self._pack_of(proxy_index)
        if pack is not None:
            self._queue_packs([pack])

    def _download_selected(self) -> None:
        packs = [self._pack_of(i) for i in self.results_view.selectionModel().selectedRows()]
        self._queue_packs([p for p in packs if p is not None])

    def _queue_packs(self, packs: list) -> None:
        mgr = self.bridge.manager
        if not packs:
            return
        if not self.bridge.settings.ask_each_time:
            for p in packs:
                mgr.add(p)
            return
        def key(p):
            return (p.network.lower(), p.bot.lower(), p.number)
        queued = {key(i.pack) for i in mgr.items() if i.state != State.DONE}
        folder = None
        if any(key(p) not in queued for p in packs):      # an already queued pack needs no folder
            folder = QFileDialog.getExistingDirectory(
                self, "Dove salvare il file?", self.bridge.settings.download_dir)
            if not folder:
                return
        for p in packs:
            if key(p) in queued:
                mgr.add(p)
            else:
                mgr.add(p, dest_dir=folder)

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
