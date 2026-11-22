"""Converte gli SVG di packaging/icons-src in PNG 32 px e 64 px (@2x) per l'app.

Uso: .venv/bin/python packaging/render_icons.py   (serve QtSvg, solo in sviluppo: l'app non lo usa)
Icone: icons8 flat-color-icons (MIT), vedi src/xdccmule/resources/icons/LICENSE.md
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "packaging" / "icons-src"
OUT = ROOT / "src" / "xdccmule" / "resources" / "icons"


def render(svg: Path, size: int, dest: Path) -> None:
    renderer = QSvgRenderer(str(svg))
    if not renderer.isValid():
        raise SystemExit(f"SVG non valido: {svg}")
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    renderer.render(p)
    p.end()
    img.save(str(dest))


def main() -> None:
    app = QGuiApplication([])
    OUT.mkdir(parents=True, exist_ok=True)
    for svg in sorted(SRC.glob("*.svg")):
        render(svg, 32, OUT / f"{svg.stem}.png")
        render(svg, 64, OUT / f"{svg.stem}@2x.png")
        print(svg.stem)
    del app


if __name__ == "__main__":
    main()
