"""Progress bar split by the pieces of the file (green done, blue incoming, grey missing)."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from xdccmule.core.formatting import piece_spans  # noqa: F401  (re-exported)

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
