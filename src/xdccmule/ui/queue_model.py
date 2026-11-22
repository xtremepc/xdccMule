"""Download queue table model and number formatting."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from xdccmule.core.downloads import DownloadItem, State
from xdccmule.ui.filetypes import file_kind
from xdccmule.ui.formatting import format_size
from xdccmule.ui.icons import icon_for_kind
from xdccmule.ui.pieces_delegate import SPANS_ROLE, piece_spans

COLUMNS = ["File", "Dimensione", "Avanzamento", "Velocità", "Tempo mancante", "Stato", "Fonti"]
UNKNOWN = "—"


def format_speed(bps: float) -> str:
    return UNKNOWN if bps <= 0 else f"{format_size(bps)}/s"


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return UNKNOWN
    s = int(round(seconds))
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60:02d} min"
    if s >= 60:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s} s"


def percent(it: DownloadItem) -> int:
    if it.state == State.DONE:
        return 100
    if it.total <= 0:
        return 0
    return max(0, min(100, int(it.received * 100 / it.total)))


def state_text(it: DownloadItem) -> str:
    if it.state == State.BOT_QUEUE and it.queue_position is not None:
        return f"{it.state.value} (posizione {it.queue_position})"
    if it.state == State.ERROR:
        return f"errore: {it.error}" if it.error else it.state.value
    if it.state == State.WAITING and it.error:          # automatic retry pending
        return f"{it.state.value}: {it.error}"
    return it.state.value


SEGMENT_STATES = {"pending": "in attesa", "active": "in corso", "done": "completato",
                  "verified": "verificato", "failed": "fallito"}


def source_label(it: DownloadItem, key: str) -> tuple[str, str, str]:
    """(bot, channel, network) of a source key, or (key, "", "") when it is unknown."""
    for p in [it.pack, *it.sources]:
        if f"{p.network}/{p.bot}/#{p.number}" == key:
            return p.bot, p.channel, p.network
    return key, "", ""


def failed_source_text(it: DownloadItem, entry: str) -> str:
    """ "network/bot/#n: reason" → "bot su network (#n): reason" (as is when unreadable)."""
    key, sep, reason = entry.partition(": ")
    parts = key.rsplit("/", 2)
    if not sep or len(parts) != 3 or not parts[2].startswith("#"):
        return entry
    bot, _, network = source_label(it, key)
    if not network:                       # a source no longer listed: read the key
        network, bot = parts[0], parts[1]
    return f"{bot} su {network} ({parts[2]}): {reason}"


def segment_line(it: DownloadItem, seg) -> str:
    bot, channel, network = source_label(it, seg.source) if seg.source else ("—", "", "")
    where = f"{bot} su {channel} ({network})" if channel else bot
    return (f"{format_size(seg.start)}–{format_size(seg.end)} · {where} · "
            f"{SEGMENT_STATES.get(seg.state, seg.state)} · {format_speed(seg.speed)}")


def sources_count(it: DownloadItem) -> tuple[int, int]:
    """(distinct sources with a piece assigned or written, pieces being received)."""
    if not it.segments:
        return 1, 0
    keys = {f"{it.pack.network}/{it.pack.bot}/#{it.pack.number}"}
    for s in it.segments:
        if s.source:
            keys.add(s.source)
        keys.update(k for k, _ in s.writers)
    return len(keys), sum(s.state == "active" for s in it.segments)


def sources_text(it: DownloadItem) -> str:
    if not it.segments:
        return "1"
    n, a = sources_count(it)
    return f"{n} ({a} {'attiva' if a == 1 else 'attive'})"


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
                size = it.total or it.pack.size_bytes
                return format_size(size) if size > 0 else (it.pack.size_text or UNKNOWN)
            if col == 2:
                return f"{percent(it)}%"
            if col == 3:
                return format_speed(it.speed) if it.state == State.DOWNLOADING else UNKNOWN
            if col == 4:
                eta = None
                if it.state == State.DOWNLOADING and it.speed > 0 and it.total > 0:
                    eta = (it.total - it.received) / it.speed
                return format_eta(eta)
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
