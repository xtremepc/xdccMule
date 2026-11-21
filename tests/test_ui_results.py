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
    assert [m.headerData(i, Qt.Horizontal) for i in range(7)] == [
        "File", "Dimensione", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"]
    f = ResultsFilter(); f.setSourceModel(m); f.sort(1, Qt.DescendingOrder)
    assert f.index(0, 1).data() == "2,3 GB"


def test_numeric_sort_on_pack_number(qtbot):
    m = ResultsModel(); m.append([pack(num=9), pack(num=100)])
    f = ResultsFilter(); f.setSourceModel(m); f.sort(3, Qt.DescendingOrder)
    assert f.index(0, 3).data() == "100"


def test_restricted_tooltip_and_lock(qtbot):
    m = ResultsModel(); m.append([pack(restricted=True)])
    idx = m.index(0, 4)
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
    packs_found = Signal(list)
    list_outcome = Signal(object)
    search_finished = Signal()
    item_changed = Signal(object)
    item_done = Signal(object)
    log = Signal(str)

    def __init__(self):
        super().__init__()
        self.manager = FakeManager()
        self.settings = Settings(download_dir="/tmp", history=["old"])
        self.queries = []; self.cancelled = 0
        self.settings_path = None

    def start_search(self, q): self.queries.append(q)
    def cancel_search(self): self.cancelled += 1
    def save_settings(self): pass
    def drain_log_backlog(self): return []


@pytest.fixture
def window(qtbot):
    w = MainWindow(FakeBridge()); qtbot.addWidget(w); w.show()
    return w


def test_double_click_queues(qtbot, window):
    p = pack(name="x.mkv")
    window.bridge.packs_found.emit([p])
    view = window.results_view
    pos = view.visualRect(view.model().index(0, 0)).center()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=pos)
    QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=pos)
    assert window.bridge.manager.added == [p]


def test_download_button(qtbot, window):
    p = pack(); window.bridge.packs_found.emit([p])
    window.results_view.selectRow(0)
    window.download_action.trigger()
    assert window.bridge.manager.added == [p]


def test_status_bar_counts(qtbot, window):
    b = window.bridge
    b.list_outcome.emit(ListOutcome("n", "c", True, 3))
    b.list_outcome.emit(ListOutcome("n", "d", True, 2))
    b.list_outcome.emit(ListOutcome("n", "e", False, 0, "timeout"))
    b.packs_found.emit([pack(num=i) for i in range(5)])
    assert window.statusBar().currentMessage() == "Liste: 2 risposte, 1 in errore — 5 risultati"


def test_search_toggle_and_empty(qtbot, window):
    window.search_action.trigger()
    assert window.bridge.queries == []
    window.search_combo.setEditText("the")
    window.search_action.trigger()
    assert window.bridge.queries == ["the"]
    assert window.search_action.text() == "Ferma"
    window.search_action.trigger()
    assert window.bridge.cancelled == 1
    window.bridge.search_finished.emit()
    assert window.search_action.text() == "Cerca"
    assert window.bridge.settings.history[0] == "the"


def test_new_search_clears_results(qtbot, window):
    window.bridge.packs_found.emit([pack()])
    window.search_combo.setEditText("x"); window.search_action.trigger()
    assert window.model.rowCount() == 0
    assert window.queue_panel.objectName() == "queuePanel"


def test_enter_restarts_search_while_running(qtbot, window):
    window.search_combo.setEditText("one"); window.search_action.trigger()
    window.search_combo.setEditText("two")
    window.search_combo.lineEdit().returnPressed.emit()
    assert window.bridge.queries == ["one", "two"]
    assert window.bridge.cancelled == 1
    assert window.search_action.text() == "Ferma"


