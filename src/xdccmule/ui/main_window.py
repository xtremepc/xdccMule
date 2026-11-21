"""Main window: search box, filters, results table, queue area."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QUrl, Qt
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QMainWindow,
    QMenu, QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget, QLineEdit, QLabel,
)

from xdccmule.core.downloads import State
from xdccmule.core.settings import add_history
from xdccmule.ui.log_window import LogWindow
from xdccmule.ui.queue_model import ProgressDelegate, QueueModel
from xdccmule.ui.results_model import ResultsFilter, ResultsModel

ALL = "Tutte"
_STOPPABLE = {State.WAITING, State.CONNECTING, State.REQUESTED, State.BOT_QUEUE, State.DOWNLOADING}


class MainWindow(QMainWindow):
    def __init__(self, bridge, shutdown=None) -> None:
        super().__init__()
        self.bridge = bridge
        self._shutdown = shutdown      # async callable run before the window really closes
        self._closing = False
        self.setWindowTitle("xdccMule")
        self.resize(1100, 760)
        self._searching = False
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
        self.search_combo.lineEdit().setPlaceholderText("Cerca un file…")
        self.search_combo.lineEdit().returnPressed.connect(self._start_search)
        self.search_button = QPushButton("Cerca")
        self.search_button.clicked.connect(self._toggle_search)
        self.network_combo = QComboBox(); self.network_combo.addItem(ALL)
        self.category_combo = QComboBox(); self.category_combo.addItem(ALL)
        self.network_combo.currentIndexChanged.connect(
            lambda: self.proxy.set_network(self._sel(self.network_combo)))
        self.category_combo.currentIndexChanged.connect(
            lambda: self.proxy.set_category(self._sel(self.category_combo)))
        self.text_filter = QLineEdit(placeholderText="Filtra per nome file")
        self.text_filter.textChanged.connect(self.proxy.set_text)
        self.download_button = QPushButton("Scarica")
        self.download_button.clicked.connect(self._download_selected)

        row1 = QHBoxLayout()
        row1.addWidget(self.search_combo, 1); row1.addWidget(self.search_button)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Rete:")); row2.addWidget(self.network_combo)
        row2.addWidget(QLabel("Categoria:")); row2.addWidget(self.category_combo)
        row2.addWidget(self.text_filter, 1); row2.addWidget(self.download_button)

        # results table
        self.results_view = QTableView()
        self.results_view.setModel(self.proxy)
        self.results_view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.results_view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.results_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results_view.setSortingEnabled(False)   # the model sorts itself (fast native keys)
        self.results_view.verticalHeader().hide()
        hdr = self.results_view.horizontalHeader()
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        hdr.sortIndicatorChanged.connect(self.model.sort)
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setStretchLastSection(True)
        self.results_view.setColumnWidth(0, 420)
        self.results_view.doubleClicked.connect(self._download_index)

        top = QWidget()
        lay = QVBoxLayout(top)
        lay.addLayout(row1); lay.addLayout(row2); lay.addWidget(self.results_view, 1)

        self.queue_model = QueueModel(self)
        self.queue_view = QTableView()
        self.queue_view.setModel(self.queue_model)
        self.queue_view.setItemDelegateForColumn(2, ProgressDelegate(self.queue_view))
        self.queue_view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.queue_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.queue_view.verticalHeader().hide()
        qh = self.queue_view.horizontalHeader()
        qh.setSectionResizeMode(QHeaderView.Interactive)
        qh.setStretchLastSection(True)
        self.queue_view.setColumnWidth(0, 380)
        self.queue_view.setColumnWidth(2, 150)
        self.queue_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.queue_view.customContextMenuRequested.connect(self._queue_context_menu)
        self.queue_panel = QWidget()
        self.queue_panel.setObjectName("queuePanel")
        qlay = QVBoxLayout(self.queue_panel)
        qlay.setContentsMargins(0, 0, 0, 0)
        qlay.addWidget(self.queue_view)
        for it in bridge.manager.items():
            self.queue_model.upsert(it)
        bridge.item_changed.connect(self._on_item_changed)

        self.log_window = LogWindow(self)   # created hidden at startup: buffers every line
        bridge.log.connect(self.log_window.append)
        for line in bridge.drain_log_backlog():    # logged during bridge.start()
            self.log_window.append(line)

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(top)
        self.splitter.addWidget(self.queue_panel)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.setCentralWidget(self.splitter)

        self._build_menus()
        self._update_status()

        bridge.packs_found.connect(self._on_packs)
        bridge.list_outcome.connect(self._on_outcome)
        bridge.search_finished.connect(self._on_finished)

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
            tools.addAction(act)
            self.tool_actions[name] = act
        tools.setToolTipsVisible(True)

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

    # ------------------------------------------------------------------ queue
    def _on_item_changed(self, item) -> None:
        if any(i.id == item.id for i in self.bridge.manager.items()):
            self.queue_model.upsert(item)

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
        return menu

    def _remove(self, item, delete_partial: bool) -> None:
        self.bridge.manager.remove(item.id, delete_partial)
        self.queue_model.remove(item.id)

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
        self.model.clear()
        self._ok = self._err = 0
        self._reset_filter_combos()
        self._update_status()
        self._set_searching(True)
        self.bridge.start_search(query)

    def _set_searching(self, on: bool) -> None:
        self._searching = on
        self.search_button.setText("Ferma" if on else "Cerca")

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
        self._set_searching(False)

    def _update_status(self) -> None:
        self.statusBar().showMessage(
            f"Liste: {self._ok} risposte, {self._err} in errore — "
            f"{self.model.rowCount()} risultati")

    # ------------------------------------------------------------------ download
    def _download_index(self, proxy_index) -> None:
        src = self.proxy.mapToSource(proxy_index)
        if src.isValid():
            self.bridge.manager.add(self.model.pack_at(src.row()))

    def _download_selected(self) -> None:
        for idx in self.results_view.selectionModel().selectedRows():
            self._download_index(idx)
