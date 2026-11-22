"""Light / dark / system theme for the whole application."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = "#3d7eff"
_original: tuple[str, QPalette] | None = None


def _palette(dark: bool) -> QPalette:
    c = {
        "window": "#1e1f22" if dark else "#f2f3f5",
        "base": "#2b2d31" if dark else "#ffffff",
        "alt": "#313338" if dark else "#f6f7f9",
        "text": "#e6e6e6" if dark else "#1f2328",
        "muted": "#9a9da4" if dark else "#6b7078",
        "button": "#383a40" if dark else "#e6e8eb",
        "mid": "#44464d" if dark else "#c9ccd1",
    }
    p = QPalette()
    roles = {
        QPalette.Window: c["window"], QPalette.WindowText: c["text"],
        QPalette.Base: c["base"], QPalette.AlternateBase: c["alt"],
        QPalette.Text: c["text"], QPalette.Button: c["button"],
        QPalette.ButtonText: c["text"], QPalette.ToolTipBase: c["base"],
        QPalette.ToolTipText: c["text"], QPalette.PlaceholderText: c["muted"],
        QPalette.Highlight: ACCENT, QPalette.HighlightedText: "#ffffff",
        QPalette.Link: ACCENT, QPalette.Mid: c["mid"], QPalette.Midlight: c["mid"],
        QPalette.Dark: c["mid"], QPalette.Light: c["base"], QPalette.BrightText: "#ffffff",
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(c["muted"]))
    return p


def apply_theme(app: QApplication, theme: str) -> None:
    global _original
    if _original is None:
        _original = (app.style().objectName(), QPalette(app.palette()))
    if theme in ("light", "dark"):
        app.setStyle("Fusion")
        app.setPalette(_palette(theme == "dark"))
    else:
        style, palette = _original
        app.setStyle(style)
        app.setPalette(palette)
    for widget in app.topLevelWidgets():       # icons are tinted at creation: redraw them
        refresh = getattr(widget, "_refresh_icons", None)
        if callable(refresh):
            refresh()


def style_table(view) -> None:
    """Common look of the results and queue tables."""
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(26)
    view.setAlternatingRowColors(True)
    view.setShowGrid(False)
    view.setWordWrap(False)