def test_filter_combos_follow_new_packs(qtbot, window):
    window.bridge.packs_found.emit([pack(net="A", cat="Film")])
    window.bridge.packs_found.emit([pack(net="B", cat="Serie")])
    items = lambda c: [c.itemText(i) for i in range(c.count())]
    assert items(window.network_combo) == ["Tutte", "A", "B"]
    assert items(window.category_combo) == ["Tutte", "Film", "Serie"]
    window.network_combo.setCurrentText("B")
    assert window.proxy.rowCount() == 1
    window.bridge.packs_found.emit([pack(net="C")])
    assert window.network_combo.currentText() == "B"


def test_large_streaming_results_stay_fast_and_sorted(qtbot, window):
    import time
    window.results_view.horizontalHeader().setSortIndicator(3, Qt.DescendingOrder)
    window.search_combo.setEditText("x"); window.search_action.trigger()
    t0 = time.time()
    for b in range(40):
        window.bridge.packs_found.emit(
            [pack(num=b * 1000 + i, name=f"f{b}-{i}.mkv") for i in range(1000)])
    window.bridge.search_finished.emit()
    assert time.time() - t0 < 3
    f = window.proxy
    assert f.rowCount() == 40000
    assert f.index(0, 3).data() == "39999" and f.index(39999, 3).data() == "0"


def test_selection_follows_pack_when_batch_sorts_ahead(qtbot, window):
    window.results_view.horizontalHeader().setSortIndicator(3, Qt.AscendingOrder)
    mine = pack(num=50, name="mine.mkv")
    window.bridge.packs_found.emit([pack(num=40), mine, pack(num=60)])
    view = window.results_view
    view.selectRow(1)
    assert window.proxy.mapToSource(view.currentIndex()).row() == 1
    window.bridge.packs_found.emit([pack(num=1), pack(num=2), pack(num=3)])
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
    window.search_combo.setEditText("x"); window.search_action.trigger()
    assert window.empty_state() == "Ricerca in corso…"


def test_empty_state_no_results_message(qtbot, window):
    window.search_combo.setEditText("883 la serie"); window.search_action.trigger()
    window.bridge.list_outcome.emit(ListOutcome("n", "c", True, 0))
    window.bridge.list_outcome.emit(ListOutcome("n", "d", False, 0, "timeout"))
    window.bridge.search_finished.emit()
    assert window.empty_state() == (
        "Nessun risultato per «883 la serie». Prova con meno parole o parole diverse.")
    assert window.statusBar().currentMessage() == (
        "Nessun risultato — liste: 1 risposte, 1 in errore")


def test_no_results_not_shown_while_searching(qtbot, window):
    window.search_combo.setEditText("x"); window.search_action.trigger()
    window.bridge.list_outcome.emit(ListOutcome("n", "c", True, 0))
    assert "Nessun risultato" not in window.empty_state()
    window.bridge.search_finished.emit()
    assert "Nessun risultato" in window.empty_state()
    window.search_action.trigger()          # new search: back to "in corso"
    assert window.empty_state() == "Ricerca in corso…"


def test_empty_state_hidden_with_results(qtbot, window):
    window.search_combo.setEditText("x"); window.search_action.trigger()
    window.bridge.packs_found.emit([pack()])
    assert window.empty_state() == ""
    assert window.empty_label.isHidden()
    window.bridge.search_finished.emit()
    assert window.empty_state() == ""


def test_empty_state_filters(qtbot, window):
    window.bridge.packs_found.emit([pack(name="alpha.mkv")])
    window.text_filter.setText("zzz")
    assert window.empty_state() == "Nessun risultato con questi filtri"
    window.text_filter.setText("")
    assert window.empty_state() == ""


def test_queue_title_counts(qtbot, window):
    from xdccmule.core.downloads import DownloadItem, State
    assert window.queue_title.text() == "Download — 0 attivi · 0 in coda · 0 completati"
    items = []
    for i, st in enumerate([State.DOWNLOADING, State.WAITING, State.BOT_QUEUE,
                            State.DONE, State.DONE]):
        it = DownloadItem(id=str(i), pack=pack(num=i), state=st, total=0)
        items.append(it)
    window.bridge.manager.items = lambda: items
    for it in items:
        window.bridge.item_changed.emit(it)
    assert window.queue_title.text() == "Download — 1 attivi · 2 in coda · 2 completati"


