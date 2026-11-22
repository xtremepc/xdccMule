from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from xdccmule.core.search import ListOutcome, Pack
from xdccmule.core.settings import Settings
from xdccmule.ui.main_window import MainWindow
from xdccmule.ui.results_model import ResultsFilter, ResultsModel


def pack(size="700M", net="Rete", cat="Film", name="a.mkv", num=1, restricted=False):
    from xdccmule.core.search import parse_size
    return Pack(net, "#chan", cat, "Bot", num, size, parse_size(size), name, restricted)


def test_model_columns_and_sort(qtbot):
    m = ResultsModel(); m.append([pack(size="700M"), pack(size="2.3G")])
    assert [m.headerData(i, Qt.Horizontal) for i in range(8)] == [
        "File", "Dimensione", "Fonti", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"]
    f = ResultsFilter(); f.setSourceModel(m); f.sort(1, Qt.DescendingOrder)
    assert f.index(0, 1).data() == "2,3 GB"


def test_numeric_sort_on_pack_number(qtbot):
    m = ResultsModel(); m.append([pack(num=9), pack(num=100)])
    f = ResultsFilter(); f.setSourceModel(m); f.sort(4, Qt.DescendingOrder)
    assert f.index(0, 4).data() == "100"


def test_restricted_tooltip_and_lock(qtbot):
    m = ResultsModel(); m.append([pack(restricted=True)])
    idx = m.index(0, 5)
    assert "riservato" in m.data(idx, Qt.ToolTipRole)
    assert m.data(idx, Qt.DisplayRole).startswith("\U0001F512")


def test_filter_by_network_and_text(qtbot):
    m = ResultsModel()
    m.append([pack(net="A", name="Alpha.mkv"), pack(net="B", name="Beta.mkv", cat="Serie"),
              pack(net="B", name="alpha2.mkv")])
    f = ResultsFilter(); f.setSourceModel(m)
    assert f.rowCount() == 3
    f.set_network("B"); assert f.rowCount() == 2
    f.set_text("ALPHA"); assert f.rowCount() == 1
    f.set_network(None); assert f.rowCount() == 2
    f.set_text(""); f.set_category("Serie"); assert f.rowCount() == 1
    f.set_category(None); assert f.rowCount() == 3
    m.clear(); assert f.rowCount() == 0


class FakeManager:
    def __init__(self): self.added = []; self.dest_dirs = []
    def add(self, p, dest_dir=None): self.added.append(p); self.dest_dirs.append(dest_dir)
    def items(self): return []


class FakeBridge(QObject):
    packs_found = Signal(int, list)
    list_outcome = Signal(int, object)
    search_finished = Signal(int)
    item_changed = Signal(object)
    item_done = Signal(object)
    networks_changed = Signal()
    log = Signal(str)
    news_ready = Signal(object)
    news_failed = Signal(str)
    lists_verified = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.news_calls = 0
        self.manager = FakeManager()
        self.settings = Settings(download_dir="/tmp", history=["old"])
        self.queries = []; self.cancelled = 0
        self.settings_path = None
        self.backlog: list[str] = []
        self.nets = 0; self.lists = 0

    def start_search(self, q):
        self.queries.append(q)
        return len(self.queries)
    def cancel_search(self): self.cancelled += 1
    def refresh_news(self): self.news_calls += 1
    def save_settings(self): pass
    def connected_networks(self): return self.nets
    def list_count(self): return self.lists
    def drain_log_backlog(self):
        lines, self.backlog = self.backlog, []
        return lines


def start(window, query):
    """Start a search from the field like the user does (Enter); returns its tab."""
    window.search_combo.setEditText(query)
    window.search_combo.lineEdit().returnPressed.emit()
    return window.search_page.current()


def found(window, packs, query="x"):
    """Packs arriving for a (new) search; returns its tab."""
    tab = window.search_page.current() or start(window, query)
    window.bridge.packs_found.emit(tab.search_id, packs)
    return tab


@pytest.fixture
def window(qtbot):
    w = MainWindow(FakeBridge()); qtbot.addWidget(w); w.show()
    return w


def test_double_click_queues(qtbot, window):
    p = pack(name="x.mkv")
    found(window, [p])
    view = window.results_view
    pos = view.visualRect(view.model().index(0, 0)).center()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=pos)
    QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=pos)
    assert window.bridge.manager.added == [p]


