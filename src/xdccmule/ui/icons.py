"""Colourful icons (icons8 flat-color-icons, MIT) loaded from pre-rendered PNGs.

Each icon has a 32 px file and a 64 px ``@2x`` file in ``resources/icons``. They are coloured, so
they are not re-tinted on a theme change. A name without a PNG falls back to a glyph drawn with
QPainter and tinted with the palette text colour."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication

NAMES = ("search", "stop", "download", "settings", "archive", "log", "folder", "news", "refresh")
KINDS = ("video", "audio", "archive", "document", "program", "other")
_SIZE = 64
_DIR = Path(__file__).resolve().parent.parent / "resources" / "icons"
# Name used by the UI (or file kind) -> icons8 file name.
FILES = {
    "news": "news", "search": "search", "download": "download", "archive": "database",
    "log": "todo_list", "settings": "settings", "stop": "cancel", "refresh": "refresh",
    "folder": "opened_folder",
    "video": "video_file", "audio": "audio_file", "archive_kind": "package",
    "document": "document", "program": "command_line", "other": "file",
}


def _draw(name: str, p: QPainter, color: QColor) -> None:
    pen = QPen(color, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if name == "search":
        p.drawEllipse(QRectF(10, 10, 32, 32))
        p.drawLine(QPointF(36, 36), QPointF(54, 54))
    elif name == "stop":                      # ring with a solid square: not a checkbox
        p.drawEllipse(QRectF(6, 6, 52, 52))
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(21, 21, 22, 22), 3, 3)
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
    elif name == "news":                      # folded newspaper: headline block and lines
        p.drawRoundedRect(QRectF(8, 10, 48, 44), 4, 4)
        p.setBrush(color)
        p.drawRect(QRectF(16, 18, 14, 12))
        p.setBrush(Qt.NoBrush)
        for x1, y in ((36, 20), (36, 28), (16, 38), (16, 46)):
            p.drawLine(QPointF(x1, y), QPointF(48, y))


def _draw_kind(kind: str, p: QPainter, color: QColor) -> None:
    pen = QPen(color, 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if kind == "video":                       # film strip: frame with sprocket holes
        p.drawRoundedRect(QRectF(10, 12, 44, 40), 5, 5)
        p.drawLine(QPointF(22, 12), QPointF(22, 52))
        p.drawLine(QPointF(42, 12), QPointF(42, 52))
        for y in (22, 32, 42):
            p.drawPoint(QPointF(16, y)); p.drawPoint(QPointF(48, y))
    elif kind == "audio":                     # beamed note
        p.drawLine(QPointF(24, 44), QPointF(24, 14))
        p.drawLine(QPointF(24, 14), QPointF(46, 10))
        p.drawLine(QPointF(46, 10), QPointF(46, 40))
        p.setBrush(color)
        p.drawEllipse(QRectF(14, 40, 12, 10))
        p.drawEllipse(QRectF(36, 36, 12, 10))
    elif kind == "archive":                   # box with a zip line
        p.drawRect(QRectF(12, 8, 40, 48))
        p.drawLine(QPointF(32, 8), QPointF(32, 30))
        for y in (14, 22):
            p.drawLine(QPointF(28, y), QPointF(36, y))
        p.drawRoundedRect(QRectF(26, 30, 12, 12), 3, 3)
    elif kind == "document":                  # page with text lines
        path = QPainterPath()
        path.moveTo(14, 8); path.lineTo(38, 8); path.lineTo(50, 20)
        path.lineTo(50, 56); path.lineTo(14, 56); path.closeSubpath()
        p.drawPath(path)
        for y in (30, 40, 48):
            p.drawLine(QPointF(22, y), QPointF(42, y))
    elif kind == "program":                   # gear
        p.drawEllipse(QRectF(22, 22, 20, 20))
        for k in range(8):
            p.save()
            p.translate(32, 32)
            p.rotate(k * 45)
            p.drawLine(QPointF(0, -14), QPointF(0, -24))
            p.restore()
    else:                                     # generic file: folded-corner sheet
        path = QPainterPath()
        path.moveTo(14, 8); path.lineTo(38, 8); path.lineTo(50, 20)
        path.lineTo(50, 56); path.lineTo(14, 56); path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(38, 8), QPointF(38, 20)); p.drawLine(QPointF(38, 20), QPointF(50, 20))


def _pixmap(name: str, color: QColor) -> QPixmap:
    pm = QPixmap(_SIZE, _SIZE)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    (_draw_kind if name in KINDS else _draw)(name, p, color)
    p.end()
    return pm


_cache: dict[str, QIcon] = {}


def _png_icon(file: str) -> QIcon | None:
    """QIcon from ``<file>.png`` and ``<file>@2x.png``; None if the files are missing."""
    base = _DIR / f"{file}.png"
    if not base.is_file():
        return None
    out = QIcon()
    out.addFile(str(base))
    big = _DIR / f"{file}@2x.png"
    if big.is_file():
        out.addFile(str(big))
    return None if out.isNull() else out


def _coloured(key: str, file: str | None) -> QIcon | None:
    out = _cache.get(key)
    if out is None and file:
        out = _png_icon(file)
        if out is not None:
            _cache[key] = out
    return out


def icon(name: str) -> QIcon:
    """Icon for ``name``: the coloured PNG, or a drawn glyph tinted for the palette."""
    if name not in NAMES:
        raise KeyError(name)
    ready = _coloured("n:" + name, FILES.get(name))
    if ready is not None:
        return ready
    pal = QApplication.palette()
    out = QIcon()
    out.addPixmap(_pixmap(name, pal.color(QPalette.Active, QPalette.ButtonText)), QIcon.Normal)
    out.addPixmap(_pixmap(name, pal.color(QPalette.Disabled, QPalette.ButtonText)), QIcon.Disabled)
    return out


_kind_cache: dict[tuple[str, str], QIcon] = {}


def icon_for_kind(kind: str) -> QIcon:
    """File-type icon (kind from ``filetypes.file_kind``): coloured PNG, else a drawn glyph
    tinted for the palette (cached per colour: the model asks for it on every repaint)."""
    if kind not in KINDS:
        kind = "other"
    ready = _coloured("k:" + kind, FILES["archive_kind" if kind == "archive" else kind])
    if ready is not None:
        return ready
    color = QApplication.palette().color(QPalette.Active, QPalette.Text)
    key = (kind, color.name())
    out = _kind_cache.get(key)
    if out is None:
        if len(_kind_cache) > 32:
            _kind_cache.clear()
        out = QIcon(_pixmap(kind, color))
        _kind_cache[key] = out
    return out
