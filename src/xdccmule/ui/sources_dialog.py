"""Non-modal dialog with the pieces and sources of one download."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QListWidget, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from xdccmule.ui.formatting import format_size
from xdccmule.ui.queue_model import (
    SEGMENT_STATES, failed_source_text, format_speed, source_label,
)

HEADERS = ["Pezzo", "Da", "A", "Fonte", "Canale", "Rete", "Stato", "Velocità", "Ricevuto"]


class SourcesDialog(QDialog):
    def __init__(self, item, parent=None) -> None:
        super().__init__(parent)
        self.item = item
        self.setWindowTitle(f"Fonti — {item.pack.filename}")
        self.setModal(False)
        self.resize(820, 420)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(HEADERS.index("Fonte"), QHeaderView.Stretch)
        header.setStretchLastSection(False)
        self.failed_label = QLabel("Fonti scartate")
        self.failed = QListWidget()
        self.failed.setMaximumHeight(90)
        self.close_btn = QPushButton("Chiudi")
        self.close_btn.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.close_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.failed_label)
        lay.addWidget(self.failed)
        lay.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        it = self.item
        segs = sorted(it.segments, key=lambda s: s.start)
        self.table.setRowCount(len(segs))
        for r, s in enumerate(segs):
            bot, channel, network = source_label(it, s.source) if s.source else ("—", "", "")
            cells = [str(s.index + 1), format_size(s.start), format_size(s.end), bot, channel,
                     network, SEGMENT_STATES.get(s.state, s.state), format_speed(s.speed),
                     format_size(s.received)]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if c in (0, 1, 2, 7, 8):
                    cell.setData(Qt.TextAlignmentRole, int(Qt.AlignRight | Qt.AlignVCenter))
                self.table.setItem(r, c, cell)
        self.failed.clear()
        self.failed.addItems([failed_source_text(it, f) for f in it.failed_sources])
        self.failed_label.setVisible(bool(it.failed_sources))
        self.failed.setVisible(bool(it.failed_sources))