def test_download_button(qtbot, window):
    p = pack(); found(window, [p])
    window.results_view.selectRow(0)
    window.download_action.trigger()
    assert window.bridge.manager.added == [p]


def test_tab_counts_lists_and_results(qtbot, window):
    b = window.bridge
    tab = start(window, "x")
    b.list_outcome.emit(tab.search_id, ListOutcome("n", "c", True, 3))
    b.list_outcome.emit(tab.search_id, ListOutcome("n", "d", True, 2))
    b.list_outcome.emit(tab.search_id, ListOutcome("n", "e", False, 0, "timeout"))
    b.packs_found.emit(tab.search_id, [pack(num=i) for i in range(5)])
    assert (tab.ok, tab.err, tab.model.rowCount()) == (2, 1, 5)
    assert window.search_page.count_label.text() == "5 risultati · liste 2/3 · 1 in errore"


def test_search_toggle_and_empty(qtbot, window):
    window.search_action.trigger()
    assert window.bridge.queries == []
    tab = start(window, "the")
    assert window.bridge.queries == ["the"]
    assert window.search_action.text() == "Ferma"
    window.search_action.trigger()
    assert window.bridge.cancelled == 1
    assert window.search_action.text() == "Cerca"
    window.bridge.search_finished.emit(tab.search_id)
    assert window.search_action.text() == "Cerca"
    assert window.bridge.settings.history[0] == "the"


def test_new_search_keeps_old_results_in_their_tab(qtbot, window):
    old = found(window, [pack()])
    start(window, "x")
    assert window.model.rowCount() == 0 and old.model.rowCount() == 1
    assert window.queue_panel.objectName() == "queuePanel"


def test_enter_restarts_search_while_running(qtbot, window):
    start(window, "one")
    window.search_combo.setEditText("two")
    window.search_combo.lineEdit().returnPressed.emit()
    assert window.bridge.queries == ["one", "two"]
    assert window.bridge.cancelled == 1
    assert window.search_action.text() == "Ferma"
    assert window.search_page.tabs.count() == 2


def test_filter_combos_follow_new_packs(qtbot, window):
    tab = found(window, [pack(net="A", cat="Film")])
    window.bridge.packs_found.emit(tab.search_id, [pack(net="B", cat="Serie")])
    items = lambda c: [c.itemText(i) for i in range(c.count())]
    assert items(window.network_combo) == ["Tutte", "A", "B"]
    assert items(window.category_combo) == ["Tutte", "Film", "Serie"]
    window.network_combo.setCurrentText("B")
    assert window.proxy.rowCount() == 1
    window.bridge.packs_found.emit(tab.search_id, [pack(net="C")])
    assert window.network_combo.currentText() == "B"


def test_large_streaming_results_stay_fast_and_sorted(qtbot, window):
    import time
    tab = start(window, "x")
    window.results_view.horizontalHeader().setSortIndicator(4, Qt.DescendingOrder)
    t0 = time.time()
    for b in range(40):
        window.bridge.packs_found.emit(tab.search_id,
            [pack(num=b * 1000 + i, name=f"f{b}-{i}.mkv") for i in range(1000)])
    window.bridge.search_finished.emit(tab.search_id)
    assert time.time() - t0 < 3
    f = window.proxy
    assert f.rowCount() == 40000
    assert f.index(0, 4).data() == "39999" and f.index(39999, 4).data() == "0"


def test_selection_follows_pack_when_batch_sorts_ahead(qtbot, window):
    tab = start(window, "x")
    window.results_view.horizontalHeader().setSortIndicator(3, Qt.AscendingOrder)
    mine = pack(num=50, name="mine.mkv")
    window.bridge.packs_found.emit(tab.search_id, [pack(num=40), mine, pack(num=60)])
    view = window.results_view
    view.selectRow(1)
    assert window.proxy.mapToSource(view.currentIndex()).row() == 1
    window.bridge.packs_found.emit(tab.search_id, [pack(num=1), pack(num=2), pack(num=3)])
    rows = view.selectionModel().selectedRows()
    assert len(rows) == 1
    assert window.model.pack_at(window.proxy.mapToSource(rows[0]).row()) is mine
    window.download_action.trigger()
    assert window.bridge.manager.added == [mine]


