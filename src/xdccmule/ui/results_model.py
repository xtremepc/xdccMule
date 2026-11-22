"""Results table model and its filter proxy."""
from __future__ import annotations

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt,
)

from xdccmule.core.search import Pack
from xdccmule.ui.filetypes import file_kind
from xdccmule.ui.formatting import format_size
from xdccmule.ui.icons import icon_for_kind

COLUMNS = ["File", "Dimensione", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"]
RESTRICTED_TIP = "Canale riservato: il bot potrebbe rifiutare la richiesta"
LOCK = "\U0001F512 "


class ResultsModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._packs: list[Pack] = []
        self._sort: tuple[int, Qt.SortOrder] | None = None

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
            size = format_size(p.size_bytes) if p.size_bytes else p.size_text
            return (p.filename, size, p.bot, str(p.number),
                    (LOCK if p.restricted else "") + p.channel, p.network, p.category)[col]
        if role == Qt.DecorationRole and col == 0:
            return icon_for_kind(file_kind(p.filename))
        if role == Qt.UserRole:      # sort key: numeric for size/number, text otherwise
            if col == 1:
                return p.size_bytes
            if col == 3:
                return p.number
            return self.data(index, Qt.DisplayRole)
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
        if self._sort is not None:
            self.sort(*self._sort)

    _KEYS = (lambda p: p.filename.lower(), lambda p: p.size_bytes, lambda p: p.bot.lower(),
             lambda p: p.number, lambda p: p.channel.lower(), lambda p: p.network.lower(),
             lambda p: p.category.lower())

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        """Sort the packs themselves with a native key (a Python lessThan is far too slow)."""
        if not 0 <= column < len(COLUMNS):
            self._sort = None
            return
        self._sort = (column, order)
        self.layoutAboutToBeChanged.emit()
        old = self._packs
        order_idx = sorted(range(len(old)), key=lambda i: self._KEYS[column](old[i]),
                           reverse=order == Qt.DescendingOrder)
        new_row = [0] * len(old)
        for new_pos, old_pos in enumerate(order_idx):
            new_row[old_pos] = new_pos
        self._packs = [old[i] for i in order_idx]
        for idx in self.persistentIndexList():      # selection follows its pack
            self.changePersistentIndex(idx, self.index(new_row[idx.row()], idx.column()))
        self.layoutChanged.emit()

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
        self.setSortCaseSensitivity(Qt.CaseInsensitive)
        self.setSortRole(Qt.UserRole)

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
