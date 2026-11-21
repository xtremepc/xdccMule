"""Main window: search box, filters, results table, queue area."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QMainWindow,
    QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget, QLineEdit, QLabel,
)

from xdccmule.core.settings import add_history
from xdccmule.ui.results_model import ResultsFilter, ResultsModel

ALL = "Tutte"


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

        self.queue_panel = QWidget()
        self.queue_panel.setObjectName("queuePanel")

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
            act.setEnabled(False)
            act.setToolTip("Disponibile a breve")
            tools.addAction(act)
            self.tool_actions[name] = act
        tools.setToolTipsVisible(True)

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