# ---------------------------------------------------------------- v1.1 task 2
def test_size_column_readable_and_sorted_numerically(qtbot):
    m = ResultsModel(); m.append([pack(size="309M"), pack(size="2.3G"), pack(size="9M")])
    assert m.index(0, 1).data() == "309 MB"
    f = ResultsFilter(); f.setSourceModel(m); f.sort(1, Qt.AscendingOrder)
    assert [f.index(i, 1).data() for i in range(3)] == ["9,0 MB", "309 MB", "2,3 GB"]


def test_size_column_falls_back_to_list_text(qtbot):
    m = ResultsModel(); m.append([pack(size="???")])
    assert m.index(0, 1).data() == "???"


def test_empty_state_initial(qtbot, window):
    assert window.empty_state() == "Scrivi un titolo e premi Invio"


def test_empty_state_searching(qtbot, window):
    start(window, "x")
    assert window.empty_state() == "Ricerca in corso…"


def test_empty_state_no_results_message(qtbot, window):
    tab = start(window, "883 la serie")
    window.bridge.list_outcome.emit(tab.search_id, ListOutcome("n", "c", True, 0))
    window.bridge.list_outcome.emit(tab.search_id, ListOutcome("n", "d", False, 0, "timeout"))
    window.bridge.search_finished.emit(tab.search_id)
    assert window.empty_state() == (
        "Nessun risultato per «883 la serie». Prova con meno parole o parole diverse.")


def test_no_results_not_shown_while_searching(qtbot, window):
    tab = start(window, "x")
    window.bridge.list_outcome.emit(tab.search_id, ListOutcome("n", "c", True, 0))
    assert "Nessun risultato" not in window.empty_state()
    window.bridge.search_finished.emit(tab.search_id)
    assert "Nessun risultato" in window.empty_state()
    window.search_action.trigger()          # new search (new tab): back to "in corso"
    assert window.empty_state() == "Ricerca in corso…"
    assert "Nessun risultato" in tab.empty_state()


def test_empty_state_hidden_with_results(qtbot, window):
    tab = found(window, [pack()])
    assert window.empty_state() == ""
    assert tab.empty_label.isHidden()
    window.bridge.search_finished.emit(tab.search_id)
    assert window.empty_state() == ""


def test_empty_state_filters(qtbot, window):
    found(window, [pack(name="alpha.mkv")])
    window.text_filter.setText("zzz")
    assert window.empty_state() == "Nessun risultato con questi filtri"
    window.text_filter.setText("")
    assert window.empty_state() == ""


def test_queue_title_counts(qtbot, window):
    from xdccmule.core.downloads import DownloadItem, State
    assert window.queue_title.text() == "Download — 0 attivi · 0 in coda · 0 completati"
    # BOT_QUEUE counts as active, like the status bar; "in coda" is WAITING only
    items = []
    for i, st in enumerate([State.DOWNLOADING, State.WAITING, State.BOT_QUEUE,
                            State.DONE, State.DONE]):
        it = DownloadItem(id=str(i), pack=pack(num=i), state=st, total=0)
        items.append(it)
    window.bridge.manager.items = lambda: items
    for it in items:
        window.bridge.item_changed.emit(it)
    assert window.queue_title.text() == "Download — 2 attivi · 1 in coda · 2 completati"
    assert window.status_text().split(" · ")[1] == "2 download attivi"
    for i in (1, 2, 4):
        items[i].state = State.STOPPED
    for it in items:
        window.bridge.item_changed.emit(it)
    assert window.queue_title.text() == "Download — 1 attivo · 0 in coda · 1 completato"


def test_columns_hide_and_persist(qtbot, window):
    start(window, "x")
    saved = []
    window.bridge.save_settings = lambda: saved.append(list(window.bridge.settings.hidden_columns))
    hidden_list = window.bridge.settings.hidden_columns
    menu = window.build_columns_menu()
    acts = {a.text(): a for a in menu.actions()}
    assert not acts["File"].isEnabled()
    acts["Bot"].trigger()
    assert window.results_view.isColumnHidden(3)
    assert window.bridge.settings.hidden_columns is hidden_list
    assert hidden_list == ["Bot"] and saved == [["Bot"]]
    window.build_columns_menu().actions()[3].trigger()      # toggle back
    assert not window.results_view.isColumnHidden(3) and hidden_list == []


def test_apply_columns_ignores_file_and_unknown(qtbot, window):
    start(window, "x")
    window.apply_columns(["File", "Rete", "Boh"])
    assert not window.results_view.isColumnHidden(0)
    assert window.results_view.isColumnHidden(6)


