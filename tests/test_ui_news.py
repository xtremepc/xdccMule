import asyncio
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from xdccmule.core.news import NewsError, parse_news, query_from_title
from xdccmule.ui.bridge import EngineBridge
from xdccmule.ui.main_window import MainWindow
from xdccmule.ui.settings_dialog import SettingsDialog
from test_ui_results import FakeBridge

DATA = Path(__file__).parent / "data"


def sample():
    return parse_news((DATA / "news_full.txt").read_text(encoding="utf-8"))


def make(qtbot):
    b = FakeBridge()
    w = MainWindow(b); qtbot.addWidget(w); w.show()
    return w, b


def test_populates_categories_with_counts(qtbot):
    w, b = make(qtbot)
    page = w.news_page
    assert "Caricamento novità" in page.status_label.text()
    news = sample()
    b.news_ready.emit(news)
    assert page.categories.count() == len(news.categories)
    name, items = news.categories[0]
    assert page.categories.item(0).text() == f"{name} ({len(items)})"
    assert page.categories.currentRow() == 0
    assert page.titles.count() == len(items)
    assert page.titles.item(0).text() == items[0].title
    assert page.titles.item(0).toolTip() == query_from_title(items[0].title, name)
    assert page.status_label.text().startswith("Aggiornate alle ")
    assert page.error_label.isHidden()
    page.categories.setCurrentRow(1)
    assert page.titles.item(0).text() == news.categories[1][1][0].title


def test_selection_kept_across_refresh(qtbot):
    w, b = make(qtbot)
    b.news_ready.emit(sample())
    w.news_page.categories.setCurrentRow(2)
    b.news_ready.emit(sample())
    assert w.news_page.categories.currentRow() == 2


def test_double_click_opens_search(qtbot):
    w, b = make(qtbot)
    b.news_ready.emit(sample())
    page = w.news_page
    page.categories.setCurrentRow(0)
    item = page.titles.item(0)
    expected = query_from_title(item.text(), "CINEMA")
    w.show_page("novita")
    page.titles.itemDoubleClicked.emit(item)
    assert w.current_page() == "cerca"
    assert b.queries == [expected]
    assert w.search_combo.currentText() == expected


def test_search_button_and_enter(qtbot):
    w, b = make(qtbot)
    b.news_ready.emit(sample())
    page = w.news_page
    assert not page.search_button.isEnabled()
    page.titles.setCurrentRow(1)
    assert page.search_button.isEnabled()
    page.search_button.click()
    assert len(b.queries) == 1 and w.current_page() == "cerca"
    w.show_page("novita")
    page.titles.setFocus()
    QTest.keyClick(page.titles, Qt.Key_Return)
    assert len(b.queries) == 2


def test_error_keeps_previous_data(qtbot):
    w, b = make(qtbot)
    page = w.news_page
    b.news_failed.emit("errore 500")
    assert page.error_label.text() == "Novità non disponibili: errore 500"
    assert not page.error_label.isHidden() and page.categories.count() == 0
    b.news_ready.emit(sample())
    assert page.error_label.isHidden()
    n = page.categories.count()
    b.news_failed.emit("timeout")
    assert page.categories.count() == n and not page.error_label.isHidden()


def test_refresh_button_calls_once_while_loading(qtbot):
    w, b = make(qtbot)
    page = w.news_page
    b.news_ready.emit(sample())
    assert page.refresh_button.text() == "Aggiorna" and page.refresh_button.isEnabled()
    page.refresh_button.click()
    assert b.news_calls == 1
    assert not page.refresh_button.isEnabled()
    assert "Caricamento novità" in page.status_label.text()
    b.news_failed.emit("x")
    assert page.refresh_button.isEnabled()


# ---------------------------------------------------------------- bridge
def make_bridge(tmp_path, fn):
    return EngineBridge(tmp_path / "d", tmp_path / "dl", news_fn=fn)


async def test_bridge_news_ready_and_one_at_a_time(tmp_path):
    calls, got = [], []

    async def fn(url):
        calls.append(url)
        await asyncio.sleep(0.05)
        return sample()
    b = make_bridge(tmp_path, fn)
    b.news_ready.connect(got.append)
    b.refresh_news(); b.refresh_news()
    await asyncio.sleep(0.15)
    assert calls == [b.settings.news_url] and len(got) == 1
    b.refresh_news()
    await asyncio.sleep(0.1)
    assert len(calls) == 2


async def test_bridge_news_failure(tmp_path):
    async def fn(url):
        raise NewsError("errore 404")
    b = make_bridge(tmp_path, fn)
    errs = []
    b.news_failed.connect(errs.append)
    b.refresh_news()
    await asyncio.sleep(0.05)
    assert errs == ["errore 404"]


async def test_bridge_stop_cancels_news(tmp_path):
    ended = []

    async def fn(url):
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.05)
            ended.append(1)
    b = make_bridge(tmp_path, fn)
    errs = []
    b.news_failed.connect(errs.append)
    b.refresh_news()
    await asyncio.sleep(0.01)
    await b.stop()
    assert ended == [1] and b._news_task is None and errs == []


# ---------------------------------------------------------------- settings
def test_settings_news_url(qtbot, tmp_path):
    b = EngineBridge(tmp_path / "d", tmp_path / "dl")
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    assert dlg.news_url.text() == b.settings.news_url
    dlg.news_url.setText("ftp://x")
    dlg.accept()
    assert dlg.result() == 0 and dlg.error.text()
    assert dlg.tabs.currentIndex() == 2
    dlg.news_url.setText("https://example.org/n.php")
    dlg.accept()
    assert dlg.result() == 1 and b.settings.news_url == "https://example.org/n.php"


def test_selection_by_name_when_categories_change(qtbot):
    from xdccmule.core.news import News, NewsItem
    w, b = make(qtbot)
    def mk(names):
        return News([(n, [NewsItem(1, f"{n} Film 2025 avi", n), NewsItem(2, f"{n} Altro 2024 mkv", n)])
                     for n in names])
    b.news_ready.emit(mk(["A", "B", "C"]))
    page = w.news_page
    page.categories.setCurrentRow(2)
    page.titles.setCurrentRow(1)
    b.news_ready.emit(mk(["C", "A", "B"]))
    assert page.categories.currentItem().text() == "C (2)"
    assert page.titles.currentRow() == 1 and page.search_button.isEnabled()
    b.news_ready.emit(mk(["A", "B"]))          # C gone: first category
    assert page.categories.currentRow() == 0
    assert not page.search_button.isEnabled()
    assert not page.titles.item(0).icon().isNull()


def test_failure_messages(qtbot):
    w, b = make(qtbot)
    page = w.news_page
    b.news_failed.emit("x")
    assert page.status_label.text() == "Premi Aggiorna per riprovare"
    b.news_ready.emit(sample())
    stamp = page.status_label.text()
    b.news_failed.emit("x")
    assert page.status_label.text() == stamp


async def test_bridge_unexpected_error_is_italian(tmp_path):
    async def fn(url):
        raise ValueError("boom")
    b = make_bridge(tmp_path, fn)
    errs = []
    b.news_failed.connect(errs.append)
    b.refresh_news()
    await asyncio.sleep(0.05)
    assert errs == ["errore di rete"]


def test_settings_empty_news_url_uses_default(qtbot, tmp_path):
    from xdccmule.core.settings import NEWS_URL_DEFAULT
    b = EngineBridge(tmp_path / "d", tmp_path / "dl")
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    dlg.news_url.setText("  ")
    dlg.accept()
    assert dlg.result() == 1 and b.settings.news_url == NEWS_URL_DEFAULT
