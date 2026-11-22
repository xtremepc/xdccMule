"""Results table model and its filter proxy."""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt,
)

from xdccmule.core.search import Pack
from xdccmule.core.names import norm_name
from xdccmule.core.sources import group_of
from xdccmule.ui.filetypes import file_kind
from xdccmule.ui.formatting import format_size
from xdccmule.ui.icons import icon, icon_for_kind

COLUMNS = ["File", "Dimensione", "Fonti", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"]
RESTRICTED_TIP = "Canale riservato: il bot potrebbe rifiutare la richiesta"
LOCK = "\U0001F512 "
SOURCES_COL = 2
BOT_COL, NUMBER_COL = 3, 4


def sources_tip(bots: int, groups: int) -> str:
    return f"Disponibile da {bots} bot in {groups} gruppi: download più veloce da più fonti"


class ResultsModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._packs: list[Pack] = []
        self._sort: tuple[int, Qt.SortOrder] | None = None
        # Same-file index: key (norm_name, size_text) -> bots / groups offering it, and
        # the rows holding it (rows follow every sort; _keys runs parallel to _packs).
        self._keys: list[tuple[str, str]] = []
        self._bots: dict[tuple[str, str], set] = {}
        self._groups: dict[tuple[str, str], set] = {}
        self._rows: dict[tuple[str, str], list[int]] = {}
        self._bold = QFont()
        self._bold.setBold(True)

    def _counts(self, row: int) -> tuple[int, int]:
        k = self._keys[row]
        return len(self._bots[k]), len(self._groups[k])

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
            if col == SOURCES_COL:
                n, g = self._counts(index.row())
                return str(n) if n < 2 and g < 2 else f"{n} ({g} {'gruppo' if g == 1 else 'gruppi'})"
            return (p.filename, size, "", p.bot, str(p.number),
                    (LOCK if p.restricted else "") + p.channel, p.network, p.category)[col]
        if role == Qt.DecorationRole and col == 0:
            return icon_for_kind(file_kind(p.filename))
        if role == Qt.DecorationRole and col == SOURCES_COL:
            return icon("download") if self._counts(index.row())[1] >= 2 else None
        if role == Qt.FontRole and col == 0:
            return self._bold if self._counts(index.row())[1] >= 2 else None
        if role == Qt.ToolTipRole and col == SOURCES_COL:
            n, g = self._counts(index.row())
            return sources_tip(n, g) if g >= 2 else None
        if role == Qt.UserRole:      # sort key: numeric for size/number, text otherwise
            if col == 1:
                return p.size_bytes
            if col == SOURCES_COL:
                n, g = self._counts(index.row())
                return g * 1_000_000 + n
            if col == NUMBER_COL:
                return p.number
            return self.data(index, Qt.DisplayRole)
        if role == Qt.ToolTipRole and col == 5 and p.restricted:
            return RESTRICTED_TIP
        if role == Qt.TextAlignmentRole and col in (1, NUMBER_COL):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def append(self, packs: list[Pack]) -> None:
        if not packs:
            return
        first = len(self._packs)
        self.beginInsertRows(QModelIndex(), first, first + len(packs) - 1)
        self._packs.extend(packs)
        changed: set[tuple[str, str]] = set()
        for i, p in enumerate(packs, first):
            k = (norm_name(p.filename), p.size_text)
            self._keys.append(k)
            bots = self._bots.setdefault(k, set())
            groups = self._groups.setdefault(k, set())
            nb, ng = len(bots), len(groups)
            bots.add((p.network, p.bot))
            groups.add(group_of(p))
            rows = self._rows.setdefault(k, [])
            if len(bots) != nb or len(groups) != ng:
                changed.add(k)
            rows.append(i)
        self.endInsertRows()
        for k in changed:      # earlier rows of a key whose counts just grew
            for r in self._rows[k]:
                if r < first:
                    self.dataChanged.emit(self.index(r, 0), self.index(r, SOURCES_COL))
        if self._sort is not None:
            self.sort(*self._sort)

    _KEYS = (lambda p: p.filename.lower(), lambda p: p.size_bytes, None, lambda p: p.bot.lower(),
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
        if column == SOURCES_COL:
            def key(i):
                n, g = self._counts(i)
                return (g, n)
        else:
            fn = self._KEYS[column]
            def key(i):
                return fn(old[i])
        order_idx = sorted(range(len(old)), key=key, reverse=order == Qt.DescendingOrder)
        new_row = [0] * len(old)
        for new_pos, old_pos in enumerate(order_idx):
            new_row[old_pos] = new_pos
        self._packs = [old[i] for i in order_idx]
        self._keys = [self._keys[i] for i in order_idx]
        self._rows = {}
        for r, k in enumerate(self._keys):
            self._rows.setdefault(k, []).append(r)
        for idx in self.persistentIndexList():      # selection follows its pack
            self.changePersistentIndex(idx, self.index(new_row[idx.row()], idx.column()))
        self.layoutChanged.emit()

    def clear(self) -> None:
        self.beginResetModel()
        self._packs = []
        self._keys = []
        self._bots, self._groups, self._rows = {}, {}, {}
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
