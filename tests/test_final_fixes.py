import asyncio

import httpx
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPalette
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.news import MAX_BYTES, News, NewsError, NewsItem, fetch_news
from xdccmule.core.search import Pack
from xdccmule.core.segments import Segment
from xdccmule.ui.bridge import EngineBridge
from xdccmule.ui.main_window import MainWindow
from xdccmule.ui.pieces_delegate import INCOMING, SPANS_ROLE, PiecesDelegate
from test_ui_results import FakeBridge, found, pack
from test_ui_queue import make_window, multi_item


def _paint(selected, spans, text="50%"):
    from PySide6.QtCore import QAbstractListModel, QModelIndex

    class M(QAbstractListModel):
        def rowCount(self, parent=QModelIndex()):
            return 1

        def data(self, index, role):
            return {SPANS_ROLE: spans, Qt.DisplayRole: text}.get(role)
    m = M()
    img = QImage(200, 24, QImage.Format_ARGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    opt = QStyleOptionViewItem()
    opt.rect = img.rect()
    if selected:
        opt.state |= QStyle.State_Selected
        opt.palette.setColor(QPalette.Highlight, QColor("#3d7eff"))
    PiecesDelegate().paint(p, opt, m.index(0))
    p.end()
    return img, opt


def test_selected_row_incoming_differs_from_highlight_frame(qtbot):
    spans = [(0.0, 0.4, "done"), (0.4, 0.8, "incoming"), (0.8, 1.0, "missing")]
    img, opt = _paint(True, spans, text="")
    assert QColor(img.pixel(100, 12)) == INCOMING          # colours kept
    frame = QColor(img.pixel(1, 12))                        # inside the framed bar surround
    assert frame == opt.palette.color(QPalette.Base)
    assert frame != INCOMING


def test_bar_without_spans_still_draws_text(qtbot):
    img, _ = _paint(False, [], text="0%")
    img0, _ = _paint(False, [], text="")
    assert img != img0


def test_news_titles_get_real_icons_and_survive_refresh(qtbot):
    from xdccmule.ui.icons import icon_for_kind
    w = MainWindow(FakeBridge()); qtbot.addWidget(w); w.show()
    news = News(categories=[("Film", [NewsItem(1, "Un Film 2020 avi", "Film"),
                                      NewsItem(2, "Altro mp3", "Film")])])
    w.bridge.news_ready.emit(news)
    page = w.news_page
    assert page._icon_of("Un Film 2020 avi").cacheKey() == icon_for_kind("video").cacheKey()
    assert page._icon_of("x mp3").cacheKey() == icon_for_kind("audio").cacheKey()
    page.titles.setCurrentRow(1)
    page.titles.item(0).setIcon(icon_for_kind("other"))
    w._refresh_icons()
    assert page.titles.currentRow() == 1
    assert page.titles.item(0).icon().cacheKey() == icon_for_kind("video").cacheKey()


def test_queue_from_search_shows_status_message(qtbot):
    w = MainWindow(FakeBridge()); qtbot.addWidget(w); w.show()
    found(w, [pack(name="a.mkv")])
    w.results_view.selectRow(0)
    w.download_action.trigger()
    assert "Aggiunto alla coda: a.mkv" in w.statusBar().currentMessage()
    assert w.status_label.text()


def test_lists_verified_updates_status_bar(qtbot):
    w = MainWindow(FakeBridge()); qtbot.addWidget(w); w.show()
    w.bridge.lists_verified.emit(3, 5)
    assert "liste 3/5" in w.status_text()


def test_sources_panel_updates_in_place(qtbot):
    it = multi_item(id="m")
    w = make_window(qtbot, [it])
    w.queue_view.selectRow(0)
    p = w.sources_panel
    p.table.selectRow(1)
    cell = p.table.item(1, 6)
    it.segments[1].state = "done"
    w.bridge.item_changed.emit(it)
    assert p.table.item(1, 6) is cell and cell.text() == "completato"
    assert p.table.currentRow() == 1


def test_tools_menu_entry_has_no_ellipsis(qtbot):
    w = MainWindow(FakeBridge()); qtbot.addWidget(w)
    assert "Registro" in w.tool_actions and "Registro…" not in w.tool_actions


async def _fetch(handler):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        return await fetch_news("http://x.test/news.php", client=c)


async def test_news_response_too_big():
    with pytest.raises(NewsError) as e:
        await _fetch(lambda r: httpx.Response(200, content=b"x" * (MAX_BYTES + 1)))
    assert e.value.reason == "risposta troppo grande"


async def test_bridge_looks_up_fetch_news_at_call_time(tmp_path, monkeypatch):
    import xdccmule.core.news as news
    calls = []

    async def spy(url, client=None, timeout=10.0):
        calls.append(url)
        return News()
    monkeypatch.setattr(news, "fetch_news", spy)
    b = EngineBridge(tmp_path / "d", tmp_path / "dl", search_fn=None)
    got = []
    b.news_ready.connect(got.append)
    b.refresh_news()
    await asyncio.wait_for(b._news_task, 2)
    assert calls and got


async def test_archive_verify_emits_lists_verified(qtbot, tmp_path):
    from test_ui_dialogs import make_bridge
    from xdccmule.ui.archive_dialog import ArchiveDialog
    b = make_bridge(tmp_path)
    got = []
    b.lists_verified.connect(lambda ok, tot: got.append((ok, tot)))

    async def fake(channel, timeout, client=None):
        return channel.name != "#b"
    dlg = ArchiveDialog(b, check_fn=fake); qtbot.addWidget(dlg)
    dlg.verify_btn.click()
    for _ in range(100):
        if got:
            break
        await asyncio.sleep(0.01)
    assert got == [(2, 3)]
