"""Progress bar split by the pieces of the file (green done, blue incoming, grey missing)."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from xdccmule.core.downloads import DownloadItem, State

DONE = QColor("#3cb371")
INCOMING = QColor("#3d7eff")
SPANS_ROLE = Qt.UserRole + 1
_DARK_TEXT = QColor("#10131a")
_LIGHT_TEXT = QColor("#ffffff")


def _luminance(c: QColor) -> float:
    def lin(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c.redF()) + 0.7152 * lin(c.greenF()) + 0.0722 * lin(c.blueF())


def text_color_on(fill: QColor) -> QColor:
    """Dark or white text, whichever contrasts more with ``fill``."""
    lf = _luminance(fill)
    def contrast(c: QColor) -> float:
        lc = _luminance(c)
        return (max(lf, lc) + 0.05) / (min(lf, lc) + 0.05)
    return max((_DARK_TEXT, _LIGHT_TEXT), key=contrast)


def piece_spans(item: DownloadItem) -> list[tuple[float, float, str]]:
    """Fractions (start, end, state) in file order, adjacent equal states merged.
    State is ``done``, ``incoming`` (received, not yet complete) or ``missing``."""
    total = item.total
    if total <= 0:
        return []
    pieces: list[tuple[int, int, str]] = []
    if not item.segments:
        got = total if item.state == State.DONE else max(0, min(item.received, total))
        pieces.append((0, got, "done" if item.state == State.DONE else "incoming"))
        pieces.append((got, total, "missing"))
    else:
        for s in item.segments:
            start, end = max(0, s.start), min(s.end, total)
            if end <= start:
                continue
            finished = s.state in ("done", "verified")
            got = end - start if finished else min(max(s.received, 0), end - start)
            pieces.append((start, start + got, "done" if finished else "incoming"))
            pieces.append((start + got, end, "missing"))
    pieces = sorted((p for p in pieces if p[1] > p[0]), key=lambda p: (p[0], p[1]))
    # lay the pieces on a cursor: a received range wins over an overlapping missing one
    out: list[list] = []
    pos = 0
    for start, end, state in pieces:
        if state == "missing":
            start = max(start, pos)
            if end <= start:
                continue
        elif start < pos:                      # overlap with a piece already placed
            start = pos
            if end <= start:
                continue
        if start > pos:                        # gap nobody covers
            _push(out, pos, start, "missing")
        _push(out, start, end, state)
        pos = max(pos, end)
    if pos < total:
        _push(out, pos, total, "missing")
    return [(a / total, b / total, st) for a, b, st in out]


def _push(out: list[list], start: int, end: int, state: str) -> None:
    if out and out[-1][2] == state and out[-1][1] == start:
        out[-1][1] = end
    else:
        out.append([start, end, state])


class PiecesDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index) -> None:
        rect = option.rect.adjusted(2, 2, -2, -2)
        pal = option.palette
        spans = index.data(SPANS_ROLE) or []
        painter.save()
        painter.setPen(Qt.NoPen)
        if option.state & QStyle.State_Selected:
            # the selection colour equals the "incoming" blue: seat the bar on a neutral frame
            painter.setBrush(pal.color(QPalette.Base))
            painter.drawRect(option.rect)
            rect = option.rect.adjusted(3, 3, -3, -3)
        painter.setBrush(pal.color(QPalette.Mid))
        painter.drawRect(rect)
        pieces: list[tuple[QRect, str]] = []
        for a, b, state in spans:
            x0 = rect.left() + round(rect.width() * a)
            x1 = rect.left() + round(rect.width() * b)
            r = QRect(x0, rect.top(), max(x1 - x0, 0), rect.height())
            pieces.append((r, state))
            if state != "missing" and r.width() > 0:
                painter.setBrush(DONE if state == "done" else INCOMING)
                painter.drawRect(r)
        painter.restore()
        text = index.data(Qt.DisplayRole)
        if not text:
            return
        if not pieces:                           # no known size: just the label
            painter.save()
            painter.setPen(pal.color(QPalette.Text))
            painter.drawText(rect, Qt.AlignCenter, text)
            painter.restore()
            return
        painter.save()
        painter.setClipRect(rect)
        for r, state in pieces:                  # readable text per fill, palette text over grey
            if r.width() <= 0:
                continue
            painter.save()
            painter.setClipRect(r)
            painter.setPen(pal.color(QPalette.Text) if state == "missing"
                           else text_color_on(DONE if state == "done" else INCOMING))
            painter.drawText(rect, Qt.AlignCenter, text)
            painter.restore()
        painter.restore()
