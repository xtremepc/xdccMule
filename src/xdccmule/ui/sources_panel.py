"""Panel under the queue with the pieces and sources of the selected download."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QListWidget, QStackedLayout, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from xdccmule.ui.formatting import format_size
from xdccmule.ui.queue_model import (
    SEGMENT_STATES, failed_source_text, format_speed, source_label,
)

HEADERS = ["Pezzo", "Da", "A", "Fonte", "Canale", "Rete", "Stato", "Velocità", "Ricevuto"]
EMPTY_TEXT = "Seleziona un download per vederne le fonti"


class SourcesPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("sourcesPanel")
        self.item = None
        self.empty_label = QLabel(EMPTY_TEXT)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setForegroundRole(QPalette.PlaceholderText)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        for c, w in enumerate((50, 80, 80, 160, 110, 90, 100, 90, 90)):
            self.table.setColumnWidth(c, w)
        header.setSectionResizeMode(HEADERS.index("Fonte"), QHeaderView.Stretch)
        header.setMinimumSectionSize(40)
        header.setStretchLastSection(False)
        self.setMinimumHeight(120)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setContentsMargins(6, 6, 6, 6)
        self.failed_label = QLabel("Fonti scartate")
        self.failed = QListWidget()
        self.failed.setMaximumHeight(60)
        self.details = QWidget()
        dlay = QVBoxLayout(self.details)
        dlay.setContentsMargins(0, 0, 0, 0)
        dlay.addWidget(self.hint)
        dlay.addWidget(self.table, 1)
        dlay.addWidget(self.failed_label)
        dlay.addWidget(self.failed)
        lay = QStackedLayout(self)
        lay.addWidget(self.empty_label)
        lay.addWidget(self.details)
        self._stack = lay
        self.setFocusProxy(self.table)
        self.show_item(None)

    def show_item(self, item) -> None:
        """Show ``item`` (None: the empty state)."""
        self.item = item
        self.refresh()

    def update_item(self, item) -> None:
        """Fresh state of an item: shown only if it is the one on display."""
        if self.item is not None and item.id == self.item.id:
            self.item = item
            self.refresh()

    def refresh(self) -> None:
        it = self.item
        self._stack.setCurrentWidget(self.empty_label if it is None else self.details)
        if it is None:
            self.table.setRowCount(0)
            self.failed.clear()
            return
        p = it.pack
        where = f"{p.bot} su {p.channel} ({p.network})" if p.channel else f"{p.bot} su {p.network}"
        self.hint.setText(f"Scaricato da una sola fonte: {where}")
        self.hint.setVisible(not it.segments)
        self.table.setVisible(bool(it.segments))
        segs = sorted(it.segments, key=lambda s: s.start)
        self.table.setRowCount(len(segs))
        for r, s in enumerate(segs):
            bot, channel, network = source_label(it, s.source) if s.source else ("—", "", "")
            cells = [str(s.index + 1), format_size(s.start), format_size(s.end), bot, channel,
                     network, SEGMENT_STATES.get(s.state, s.state), format_speed(s.speed),
                     format_size(s.received)]
            for c, text in enumerate(cells):
                cell = self.table.item(r, c)
                if cell is None:
                    cell = QTableWidgetItem(text)
                    if c in (0, 1, 2, 7, 8):
                        cell.setData(Qt.TextAlignmentRole, int(Qt.AlignRight | Qt.AlignVCenter))
                    self.table.setItem(r, c, cell)
                elif cell.text() != text:
                    cell.setText(text)
        self.failed.clear()
        self.failed.addItems([failed_source_text(it, f) for f in it.failed_sources])
        self.failed_label.setVisible(bool(it.failed_sources))
        self.failed.setVisible(bool(it.failed_sources))