def test_search_and_download_buttons_on_the_page(qtbot, window):
    from PySide6.QtWidgets import QToolButton
    page = window.page("cerca")
    buttons = {b.defaultAction() for b in page.findChildren(QToolButton)}
    assert window.search_action in buttons and window.download_action in buttons
    assert not window.search_action.icon().isNull()
    assert window.search_action.text() == "Cerca" and window.download_action.text() == "Scarica"
    assert window.search_action not in window.toolbar.actions()
    start(window, "x")
    assert window.search_action.text() == "Ferma"


def test_manual_stop_with_no_rows_shows_interrupted(qtbot, window):
    start(window, "x")
    assert window.empty_state() == "Ricerca in corso…"
    window.search_action.trigger()                    # Ferma
    assert window.empty_state() == "Ricerca interrotta"
    window.search_action.trigger()                    # new search, new tab
    assert window.empty_state() == "Ricerca in corso…"


def test_ask_each_time_cancel_adds_nothing(qtbot, window, monkeypatch):
    window.bridge.settings.ask_each_time = True
    window.bridge.settings.download_dir = "/tmp/start"
    asked = []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory",
                        lambda *a, **k: asked.append(a) or "")
    found(window, [pack()])
    window.results_view.selectRow(0)
    window.download_action.trigger()
    assert asked and window.bridge.manager.added == []
    assert "/tmp/start" in asked[0]


def test_ask_each_time_uses_chosen_dir(qtbot, window, monkeypatch):
    window.bridge.settings.ask_each_time = True
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: "/tmp/scelta")
    p = pack()
    found(window, [p])
    window.results_view.selectRow(0)
    window.download_action.trigger()
    assert window.bridge.manager.added == [p]
    assert window.bridge.manager.dest_dirs == ["/tmp/scelta"]


def test_ask_each_time_skips_dialog_for_queued_pack(qtbot, window, monkeypatch):
    from xdccmule.core.downloads import DownloadItem, State
    window.bridge.settings.ask_each_time = True
    p = pack()
    window.bridge.manager.items = lambda: [DownloadItem(id="a", pack=p, state=State.WAITING, total=0)]
    monkeypatch.setattr(QFileDialog, "getExistingDirectory",
                        lambda *a, **k: pytest.fail("dialog must not open"))
    found(window, [p])
    window.results_view.selectRow(0)
    window.download_action.trigger()
    assert window.bridge.manager.added == [p]


def test_item_done_notifies_and_beeps(qtbot, window, monkeypatch):
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from xdccmule.core.downloads import DownloadItem, State
    shown, beeps = [], []
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(QSystemTrayIcon, "showMessage",
                        lambda self, *a, **k: shown.append(a))
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QApplication, "beep", staticmethod(lambda: beeps.append(1)))
    it = DownloadItem(id="a", pack=pack(name="file.mkv"), state=State.DONE, total=0)
    s = window.bridge.settings
    s.notify_done, s.sound_done = False, False
    window.bridge.item_done.emit(it)
    assert shown == [] and beeps == []
    s.notify_done, s.sound_done = True, False
    window.bridge.item_done.emit(it)
    assert [a[:2] for a in shown] == [("Download completato", "file.mkv")] and beeps == []
    s.notify_done, s.sound_done = False, True
    window.bridge.item_done.emit(it)
    assert len(shown) == 1 and beeps == [1]


