from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest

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
    assert f.index(0, 1).data() == "2.3G"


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
    def __init__(self): self.added = []
    def add(self, p): self.added.append(p)
    def items(self): return []


class FakeBridge(QObject):
    packs_found = Signal(list)
    list_outcome = Signal(object)
    search_finished = Signal()
    item_changed = Signal(object)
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
    window.download_button.click()
    assert window.bridge.manager.added == [p]


def test_status_bar_counts(qtbot, window):
    b = window.bridge
    b.list_outcome.emit(ListOutcome("n", "c", True, 3))
    b.list_outcome.emit(ListOutcome("n", "d", True, 2))
    b.list_outcome.emit(ListOutcome("n", "e", False, 0, "timeout"))
    b.packs_found.emit([pack(num=i) for i in range(5)])
    assert window.statusBar().currentMessage() == "Liste: 2 risposte, 1 in errore — 5 risultati"


def test_search_toggle_and_empty(qtbot, window):
    window.search_button.click()
    assert window.bridge.queries == []
    window.search_combo.setEditText("the")
    window.search_button.click()
    assert window.bridge.queries == ["the"]
    assert window.search_button.text() == "Ferma"
    window.search_button.click()
    assert window.bridge.cancelled == 1
    window.bridge.search_finished.emit()
    assert window.search_button.text() == "Cerca"
    assert window.bridge.settings.history[0] == "the"


def test_new_search_clears_results(qtbot, window):
    window.bridge.packs_found.emit([pack()])
    window.search_combo.setEditText("x"); window.search_button.click()
    assert window.model.rowCount() == 0
    assert window.queue_panel.objectName() == "queuePanel"


def test_enter_restarts_search_while_running(qtbot, window):
    window.search_combo.setEditText("one"); window.search_button.click()
    window.search_combo.setEditText("two")
    window.search_combo.lineEdit().returnPressed.emit()
    assert window.bridge.queries == ["one", "two"]
    assert window.bridge.cancelled == 1
    assert window.search_button.text() == "Ferma"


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
    window.search_combo.setEditText("x"); window.search_button.click()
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
    window.download_button.click()
    assert window.bridge.manager.added == [mine]
