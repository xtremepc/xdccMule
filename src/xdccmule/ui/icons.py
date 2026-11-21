"""Simple monochrome glyphs drawn with QPainter, tinted with the palette text colour."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication

NAMES = ("search", "stop", "download", "settings", "archive", "log", "folder")
_SIZE = 64


def _draw(name: str, p: QPainter, color: QColor) -> None:
    pen = QPen(color, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if name == "search":
        p.drawEllipse(QRectF(10, 10, 32, 32))
        p.drawLine(QPointF(36, 36), QPointF(54, 54))
    elif name == "stop":
        p.setBrush(color)
        p.drawRoundedRect(QRectF(14, 14, 36, 36), 6, 6)
    elif name == "download":
        p.drawLine(QPointF(32, 8), QPointF(32, 40))
        p.drawLine(QPointF(18, 28), QPointF(32, 42))
        p.drawLine(QPointF(46, 28), QPointF(32, 42))
        p.drawLine(QPointF(12, 54), QPointF(52, 54))
    elif name == "settings":
        p.drawEllipse(QRectF(20, 20, 24, 24))
        for k in range(8):
            p.save()
            p.translate(32, 32)
            p.rotate(k * 45)
            p.drawLine(QPointF(0, -16), QPointF(0, -26))
            p.restore()
    elif name == "archive":
        p.drawRoundedRect(QRectF(8, 12, 48, 12), 3, 3)
        p.drawRect(QRectF(12, 24, 40, 28))
        p.drawLine(QPointF(26, 34), QPointF(38, 34))
    elif name == "log":
        for y in (16, 30, 44):
            p.drawLine(QPointF(14, y), QPointF(50, y))
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(8, 18); path.lineTo(26, 18); path.lineTo(32, 25)
        path.lineTo(56, 25); path.lineTo(56, 50); path.lineTo(8, 50); path.closeSubpath()
        p.drawPath(path)


def _pixmap(name: str, color: QColor) -> QPixmap:
    pm = QPixmap(_SIZE, _SIZE)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    _draw(name, p, color)
    p.end()
    return pm


def icon(name: str) -> QIcon:
    """Icon for ``name`` tinted for the current palette (call again after a theme change)."""
    if name not in NAMES:
        raise KeyError(name)
    pal = QApplication.palette()
    out = QIcon()
    out.addPixmap(_pixmap(name, pal.color(QPalette.Active, QPalette.ButtonText)), QIcon.Normal)
    out.addPixmap(_pixmap(name, pal.color(QPalette.Disabled, QPalette.ButtonText)), QIcon.Disabled)
    return out
