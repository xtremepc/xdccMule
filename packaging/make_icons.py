"""Genera le icone di xdccMule (icon.png 1024, icon.icns via iconutil, icon.ico).

Uso: .venv/bin/python packaging/make_icons.py   (l'.icns richiede macOS/iconutil)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen)

RES = Path(__file__).resolve().parent.parent / "src" / "xdccmule" / "resources"


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    m = size * 0.06
    rect = QRectF(m, m, size - 2 * m, size - 2 * m)
    grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
    grad.setColorAt(0, QColor("#2f6fb3"))
    grad.setColorAt(1, QColor("#1b3f6b"))
    p.setBrush(QBrush(grad))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(rect, size * 0.2, size * 0.2)
    # freccia verso il basso
    cx, s = size / 2, size
    pen = QPen(QColor("white"), s * 0.075, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.drawLine(QPointF(cx, s * 0.20), QPointF(cx, s * 0.52))
    path = QPainterPath()
    path.moveTo(cx - s * 0.13, s * 0.40)
    path.lineTo(cx, s * 0.54)
    path.lineTo(cx + s * 0.13, s * 0.40)
    p.drawPath(path)
    # monogramma
    p.setPen(QColor("white"))
    f = QFont("Helvetica Neue")
    f.setBold(True)
    f.setPixelSize(max(1, int(s * 0.25)))
    p.setFont(f)
    p.drawText(QRectF(0, s * 0.60, s, s * 0.25), Qt.AlignCenter, "xM")
    p.end()
    return img


def write_ico(path: Path, sizes=(16, 32, 48, 64, 128, 256)) -> None:
    pngs = []
    for sz in sizes:
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        draw(1024).scaled(sz, sz, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).save(buf, "PNG")
        pngs.append((sz, bytes(ba)))
    out = bytearray((0).to_bytes(2, "little") + (1).to_bytes(2, "little")
                    + len(pngs).to_bytes(2, "little"))
    offset = 6 + 16 * len(pngs)
    for sz, data in pngs:
        out += bytes([sz % 256, sz % 256, 0, 0]) + (1).to_bytes(2, "little") \
            + (32).to_bytes(2, "little") + len(data).to_bytes(4, "little") \
            + offset.to_bytes(4, "little")
        offset += len(data)
    for _, data in pngs:
        out += data
    path.write_bytes(bytes(out))


def main() -> None:
    QGuiApplication(sys.argv)
    RES.mkdir(parents=True, exist_ok=True)
    master = draw(1024)
    master.save(str(RES / "icon.png"))
    write_ico(RES / "icon.ico")
    if sys.platform == "darwin":
        with tempfile.TemporaryDirectory() as tmp:
            iconset = Path(tmp) / "icon.iconset"
            iconset.mkdir()
            for base in (16, 32, 128, 256, 512):
                for scale in (1, 2):
                    name = f"icon_{base}x{base}{'@2x' if scale == 2 else ''}.png"
                    master.scaled(base * scale, base * scale, Qt.IgnoreAspectRatio,
                                  Qt.SmoothTransformation).save(str(iconset / name))
            subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(RES / "icon.icns")],
                           check=True)
    print("icone scritte in", RES)


if __name__ == "__main__":
    main()
