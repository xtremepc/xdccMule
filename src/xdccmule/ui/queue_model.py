"""Download queue table model and number formatting."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from xdccmule.core.downloads import DownloadItem
# the texts live in core.formatting (shared with the web version); re-exported here
from xdccmule.core.formatting import (  # noqa: F401
    SEGMENT_STATES, UNKNOWN, eta_text, failed_source_text, file_kind, format_eta,
    format_size, format_speed, percent, segment_line, size_text, source_label,
    sources_count, sources_text, speed_text, state_text,
)
from xdccmule.ui.icons import icon_for_kind
from xdccmule.ui.pieces_delegate import SPANS_ROLE, piece_spans

COLUMNS = ["File", "Dimensione", "Avanzamento", "Velocità", "Tempo mancante", "Stato", "Fonti"]


class QueueModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[DownloadItem] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        return None

    def item_at(self, row: int) -> DownloadItem:
        return self._items[row]

    def _row_of(self, id: str) -> int:
        for i, it in enumerate(self._items):
            if it.id == id:
                return i
        return -1

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return it.pack.filename
            if col == 1:
                return size_text(it)
            if col == 2:
                return f"{percent(it)}%"
            if col == 3:
                return speed_text(it)
            if col == 4:
                return eta_text(it)
            if col == 6:
                return sources_text(it)
            return state_text(it)
        if role == Qt.DecorationRole and col == 0:
            return icon_for_kind(file_kind(it.pack.filename))
        if role == SPANS_ROLE and col == 2:
            return piece_spans(it)
        if role == Qt.ToolTipRole and it.segments:
            return "\n".join(segment_line(it, s) for s in it.segments)
        if role == Qt.UserRole and col == 2:
            return percent(it)
        if role == Qt.TextAlignmentRole and col in (1, 3, 4):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def upsert(self, item: DownloadItem) -> None:
        row = self._row_of(item.id)
        if row < 0:
            n = len(self._items)
            self.beginInsertRows(QModelIndex(), n, n)
            self._items.append(item)
            self.endInsertRows()
            return
        self._items[row] = item
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def remove(self, id: str) -> None:
        row = self._row_of(id)
        if row < 0:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        del self._items[row]
        self.endRemoveRows()