def test_columns_hide_and_persist(qtbot, window):
    saved = []
    window.bridge.save_settings = lambda: saved.append(list(window.bridge.settings.hidden_columns))
    hidden_list = window.bridge.settings.hidden_columns
    menu = window.build_columns_menu()
    acts = {a.text(): a for a in menu.actions()}
    assert not acts["File"].isEnabled()
    acts["Bot"].trigger()
    assert window.results_view.isColumnHidden(2)
    assert window.bridge.settings.hidden_columns is hidden_list
    assert hidden_list == ["Bot"] and saved == [["Bot"]]
    window.build_columns_menu().actions()[2].trigger()      # toggle back
    assert not window.results_view.isColumnHidden(2) and hidden_list == []


def test_apply_columns_ignores_file_and_unknown(qtbot, window):
    window.apply_columns(["File", "Rete", "Boh"])
    assert not window.results_view.isColumnHidden(0)
    assert window.results_view.isColumnHidden(5)


def test_toolbar_actions_exist(qtbot, window):
    from PySide6.QtWidgets import QToolBar
    tb = window.findChild(QToolBar)
    assert tb is not None and not tb.isMovable()
    assert {k for k in window.toolbar_actions} == {"search", "download", "settings",
                                                   "archive", "log"}
    assert all(not a.icon().isNull() for a in window.toolbar_actions.values())
    window.search_combo.setEditText("x"); window.toolbar_actions["search"].trigger()
    assert window.bridge.queries == ["x"]
    assert window.toolbar_actions["search"].text() == "Ferma"


# ---------------------------------------------------------------- v1.1 task 3
def test_no_inline_search_or_download_buttons(qtbot, window):
    from PySide6.QtWidgets import QPushButton
    assert window.centralWidget().findChildren(QPushButton) == []
    assert window.search_action is window.toolbar_actions["search"]
    assert window.download_action is window.toolbar_actions["download"]


def test_manual_stop_with_no_rows_shows_interrupted(qtbot, window):
    window.search_combo.setEditText("x"); window.search_action.trigger()
    assert window.empty_state() == "Ricerca in corso…"
    window.search_action.trigger()                    # Ferma
    assert window.empty_state() == "Ricerca interrotta"
    window.search_action.trigger()                    # new search resets it
    assert window.empty_state() == "Ricerca in corso…"


def test_start_search_resets_flags_before_clearing_model(qtbot, window):
    window.search_combo.setEditText("x"); window.search_action.trigger()
    window.bridge.search_finished.emit()              # finished, 0 rows: "Nessun risultato"
    seen = []
    window.model.modelReset.connect(lambda: seen.append(window._finished))
    window.search_combo.setEditText("y"); window.search_action.trigger()
    assert seen and seen == [False] * len(seen)


def test_ask_each_time_cancel_adds_nothing(qtbot, window, monkeypatch):
    window.bridge.settings.ask_each_time = True
    window.bridge.settings.download_dir = "/tmp/start"
    asked = []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory",
                        lambda *a, **k: asked.append(a) or "")
    window.bridge.packs_found.emit([pack()])
    window.results_view.selectRow(0)
    window.download_action.trigger()
    assert asked and window.bridge.manager.added == []
    assert "/tmp/start" in asked[0]


def test_ask_each_time_uses_chosen_dir(qtbot, window, monkeypatch):
    window.bridge.settings.ask_each_time = True
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: "/tmp/scelta")
    p = pack()
    window.bridge.packs_found.emit([p])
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
    window.bridge.packs_found.emit([p])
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
    assert window.toolbar_actions["settings"].shortcut().isEmpty()
    assert window.search_combo.minimumHeight() >= 32
