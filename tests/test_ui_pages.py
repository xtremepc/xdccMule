"""eMule-style window: big toolbar, pages, search tabs, status bar, log page."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolBar

from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.search import ListOutcome
from xdccmule.ui.main_window import MainWindow, status_line
from test_ui_results import FakeBridge, pack, start


def make(qtbot, bridge=None):
    w = MainWindow(bridge or FakeBridge()); qtbot.addWidget(w); w.show()
    return w


# ---------------------------------------------------------------- toolbar and pages
def test_toolbar_is_big_and_switches_pages(qtbot):
    w = make(qtbot)
    tb = w.findChild(QToolBar)
    assert not tb.isMovable() and tb.iconSize() == QSize(32, 32)
    assert tb.toolButtonStyle() == Qt.ToolButtonTextUnderIcon
    texts = [a.text() for a in tb.actions() if not a.isSeparator()]
    assert texts == ["Novità", "Cerca", "Download", "Archivio", "Registro", "Impostazioni"]
    assert all(not a.icon().isNull() for a in w.toolbar_actions.values())
    assert w.pages.count() == 4
    assert w.current_page() == "cerca" and w.toolbar_actions["cerca"].isChecked()
    for name in ("download", "novita", "registro", "cerca"):
        w.toolbar_actions[name].trigger()
        assert w.current_page() == name
        assert w.pages.currentWidget() is w.page(name)
        checked = [k for k, a in w.toolbar_actions.items() if a.isChecked()]
        assert checked == [name]
    assert not w.toolbar_actions["archivio"].isCheckable()
    assert not w.toolbar_actions["impostazioni"].isCheckable()
    assert "Novità in arrivo" in w.page("novita").text()


def test_show_page_checks_its_button(qtbot):
    w = make(qtbot)
    w.show_page("download")
    assert w.toolbar_actions["download"].isChecked() and not w.toolbar_actions["cerca"].isChecked()


def test_archive_and_settings_open_the_dialogs(qtbot, monkeypatch):
    from xdccmule.ui import archive_dialog, settings_dialog
    opened = []

    def fake(tag):
        return type("Fake", (), {"__init__": lambda self, *a: None,
                                 "exec": lambda self: opened.append(tag)})
    monkeypatch.setattr(archive_dialog, "ArchiveDialog", fake("a"))
    monkeypatch.setattr(settings_dialog, "SettingsDialog", fake("s"))
    w = make(qtbot)
    w.toolbar_actions["archivio"].trigger()
    w.toolbar_actions["impostazioni"].trigger()
    w.tool_actions["Archivio…"].trigger()
    assert opened == ["a", "s", "a"]
    assert w.current_page() == "cerca"


def test_download_page_holds_queue_and_panel_once(qtbot):
    from xdccmule.ui.sources_panel import SourcesPanel
    w = make(qtbot)
    page = w.page("download")
    assert page.isAncestorOf(w.queue_split) and page.isAncestorOf(w.queue_title)
    assert len(w.findChildren(SourcesPanel)) == 1
    assert w.queue_split.widget(0) is w.queue_panel and w.queue_split.widget(1) is w.sources_panel
    w.resize(1100, 760); w.show_page("download")
    a, b = w.queue_split.sizes()
    assert a > b


# ---------------------------------------------------------------- search tabs
def test_new_search_opens_new_tab(qtbot):
    w = make(qtbot)
    sp = w.search_page
    assert sp.tabs.count() == 0 and w.empty_state() == "Scrivi un titolo e premi Invio"
    t1 = start(w, "uno")
    assert sp.tabs.count() == 1 and sp.tabs.tabText(0) == "uno"
    t2 = start(w, "due")
    assert sp.tabs.count() == 2 and sp.tabs.currentIndex() == 1 and sp.tabs.tabText(1) == "due"
    assert sp.current() is t2 and t1 is not t2
    assert w.bridge.cancelled == 1 and w.bridge.queries == ["uno", "due"]
    assert t1.empty_state() == "Ricerca interrotta"
    assert t2.empty_state() == "Ricerca in corso…"
    assert w.search_action.text() == "Ferma"


def test_started_from_code_sets_the_field(qtbot):
    w = make(qtbot)
    tab = w.search_page.start_search("Zootropolis 2 2025")
    assert tab is w.search_page.current()
    assert w.search_combo.currentText() == "Zootropolis 2 2025"
    assert w.bridge.queries == ["Zootropolis 2 2025"]


def test_stopped_search_data_does_not_reach_new_tab(qtbot):
    w = make(qtbot)
    b = w.bridge
    t1 = start(w, "uno"); id1 = t1.search_id
    b.packs_found.emit(id1, [pack(name="uno.mkv")])
    t2 = start(w, "due"); id2 = t2.search_id
    assert id1 != id2
    b.packs_found.emit(id1, [pack(name="tardivo.mkv")])
    b.list_outcome.emit(id1, ListOutcome("n", "c", True, 1))
    b.search_finished.emit(id1)                 # the old one must not end the new one
    assert t2.model.rowCount() == 0
    assert w.search_action.text() == "Ferma" and t2.empty_state() == "Ricerca in corso…"
    b.packs_found.emit(id2, [pack(name="due.mkv")])
    assert [t2.model.pack_at(i).filename for i in range(t2.model.rowCount())] == ["due.mkv"]
    b.packs_found.emit(999, [pack(name="sconosciuto.mkv")])
    assert t1.model.rowCount() + t2.model.rowCount() == 3
    w.search_page.close_tab(0)
    b.packs_found.emit(id1, [pack(name="chiusa.mkv")])      # closed tab: dropped
    assert w.search_page.tabs.count() == 1 and t2.model.rowCount() == 1


def test_long_query_is_elided_in_tab_title(qtbot):
    w = make(qtbot)
    q = "una ricerca davvero molto lunga con tante parole"
    start(w, q)
    title = w.search_page.tabs.tabText(0)
    assert len(title) <= 24 and title.endswith("…")
    assert w.search_page.tabs.tabToolTip(0) == q


def test_closing_running_tab_cancels_search(qtbot):
    w = make(qtbot)
    start(w, "uno")
    w.search_page.tabs.tabCloseRequested.emit(0)
    assert w.bridge.cancelled == 1 and w.search_page.tabs.count() == 0
    assert w.search_action.text() == "Cerca"
    assert w.empty_state() == "Scrivi un titolo e premi Invio"


def test_closing_other_tab_keeps_search_running(qtbot):
    w = make(qtbot)
    start(w, "uno"); w.bridge.search_finished.emit(w.search_page.current().search_id)
    start(w, "due")
    w.search_page.close_tab(0)
    assert w.bridge.cancelled == 0 and w.search_action.text() == "Ferma"


def test_empty_states_per_tab(qtbot):
    w = make(qtbot)
    b = w.bridge
    t1 = start(w, "uno"); b.search_finished.emit(t1.search_id)
    t2 = start(w, "due"); b.packs_found.emit(t2.search_id, [pack()])
    assert t1.empty_state().startswith("Nessun risultato per «uno»")
    assert t2.empty_state() == "" and w.empty_state() == ""
    w.search_page.tabs.setCurrentIndex(0)
    assert w.empty_state().startswith("Nessun risultato per «uno»")


def test_filters_follow_the_current_tab(qtbot):
    w = make(qtbot)
    b = w.bridge
    items = lambda c: [c.itemText(i) for i in range(c.count())]
    t1 = start(w, "uno")
    b.packs_found.emit(t1.search_id, [pack(net="A"), pack(net="B", cat="Serie")])
    w.network_combo.setCurrentText("B")
    w.text_filter.setText("a.mkv")
    assert t1.proxy.rowCount() == 1
    t2 = start(w, "due")
    b.packs_found.emit(t2.search_id, [pack(net="C")])
    assert items(w.network_combo) == ["Tutte", "C"] and w.network_combo.currentText() == "Tutte"
    assert w.text_filter.text() == "" and t2.proxy.rowCount() == 1
    w.search_page.tabs.setCurrentIndex(0)
    assert items(w.network_combo) == ["Tutte", "A", "B"] and w.network_combo.currentText() == "B"
    assert w.text_filter.text() == "a.mkv" and t1.proxy.rowCount() == 1
    assert items(w.category_combo) == ["Tutte", "Film", "Serie"]


def test_download_uses_the_current_tab(qtbot):
    w = make(qtbot)
    b = w.bridge
    p1, p2 = pack(name="uno.mkv"), pack(name="due.mkv")
    t1 = start(w, "uno"); b.packs_found.emit(t1.search_id, [p1])
    t2 = start(w, "due"); b.packs_found.emit(t2.search_id, [p2])
    w.results_view.selectRow(0)
    w.download_action.trigger()
    assert b.manager.added == [p2]


def test_new_tab_gets_hidden_columns_and_sort(qtbot):
    w = make(qtbot)
    w.bridge.settings.hidden_columns = ["Bot"]
    t1 = start(w, "uno")
    assert t1.view.isColumnHidden(2)
    t1.view.horizontalHeader().setSortIndicator(3, Qt.DescendingOrder)
    t2 = start(w, "due")
    w.bridge.packs_found.emit(t2.search_id, [pack(num=1), pack(num=5)])
    assert t2.view.isColumnHidden(2) and t2.proxy.index(0, 3).data() == "5"
    w.apply_columns([])
    assert not t1.view.isColumnHidden(2) and not t2.view.isColumnHidden(2)


def test_result_count_label(qtbot):
    w = make(qtbot)
    t = start(w, "uno")
    w.bridge.packs_found.emit(t.search_id, [pack(name="a.mkv")])
    assert w.search_page.count_label.text() == "1 risultato"
    w.bridge.packs_found.emit(t.search_id, [pack(name="b.mkv"), pack(name="c.mkv")])
    assert w.search_page.count_label.text() == "3 risultati"
    w.text_filter.setText("b.")
    assert w.search_page.count_label.text() == "1 di 3 risultati"


# ---------------------------------------------------------------- status bar
def test_status_line_plurals():
    assert status_line(0, 0, 0, 0, None) == (
        "↓ 0 KB/s · 0 download attivi · 0 reti collegate · liste —")
    assert status_line(1_200_000, 1, 1, 2, 3) == (
        "↓ 1,1 MB/s · 1 download attivo · 1 rete collegata · liste 2/3")
    assert status_line(0, 2, 3, 0, 0) == (
        "↓ 0 KB/s · 2 download attivi · 3 reti collegate · liste 0/0")


def test_status_bar_follows_items_networks_and_lists(qtbot):
    w = make(qtbot)
    b = w.bridge
    assert w.status_text() == "↓ 0 KB/s · 0 download attivi · 0 reti collegate · liste —"
    items = [DownloadItem(id="a", pack=pack(), state=State.DOWNLOADING, total=0, speed=1_000_000),
             DownloadItem(id="b", pack=pack(), state=State.DOWNLOADING, total=0, speed=200_000),
             DownloadItem(id="c", pack=pack(), state=State.CONNECTING, total=0),
             DownloadItem(id="d", pack=pack(), state=State.BOT_QUEUE, total=0),
             DownloadItem(id="e", pack=pack(), state=State.WAITING, total=0),
             DownloadItem(id="f", pack=pack(), state=State.DONE, total=0)]
    b.manager.items = lambda: items
    b.item_changed.emit(items[0])
    assert w.status_text() == "↓ 1,1 MB/s · 4 download attivi · 0 reti collegate · liste —"
    b.nets = 1; b.networks_changed.emit()
    assert "· 1 rete collegata ·" in w.status_text()
    b.lists = 3
    t1 = start(w, "uno")
    assert w.status_text().endswith("liste 0/3")
    b.list_outcome.emit(t1.search_id, ListOutcome("n", "c", True, 1))
    b.list_outcome.emit(t1.search_id, ListOutcome("n", "d", False, 0, "timeout"))
    b.list_outcome.emit(t1.search_id, ListOutcome("n", "e", True, 0))
    assert w.status_text().endswith("liste 2/3")
    t2 = start(w, "due")
    b.list_outcome.emit(t1.search_id, ListOutcome("n", "f", True, 1))     # old search: ignored
    assert w.status_text().endswith("liste 0/3")
    b.list_outcome.emit(t2.search_id, ListOutcome("n", "c", True, 1))
    assert w.status_text().endswith("liste 1/3")
    items[:] = [items[0]]
    b.nets = 2
    w._status_timer.timeout.emit()              # the 1 s refresh
    assert w.status_text() == "↓ 977 KB/s · 1 download attivo · 2 reti collegate · liste 1/3"
    assert w._status_timer.isActive() and w._status_timer.interval() == 1000


# ---------------------------------------------------------------- log page
def test_log_page_has_startup_lines_and_later_ones(qtbot):
    b = FakeBridge()
    b.backlog = ["coda salvata illeggibile"]
    w = make(qtbot, b)
    assert "coda salvata illeggibile" in w.log_page.text.toPlainText()
    b.log.emit("dopo")
    assert "dopo" in w.log_page.text.toPlainText()
    w.tool_actions["Registro…"].trigger()
    assert w.current_page() == "registro" and w.pages.currentWidget() is w.log_page
    assert w.log_page.isVisible()


def test_count_label_shows_lists_of_the_current_tab(qtbot):
    w = make(qtbot)
    b = w.bridge
    b.lists = 12
    t1 = start(w, "uno")
    b.list_outcome.emit(t1.search_id, ListOutcome("n", "c", True, 1))
    assert w.search_page.count_label.text() == "liste 1/12"
    b.packs_found.emit(t1.search_id, [pack()])
    b.list_outcome.emit(t1.search_id, ListOutcome("n", "d", False, 0, "timeout"))
    assert w.search_page.count_label.text() == "1 risultato · liste 1/12 · 1 in errore"
    start(w, "due")
    assert w.search_page.count_label.text() == ""
    w.search_page.tabs.setCurrentIndex(0)
    assert w.search_page.count_label.text() == "1 risultato · liste 1/12 · 1 in errore"


def test_queue_columns_fit_their_headers(qtbot):
    w = make(qtbot)
    hdr = w.queue_view.horizontalHeader()
    for col in range(1, w.queue_model.columnCount()):
        assert w.queue_view.columnWidth(col) >= hdr.sectionSizeHint(col), col


def test_stop_icon_is_a_ring_with_a_square(qtbot):
    from PySide6.QtWidgets import QApplication
    from xdccmule.ui.icons import icon
    img = icon("stop").pixmap(64, 64).toImage()
    alpha = lambda x, y: img.pixelColor(x, y).alpha()
    assert alpha(32, 32) > 200          # filled square in the middle
    assert alpha(32, 6) > 200           # outer ring
    assert alpha(32, 15) < 50           # gap between them: not a plain box
