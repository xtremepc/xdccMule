"""Results table model and its filter proxy."""
from __future__ import annotations

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt,
)

from xdccmule.core.search import Pack

COLUMNS = ["File", "Dimensione", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"]
RESTRICTED_TIP = "Canale riservato: il bot potrebbe rifiutare la richiesta"
LOCK = "\U0001F512 "


class ResultsModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._packs: list[Pack] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._packs)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        p = self._packs[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            return (p.filename, p.size_text, p.bot, str(p.number),
                    (LOCK if p.restricted else "") + p.channel, p.network, p.category)[col]
        if role == Qt.UserRole:
            if col == 1:
                return p.size_bytes
            if col == 3:
                return p.number
            return None
        if role == Qt.ToolTipRole and col == 4 and p.restricted:
            return RESTRICTED_TIP
        if role == Qt.TextAlignmentRole and col in (1, 3):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def append(self, packs: list[Pack]) -> None:
        if not packs:
            return
        first = len(self._packs)
        self.beginInsertRows(QModelIndex(), first, first + len(packs) - 1)
        self._packs.extend(packs)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._packs = []
        self.endResetModel()

    def pack_at(self, row: int) -> Pack:
        return self._packs[row]


class ResultsFilter(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._network: str | None = None
        self._category: str | None = None
        self._text = ""
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)

    def lessThan(self, left, right) -> bool:
        if left.column() in (1, 3):
            return (left.data(Qt.UserRole) or 0) < (right.data(Qt.UserRole) or 0)
        return super().lessThan(left, right)

    def set_network(self, name: str | None) -> None:
        self.beginFilterChange()
        self._network = name
        self.endFilterChange()

    def set_category(self, name: str | None) -> None:
        self.beginFilterChange()
        self._category = name
        self.endFilterChange()

    def set_text(self, text: str) -> None:
        self.beginFilterChange()
        self._text = text.strip().lower()
        self.endFilterChange()

    def filterAcceptsRow(self, row: int, parent) -> bool:
        p = self.sourceModel().pack_at(row)
        if self._network and p.network != self._network:
            return False
        if self._category and p.category != self._category:
            return False
        return not self._text or self._text in p.filename.lower()
