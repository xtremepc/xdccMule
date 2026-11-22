"""Cerca page: query field and filters on top, one closable tab of results per search."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMenu, QStackedWidget, QTableView, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from xdccmule.core.downloads import State
from xdccmule.core.settings import add_history
from xdccmule.ui.icons import icon
from xdccmule.ui.results_model import COLUMNS as RESULT_COLUMNS, ResultsFilter, ResultsModel
from xdccmule.ui.theme import style_table

ALL = "Tutte"
EMPTY_INITIAL = "Scrivi un titolo e premi Invio"
EMPTY_SEARCHING = "Ricerca in corso…"
EMPTY_FILTERS = "Nessun risultato con questi filtri"
EMPTY_STOPPED = "Ricerca interrotta"
TITLE_MAX = 24


def tab_title(query: str) -> str:
    return query if len(query) <= TITLE_MAX else query[:TITLE_MAX - 1].rstrip() + "…"


def _empty_label(parent: QWidget) -> QLabel:
    label = QLabel(parent)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignCenter)
    label.setForegroundRole(QPalette.PlaceholderText)
    label.setAttribute(Qt.WA_TransparentForMouseEvents)
    font = QFont(label.font()); font.setPointSizeF(font.pointSizeF() * 1.25)
    label.setFont(font)
    return label


class ResultsTab(QWidget):
    """The results of one search, with its own model, filters and empty state."""

    def __init__(self, query: str, parent=None) -> None:
        super().__init__(parent)
        self.query = query
        self.search_id: int | None = None
        self.searching = self.finished = self.stopped = False
        self.ok = self.err = 0
        self.lists = 0              # lists this search queries
        self.networks: set[str] = set()
        self.categories: set[str] = set()
        self.network: str | None = None       # filters chosen while this tab was current
        self.category: str | None = None
        self.text = ""

        self.model = ResultsModel(self)
        self.proxy = ResultsFilter(self)
        self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.view.setSortingEnabled(False)   # the model sorts itself (fast native keys)
        style_table(self.view)
        hdr = self.view.horizontalHeader()
        hdr.setSectionsClickable(True)
        hdr.setSortIndicatorShown(True)
        hdr.sortIndicatorChanged.connect(self.model.sort)
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)      # File takes the free space
        hdr.setStretchLastSection(False)
        hdr.setContextMenuPolicy(Qt.CustomContextMenu)

        self.empty_label = _empty_label(self.view.viewport())
        self.view.viewport().installEventFilter(self)
        for sig in (self.proxy.rowsInserted, self.proxy.rowsRemoved, self.proxy.modelReset,
                    self.proxy.layoutChanged, self.model.rowsInserted, self.model.modelReset):
            sig.connect(self.update_empty_state)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view)
        self.update_empty_state()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.view.viewport() and event.type() == QEvent.Resize:
            self._place_empty_label()
        return super().eventFilter(obj, event)

    def apply_columns(self, hidden: list[str]) -> None:
        for i, name in enumerate(RESULT_COLUMNS):
            self.view.setColumnHidden(i, name != "File" and name in hidden)

    def add_packs(self, packs: list) -> bool:
        """Append ``packs``; True when they bring new networks or categories."""
        self.model.append(packs)     # the proxy insert-sorts each batch
        changed = False
        for known, attr in ((self.networks, "network"), (self.categories, "category")):
            new = {getattr(p, attr) for p in packs} - known
            if new:
                known |= new
                changed = True
        return changed

    def set_filters(self, network: str | None, category: str | None, text: str) -> None:
        self.network, self.category, self.text = network, category, text
        self.proxy.set_network(network)
        self.proxy.set_category(category)
        self.proxy.set_text(text)

    def set_state(self, *, searching=False, finished=False, stopped=False) -> None:
        self.searching, self.finished, self.stopped = searching, finished, stopped
        self.update_empty_state()

    def empty_state(self) -> str:
        """The message currently shown over the results ("" when hidden)."""
        return "" if self.empty_label.isHidden() else self.empty_label.text()

    def update_empty_state(self) -> None:
        if self.proxy.rowCount() > 0:
            text = ""
        elif self.model.rowCount() > 0:
            text = EMPTY_FILTERS
        elif self.searching:
            text = EMPTY_SEARCHING
        elif self.stopped:
            text = EMPTY_STOPPED
        elif self.finished:
            text = (f"Nessun risultato per «{self.query}». "
                    "Prova con meno parole o parole diverse.")
        else:
            text = EMPTY_INITIAL
        self.empty_label.setText(text)
        self.empty_label.setHidden(not text)
        self._place_empty_label()

    def _place_empty_label(self) -> None:
        self.empty_label.setGeometry(self.view.viewport().rect().adjusted(24, 24, -24, -24))
        self.empty_label.raise_()


class SearchPage(QWidget):
    queued = Signal(str)           # file name of a pack just added to the queue
    status_changed = Signal()      # the lists counters of the latest search changed

    def __init__(self, bridge, parent=None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self._tabs_by_id: dict[int, ResultsTab] = {}
        self.running_id: int | None = None
        self.latest_id: int | None = None
        self.lists_ok = 0
        self.lists_seen = 0
        self.lists_total: int | None = None      # None until the first search
        self._sort: tuple[int, Qt.SortOrder] | None = None

        self.search_combo = QComboBox(editable=True)
        self.search_combo.setInsertPolicy(QComboBox.NoInsert)
        self.search_combo.addItems(bridge.settings.history)
        self.search_combo.setEditText("")
        big = self.search_combo.font()
        big.setPointSizeF(big.pointSizeF() * 1.2)
        self.search_combo.setFont(big)
        self.search_combo.setMinimumHeight(32)
        self.search_combo.lineEdit().setPlaceholderText("Cerca un file…")
        self.search_combo.lineEdit().returnPressed.connect(self.start_search)
        self._search_icon_action = self.search_combo.lineEdit().addAction(
            icon("search"), QLineEdit.LeadingPosition)
        self.search_action = QAction(icon("search"), "Cerca", self)
        self.search_action.triggered.connect(self.toggle_search)
        self.download_action = QAction(icon("download"), "Scarica", self)
        self.download_action.setToolTip("Scarica il file selezionato")
        self.download_action.triggered.connect(self.download_selected)
        search_button = self._button(self.search_action)
        search_button.setMinimumHeight(32)
        download_button = self._button(self.download_action)

        self.network_combo = QComboBox(); self.network_combo.addItem(ALL)
        self.category_combo = QComboBox(); self.category_combo.addItem(ALL)
        self.network_combo.currentIndexChanged.connect(self._apply_filters)
        self.category_combo.currentIndexChanged.connect(self._apply_filters)
        self.text_filter = QLineEdit(placeholderText="Filtra per nome file")
        self.text_filter.textChanged.connect(self._apply_filters)
        self.count_label = QLabel()
        self.count_label.setForegroundRole(QPalette.PlaceholderText)

        row1 = QHBoxLayout()
        row1.addWidget(self.search_combo, 1); row1.addWidget(search_button)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Rete:")); row2.addWidget(self.network_combo)
        row2.addWidget(QLabel("Categoria:")); row2.addWidget(self.category_combo)
        row2.addWidget(self.text_filter, 1)
        row2.addWidget(self.count_label); row2.addWidget(download_button)

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._on_current_changed)
        self.placeholder = QLabel(EMPTY_INITIAL)
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setForegroundRole(QPalette.PlaceholderText)
        font = QFont(self.placeholder.font()); font.setPointSizeF(font.pointSizeF() * 1.25)
        self.placeholder.setFont(font)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.placeholder)
        self.stack.addWidget(self.tabs)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 0, 6, 0)
        lay.addLayout(row1); lay.addLayout(row2); lay.addWidget(self.stack, 1)

        bridge.packs_found.connect(self._on_packs)
        bridge.list_outcome.connect(self._on_outcome)
        bridge.search_finished.connect(self._on_finished)

    @staticmethod
    def _button(action: QAction) -> QToolButton:
        button = QToolButton()
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        return button

    # ------------------------------------------------------------------ tabs
    def current(self) -> ResultsTab | None:
        return self.tabs.currentWidget() if self.tabs.count() else None

    def all_tabs(self) -> list[ResultsTab]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def empty_state(self) -> str:
        tab = self.current()
        return tab.empty_state() if tab is not None else self.placeholder.text()

    def close_tab(self, index: int) -> None:
        tab = self.tabs.widget(index)
        if tab is None:
            return
        if tab.search_id is not None and tab.search_id == self.running_id:
            self.stop_search()
        self._tabs_by_id.pop(tab.search_id, None)
        self.tabs.removeTab(index)
        tab.deleteLater()
        if self.tabs.count() == 0:
            self.stack.setCurrentWidget(self.placeholder)
            self._load_filters(None)

    def _on_current_changed(self, _index: int) -> None:
        self._load_filters(self.current())

    # ------------------------------------------------------------------ filters
    @staticmethod
    def _sel(combo: QComboBox) -> str | None:
        return None if combo.currentIndex() <= 0 else combo.currentText()

    def _apply_filters(self, *_) -> None:
        tab = self.current()
        if tab is not None:
            tab.set_filters(self._sel(self.network_combo), self._sel(self.category_combo),
                            self.text_filter.text())
        self._update_count()

    def _load_filters(self, tab: ResultsTab | None) -> None:
        """Show the filter choices of ``tab`` (all cleared when there is no tab)."""
        for combo, known, chosen in (
                (self.network_combo, tab.networks if tab else (), tab.network if tab else None),
                (self.category_combo, tab.categories if tab else (), tab.category if tab else None)):
            combo.blockSignals(True)
            combo.clear(); combo.addItem(ALL); combo.addItems(sorted(known))
            combo.setCurrentText(chosen if chosen in known else ALL)
            combo.blockSignals(False)
        self.text_filter.blockSignals(True)
        self.text_filter.setText(tab.text if tab else "")
        self.text_filter.blockSignals(False)
        self._update_count()

    def _update_count(self) -> None:
        """Results, answered lists and lists in error of the current tab."""
        tab = self.current()
        parts = []
        if tab is not None and tab.model.rowCount():
            n, shown = tab.model.rowCount(), tab.proxy.rowCount()
            total = "1 risultato" if n == 1 else f"{n} risultati"
            parts.append(total if shown == n else f"{shown} di {total}")
        if tab is not None and tab.ok + tab.err:
            parts.append(f"liste {tab.ok}/{max(tab.lists, tab.ok + tab.err)}")
            if tab.err:
                parts.append(f"{tab.err} in errore")
        self.count_label.setText(" · ".join(parts))

    # ------------------------------------------------------------------ columns
    def apply_columns(self, hidden: list[str]) -> None:
        """Hide the results columns named in ``hidden`` in every tab ("File" never)."""
        for tab in self.all_tabs():
            tab.apply_columns(hidden)

    def build_columns_menu(self) -> QMenu:
        menu = QMenu(self)
        hidden = self.bridge.settings.hidden_columns
        for name in RESULT_COLUMNS:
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

    def _columns_context_menu(self, tab: ResultsTab, pos: QPoint) -> None:
        menu = self.build_columns_menu()
        menu.exec(tab.view.horizontalHeader().mapToGlobal(pos))
        menu.deleteLater()

    def _remember_sort(self, section: int, order: Qt.SortOrder) -> None:
        self._sort = (section, order)

    # ------------------------------------------------------------------ search
    def toggle_search(self) -> None:
        if self.running_id is not None:
            self.stop_search()
        else:
            self.start_search()

    def start_search(self, query: str | None = None) -> ResultsTab | None:
        """Open a new tab searching ``query`` (default: the field), stopping a running search."""
        query = (self.search_combo.currentText() if query is None else query).strip()
        if not query:
            return None
        if self.running_id is not None:
            self.stop_search()
        add_history(self.bridge.settings, query)
        self.bridge.save_settings()
        self.search_combo.blockSignals(True)
        self.search_combo.clear()
        self.search_combo.addItems(self.bridge.settings.history)
        self.search_combo.setEditText(query)
        self.search_combo.blockSignals(False)

        tab = ResultsTab(query)
        tab.apply_columns(self.bridge.settings.hidden_columns)
        hdr = tab.view.horizontalHeader()
        hdr.sortIndicatorChanged.connect(self._remember_sort)
        if self._sort is not None:
            hdr.setSortIndicator(*self._sort)
        hdr.customContextMenuRequested.connect(lambda pos, t=tab: self._columns_context_menu(t, pos))
        tab.view.doubleClicked.connect(lambda idx, t=tab: self._download_index(t, idx))
        tab.set_state(searching=True)
        total = self.bridge.list_count()
        sid = self.bridge.start_search(query)
        tab.search_id, tab.lists = sid, total
        self._tabs_by_id[sid] = tab
        self.running_id = self.latest_id = sid
        self.lists_ok, self.lists_seen, self.lists_total = 0, 0, total
        index = self.tabs.addTab(tab, tab_title(query))
        self.tabs.setTabToolTip(index, query)
        self.stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentIndex(index)
        self._set_searching(True)
        self.status_changed.emit()
        return tab

    def stop_search(self) -> None:
        """Stop the running search; its tab keeps what already arrived."""
        if self.running_id is None:
            return
        tab = self._tabs_by_id.get(self.running_id)
        self.running_id = None
        self.bridge.cancel_search()
        if tab is not None:
            tab.set_state(stopped=True)
        self._set_searching(False)

    def _set_searching(self, on: bool) -> None:
        self.search_action.setText("Ferma" if on else "Cerca")
        self.search_action.setIcon(icon("stop" if on else "search"))

    def _on_packs(self, sid: int, packs: list) -> None:
        tab = self._tabs_by_id.get(sid)
        if tab is None:            # unknown or closed tab: dropped
            return
        if tab.add_packs(packs) and tab is self.current():
            self._load_filters(tab)
        elif tab is self.current():
            self._update_count()

    def _on_outcome(self, sid: int, outcome) -> None:
        tab = self._tabs_by_id.get(sid)
        if tab is not None:
            if outcome.ok:
                tab.ok += 1
            else:
                tab.err += 1
            if tab is self.current():
                self._update_count()
        if sid == self.latest_id:
            self.lists_seen += 1
            self.lists_ok += bool(outcome.ok)
            self.status_changed.emit()

    def _on_finished(self, sid: int) -> None:
        tab = self._tabs_by_id.get(sid)
        if tab is not None:
            tab.set_state(finished=True)
        if sid == self.running_id:
            self.running_id = None
            self._set_searching(False)

    def lists_text(self) -> tuple[int, int | None]:
        """(answered, queried) lists of the latest search; queried is None before any."""
        if self.lists_total is None:
            return 0, None
        return self.lists_ok, max(self.lists_total, self.lists_seen)

    # ------------------------------------------------------------------ download
    @staticmethod
    def _pack_of(tab: ResultsTab, proxy_index):
        src = tab.proxy.mapToSource(proxy_index)
        return tab.model.pack_at(src.row()) if src.isValid() else None

    def _download_index(self, tab: ResultsTab, proxy_index) -> None:
        pack = self._pack_of(tab, proxy_index)
        if pack is not None:
            self._queue_packs([pack])

    def download_selected(self) -> None:
        tab = self.current()
        if tab is None:
            return
        packs = [self._pack_of(tab, i) for i in tab.view.selectionModel().selectedRows()]
        self._queue_packs([p for p in packs if p is not None])

    def _queue_packs(self, packs: list) -> None:
        mgr = self.bridge.manager
        if not packs:
            return
        if not self.bridge.settings.ask_each_time:
            for p in packs:
                mgr.add(p)
                self.queued.emit(p.filename)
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
            self.queued.emit(p.filename)

    def refresh_icons(self) -> None:
        self._set_searching(self.running_id is not None)
        self.download_action.setIcon(icon("download"))
        self._search_icon_action.setIcon(icon("search"))
        for tab in self.all_tabs():             # file-type icons: asked at paint
            tab.view.viewport().update()
