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
                                  "log", "folder", "news"])
def test_icons_exist(qtbot, name):
    assert not icon(name).isNull()
    assert not icon(name).pixmap(22, 22).isNull()
