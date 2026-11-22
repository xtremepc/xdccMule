"""Download page: the queue on top, the sources panel of the selected download below."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QMenu, QSplitter, QTableView, QVBoxLayout, QWidget,
)

from xdccmule.core.downloads import State
from xdccmule.core.formatting import ACTIVE  # noqa: F401  (the main window imports it here)
from xdccmule.core.uploads import copy_pending
from xdccmule.ui.icons import icon
from xdccmule.ui.pieces_delegate import PiecesDelegate
from xdccmule.ui.queue_model import QueueModel
from xdccmule.ui.sources_panel import SourcesPanel
from xdccmule.ui.theme import style_table

# same "active" as the status bar: a pack in the bot's queue is already being worked on
_STOPPABLE = {State.WAITING, State.CONNECTING, State.REQUESTED, State.BOT_QUEUE, State.DOWNLOADING,
              State.UPLOADING}


class DownloadPage(QWidget):
    def __init__(self, bridge, parent=None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self.queue_model = QueueModel(self)
        self.queue_view = QTableView()
        self.queue_view.setModel(self.queue_model)
        self.queue_view.setItemDelegateForColumn(2, PiecesDelegate(self.queue_view))
        self.queue_view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.queue_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        style_table(self.queue_view)
        qh = self.queue_view.horizontalHeader()
        qh.setSectionResizeMode(QHeaderView.Interactive)
        qh.setSectionResizeMode(0, QHeaderView.Stretch)
        qh.setStretchLastSection(False)
        widths = {2: 150, 5: 220, 6: 110}
        for col in range(1, self.queue_model.columnCount()):      # never cut a header
            self.queue_view.setColumnWidth(col, max(widths.get(col, 0), qh.sectionSizeHint(col)))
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
        self.queue_split = QSplitter(Qt.Vertical)      # queue 60% + sources 40%
        self.queue_split.addWidget(self.queue_panel)
        self.queue_split.addWidget(self.sources_panel)
        self.queue_split.setStretchFactor(0, 3)
        self.queue_split.setStretchFactor(1, 2)
        self.queue_split.setSizes([600, 400])
        self.queue_split.setCollapsible(1, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 0, 6, 0)
        lay.addWidget(self.queue_split)

        self.queue_view.selectionModel().selectionChanged.connect(self._sync_sources_panel)
        self.queue_model.rowsRemoved.connect(self._sync_sources_panel)
        for it in bridge.manager.items():
            self.queue_model.upsert(it)
        bridge.item_changed.connect(self._on_item_changed)
        self._update_queue_title()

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
        active = sum(s in ACTIVE for s in states)
        queued = sum(s == State.WAITING for s in states)
        done = sum(s == State.DONE for s in states)
        self.queue_title.setText(
            f"Download — {active} {'attivo' if active == 1 else 'attivi'} · {queued} in coda · "
            f"{done} {'completato' if done == 1 else 'completati'}")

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
        add("Rimuovi ed elimina file parziale",
            lambda i: i.state != State.DONE and not copy_pending(i),
            lambda i: self._remove(i, True))
        menu.addSeparator()
        add("Apri file", lambda i: i.state == State.DONE and i.final_file
            and Path(i.final_file).exists(), lambda i: self._open(Path(i.final_file)))
        add("Apri cartella", lambda i: True,
            lambda i: self._open(self._folder_of(i))).setIcon(icon("folder"))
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