def test_item_done_without_tray_is_silent(qtbot, window, monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon
    from xdccmule.core.downloads import DownloadItem, State
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    window.bridge.settings.notify_done = True
    window.bridge.item_done.emit(DownloadItem(id="a", pack=pack(), state=State.DONE, total=0))


def test_item_done_on_macos_uses_osascript(qtbot, window, monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon
    from xdccmule.core.downloads import DownloadItem, State
    from xdccmule.ui import main_window
    calls = []
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr(main_window, "_start_detached", lambda prog, args: calls.append((prog, args)))
    monkeypatch.setattr(QSystemTrayIcon, "showMessage",
                        lambda *a, **k: pytest.fail("tray must not be used on macOS"))
    window.bridge.settings.notify_done = True
    window.bridge.item_done.emit(
        DownloadItem(id="a", pack=pack(name='a "b" \\c.mkv'), state=State.DONE, total=0))
    assert calls == [("osascript", ["-e",
        'display notification "a \\"b\\" \\\\c.mkv" with title "xdccMule" '
        'subtitle "Download completato"'])]


def test_columns_menu_and_preferences_action(qtbot, window):
    from PySide6.QtGui import QAction
    act = window.tool_actions["Impostazioni…"]
    assert act.menuRole() == QAction.PreferencesRole and not act.shortcut().isEmpty()
    assert window.toolbar_actions["impostazioni"].shortcut().isEmpty()
    assert window.search_combo.minimumHeight() >= 32


# ---------------------------------------------------------------- Fonti column
def mk(bot, net="Rete", name="a.mkv", size="700M", num=1):
    from xdccmule.core.search import parse_size
    return Pack(net, "#c", "Film", bot, num, size, parse_size(size), name, False)


def fonti(m, row):
    return m.index(row, 2).data()


def test_sources_counts_across_batches(qtbot):
    m = ResultsModel()
    m.append([mk("WG|a")])
    assert fonti(m, 0) == "1"
    m.append([mk("WG|b"), mk("WoNd|c", name="A_mkv.mkv".replace("A_mkv.mkv", "a.mkv"))])
    assert [fonti(m, i) for i in range(3)] == ["3 (2 gruppi)"] * 3
    m.append([mk("WG|z", size="1G")])          # other size: not the same file
    assert fonti(m, 3) == "1" and fonti(m, 0) == "3 (2 gruppi)"


def test_sources_one_group_and_updates_signal(qtbot):
    m = ResultsModel(); m.append([mk("WG|a")])
    seen = []
    m.dataChanged.connect(lambda a, b, *r: seen.append((a.row(), b.row())))
    m.append([mk("WG|b")])
    assert fonti(m, 0) == "2 (1 gruppo)" and (0, 0) in seen
    assert m.index(0, 2).data(Qt.DecorationRole) is None
    assert m.index(0, 0).data(Qt.FontRole) is None
    assert m.index(0, 2).data(Qt.ToolTipRole) is None


def test_sources_highlight_only_with_two_groups(qtbot):
    m = ResultsModel(); m.append([mk("WG|a"), mk("WoNd|b"), mk("X|c", name="solo.mkv")])
    assert m.index(0, 0).data(Qt.FontRole).bold() and m.index(1, 0).data(Qt.FontRole).bold()
    assert not m.index(0, 2).data(Qt.DecorationRole).isNull()
    assert m.index(0, 2).data(Qt.ToolTipRole) == (
        "Disponibile da 2 bot in 2 gruppi: download più veloce da più fonti")
    assert m.index(2, 0).data(Qt.FontRole) is None
    assert m.index(2, 2).data(Qt.DecorationRole) is None


def test_sources_same_bot_other_network_counts(qtbot):
    m = ResultsModel(); m.append([mk("WG|a", net="N1"), mk("WG|a", net="N2"), mk("WG|a", net="N1")])
    assert fonti(m, 0) == "2 (2 gruppi)"


def test_sources_sort_and_consistency_after_other_sort(qtbot):
    m = ResultsModel()
    m.append([mk("A|1", name="x.mkv"), mk("A|2", name="y.mkv"), mk("B|3", name="y.mkv"),
              mk("A|4", name="z.mkv"), mk("A|5", name="z.mkv")])
    f = ResultsFilter(); f.setSourceModel(m)
    f.sort(2, Qt.DescendingOrder)
    assert [f.index(i, 2).data() for i in range(5)] == [
        "2 (2 gruppi)", "2 (2 gruppi)", "2 (1 gruppo)", "2 (1 gruppo)", "1"]
    f.sort(4, Qt.DescendingOrder)     # by number; rows move
    m.sort(3, Qt.DescendingOrder)
    m.append([mk("C|9", name="x.mkv"), mk("C|8", name="z.mkv")])
    for r in range(m.rowCount()):
        name = m.pack_at(r).filename
        want = {"x.mkv": "2 (2 gruppi)", "y.mkv": "2 (2 gruppi)", "z.mkv": "3 (2 gruppi)"}[name]
        assert fonti(m, r) == want, (r, name)


def test_sources_after_clear(qtbot):
    m = ResultsModel(); m.append([mk("A|1"), mk("B|2")]); m.clear(); m.append([mk("A|1")])
    assert fonti(m, 0) == "1"


def test_sources_column_hideable(qtbot, window):
    window.bridge.settings.hidden_columns = ["Fonti"]
    t = start(window, "q")
    assert t.view.isColumnHidden(2) and not t.view.isColumnHidden(3)
    window.apply_columns([])
    assert not t.view.isColumnHidden(2)
