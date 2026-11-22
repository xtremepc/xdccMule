import pytest
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from xdccmule.ui.icons import icon
from xdccmule.ui.theme import apply_theme


def test_apply_theme_dark_and_back_to_system(qtbot):
    app = QApplication.instance()
    apply_theme(app, "system")
    original = app.palette().color(QPalette.Window).name()
    style = app.style().objectName()
    apply_theme(app, "dark")
    assert app.palette().color(QPalette.Window).lightness() < 80
    apply_theme(app, "light")
    assert app.palette().color(QPalette.Window).lightness() > 180
    apply_theme(app, "system")
    assert app.palette().color(QPalette.Window).name() == original
    assert app.style().objectName() == style


@pytest.mark.parametrize("name", ["search", "stop", "download", "settings", "archive",
                                  "log", "folder", "news", "refresh"])
def test_icons_exist(qtbot, name):
    assert not icon(name).isNull()
    assert not icon(name).pixmap(22, 22).isNull()


def test_every_icon_has_both_png_sizes(qtbot):
    from xdccmule.ui.icons import FILES, NAMES, _DIR
    for name in NAMES:
        ic = icon(name)
        assert not ic.isNull()
        assert not ic.pixmap(32, 32).isNull() and not ic.pixmap(64, 64).isNull()
    for f in FILES.values():
        assert (_DIR / f"{f}.png").is_file() and (_DIR / f"{f}@2x.png").is_file(), f
    assert (_DIR / "LICENSE.md").is_file()
    sizes = {s.width() for s in icon("news").availableSizes()}
    assert sizes == {32, 64}


def test_kind_icons_are_distinct_and_coloured(qtbot):
    from xdccmule.ui.icons import KINDS, icon_for_kind
    keys = set()
    for k in KINDS:
        ic = icon_for_kind(k)
        assert not ic.isNull()
        keys.add(ic.pixmap(32, 32).toImage().constBits().tobytes())
    assert len(keys) == len(KINDS)
