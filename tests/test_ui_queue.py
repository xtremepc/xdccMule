from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QDesktopServices

from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.search import Pack
from xdccmule.core.settings import Settings
from xdccmule.ui.log_page import LogPage
from xdccmule.ui.main_window import MainWindow
from xdccmule.ui.queue_model import QueueModel, format_eta, format_size, format_speed


def item(id="a", state=State.WAITING, total=0, received=0, speed=0.0, **kw):
    p = Pack("Rete", "#c", "Film", "Bot", 1, "700M", 700_000_000, "file.mkv", False)
    return DownloadItem(id=id, pack=p, state=state, total=total, received=received,
                        speed=speed, **kw)


def test_queue_texts(qtbot):
    m = QueueModel(); m.upsert(item(state=State.BOT_QUEUE, queue_position=2))
    assert [m.headerData(i, Qt.Horizontal) for i in range(7)] == [
        "File", "Dimensione", "Avanzamento", "Velocità", "Tempo mancante", "Stato", "Fonti"]
    assert m.index(0, 5).data() == "in coda dal bot (posizione 2)"
    m.upsert(item(id="b", state=State.ERROR, error="bot assente"))
    assert m.index(1, 5).data() == "errore: bot assente"
    m.upsert(item(id="c", state=State.DOWNLOADING, total=1000, received=420))
    assert m.index(2, 2).data() == "42%"
    assert m.index(2, 0).data() == "file.mkv"


def test_upsert_updates_same_row(qtbot):
    m = QueueModel(); m.upsert(item(state=State.WAITING))
    m.upsert(item(state=State.DOWNLOADING, total=100, received=50))
    assert m.rowCount() == 1
    assert m.index(0, 2).data() == "50%"
    assert m.item_at(0).state == State.DOWNLOADING


def test_remove_row(qtbot):
    m = QueueModel(); m.upsert(item(id="a")); m.upsert(item(id="b"))
    m.remove("a"); m.remove("zzz")
    assert m.rowCount() == 1 and m.item_at(0).id == "b"


def test_formatting():
    assert format_speed(1_200_000) == "1,1 MB/s"
    assert format_speed(0) == "—"
    assert format_size(1_500_000_000) == "1,4 GB"
    assert format_eta(200) == "3 min 20 s"
    assert format_eta(45) == "45 s"
    assert format_eta(3900) == "1 h 05 min"
    assert format_eta(None) == "—"


class QFakeManager:
    def __init__(self, items=()):
        self._items = list(items); self.calls = []; self.added = []
    def items(self): return list(self._items)
    def add(self, p, dest_dir=None): self.added.append(p)
    def stop(self, id): self.calls.append(("stop", id))
    def resume(self, id): self.calls.append(("resume", id))
    def remove(self, id, delete_partial=False):
        self.calls.append(("remove", id, delete_partial))
        self._items = [i for i in self._items if i.id != id]


class QFakeBridge(QObject):
    packs_found = Signal(int, list)
    list_outcome = Signal(int, object)
    search_finished = Signal(int)
    item_changed = Signal(object)
    item_done = Signal(object)
    networks_changed = Signal()
    log = Signal(str)
    news_ready = Signal(object)
    news_failed = Signal(str)

    def __init__(self, items=(), download_dir="/tmp/dl"):
        super().__init__()
        self.manager = QFakeManager(items)
        self.settings = Settings(download_dir=download_dir, history=[])
        self.settings_path = None
        self.backlog: list[str] = []
    def start_search(self, q): return 1
    def cancel_search(self): pass
    def refresh_news(self): pass
    def connected_networks(self): return 0
    def list_count(self): return 0
    def save_settings(self): pass
    def drain_log_backlog(self):
        lines, self.backlog = self.backlog, []
        return lines


def make_window(qtbot, items=()):
    w = MainWindow(QFakeBridge(items)); qtbot.addWidget(w); w.show()
    w.show_page("download")
    return w


def enabled(menu):
    return {a.text(): a.isEnabled() for a in menu.actions() if a.text()}


def test_populates_and_follows_item_changed(qtbot):
    w = make_window(qtbot, [item(id="a")])
    assert w.queue_model.rowCount() == 1
    w.bridge.manager._items.append(item(id="b"))
    w.bridge.item_changed.emit(item(id="b", state=State.DOWNLOADING))
    assert w.queue_model.rowCount() == 2
    # unknown (removed) id is not re-added
    w.bridge.item_changed.emit(item(id="gone"))
    assert w.queue_model.rowCount() == 2


def test_menu_actions_by_state(qtbot, tmp_path):
    final = tmp_path / "f.mkv"; final.write_text("x")
    done = item(id="d", state=State.DONE, final_file=str(final))
    err = item(id="e", state=State.ERROR)
    w = make_window(qtbot, [done, err])
    m = enabled(w.build_queue_menu([done]))
    assert m["Apri file"] and not m["Ferma"] and not m["Riprendi"] and not m["Riprova"]
    assert not m["Rimuovi ed elimina file parziale"]
    m = enabled(w.build_queue_menu([err]))
    assert m["Riprova"] and not m["Ferma"] and not m["Apri file"]
    assert m["Rimuovi ed elimina file parziale"]
    dl = item(id="x", state=State.DOWNLOADING)
    m = enabled(w.build_queue_menu([dl]))
    assert m["Ferma"] and not m["Riprendi"]
    st = item(id="s", state=State.STOPPED)
    assert enabled(w.build_queue_menu([st]))["Riprendi"]


def test_actions_apply_and_remove_row(qtbot):
    a = item(id="a", state=State.DOWNLOADING); b = item(id="b", state=State.STOPPED)
    w = make_window(qtbot, [a, b])
    menu = w.build_queue_menu([a, b])
    for act in menu.actions():
        if act.text() in ("Ferma", "Riprendi") and act.isEnabled():
            act.trigger()
    assert w.bridge.manager.calls == [("stop", "a"), ("resume", "b")]
    for act in w.build_queue_menu([a]).actions():
        if act.text() == "Rimuovi ed elimina file parziale":
            act.trigger()
    assert w.bridge.manager.calls[-1] == ("remove", "a", True)
    assert w.queue_model.rowCount() == 1
    w.bridge.item_changed.emit(a)           # late event: stays removed
    assert w.queue_model.rowCount() == 1


def test_open_file_and_folder(qtbot, tmp_path, monkeypatch):
    urls = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: urls.append(u.toLocalFile()) or True)
    final = tmp_path / "f.mkv"; final.write_text("x")
    done = item(id="d", state=State.DONE, final_file=str(final))
    part = item(id="p", state=State.STOPPED, part_file=str(tmp_path / "sub" / "p.part"))
    none = item(id="n", state=State.WAITING)
    w = make_window(qtbot, [done, part, none])
    def trigger(it, text):
        for act in w.build_queue_menu([it]).actions():
            if act.text() == text:
                act.trigger()
    trigger(done, "Apri file"); trigger(done, "Apri cartella")
    trigger(part, "Apri cartella"); trigger(none, "Apri cartella")
    assert urls == [str(final), str(tmp_path), str(tmp_path / "sub"), "/tmp/dl"]


def test_log_page_caps_lines(qtbot):
    lw = LogPage(); qtbot.addWidget(lw)
    for i in range(5100):
        lw.append(f"riga {i}")
    assert lw.text.document().blockCount() == 5000
    assert lw.text.toPlainText().splitlines()[-1].endswith("riga 5099")
    assert lw.text.toPlainText().splitlines()[-1].startswith("[")
    lw.clear_button.click()
    assert lw.text.toPlainText() == ""


def test_log_lines_from_before_the_window_are_shown(qtbot):
    b = QFakeBridge()
    b.backlog = ["coda salvata illeggibile"]
    w = MainWindow(b); qtbot.addWidget(w)
    assert "coda salvata illeggibile" in w.log_page.text.toPlainText()
    assert b.backlog == []


def test_waiting_with_retry_shows_the_reason(qtbot):
    m = QueueModel()
    m.upsert(item(state=State.WAITING, error="nuovo tentativo tra 30 s (1/3): trasferimento interrotto"))
    assert m.index(0, 5).data() == "in attesa: nuovo tentativo tra 30 s (1/3): trasferimento interrotto"
    m.upsert(item(id="b", state=State.WAITING))
    assert m.index(1, 5).data() == "in attesa"


def test_log_menu_enabled_and_buffers_before_open(qtbot):
    w = make_window(qtbot)
    w.bridge.log.emit("ciao")
    act = w.tool_actions["Registro…"]
    assert act.isEnabled()
    act.trigger()
    assert w.log_page.isVisible() and "ciao" in w.log_page.text.toPlainText()
    assert w.current_page() == "registro"
    first = w.log_page
    act.trigger()
    assert w.log_page is first and w.current_page() == "registro"


def test_progress_delegate_text_legible_light_and_dark(qtbot):
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QStyleOptionViewItem
    from xdccmule.ui.pieces_delegate import PiecesDelegate
    from xdccmule.ui.theme import apply_theme
    app = QApplication.instance()
    for theme in ("light", "dark"):
        apply_theme(app, theme)
        try:
            for received in (0, 100):         # text over the empty / the filled part
                m = QueueModel()
                m.upsert(item(state=State.DOWNLOADING, total=100, received=received))
                img = QImage(160, 26, QImage.Format_ARGB32); img.fill(QColor("#888888"))
                opt = QStyleOptionViewItem(); opt.rect = img.rect()
                p = QPainter(img)
                PiecesDelegate().paint(p, opt, m.index(0, 2))
                p.end()
                lights = [img.pixelColor(x, y).lightnessF()
                          for x in range(60, 100) for y in range(6, 20)]
                assert max(lights) - min(lights) > 0.3, (theme, received)
        finally:
            apply_theme(app, "system")


# ---------------------------------------------------------------- multi-source
def multi_item(**kw):
    from xdccmule.core.segments import Segment
    p2 = Pack("Rete", "#altro", "Film", "Bot2", 7, "700M", 700_000_000, "file.mkv", False)
    segs = [Segment(0, 0, 4_000_000, 4_000_000, "Rete/Bot/#1", "done"),
            Segment(1, 4_000_000, 9_000_000, 1_000_000, "Rete/Bot2/#7", "active"),
            Segment(2, 9_000_000, 12_000_000, 0, "Rete/Bot/#1", "active")]
    segs[1].speed = 1_200_000
    it = item(state=State.DOWNLOADING, total=12_000_000, received=5_000_000, **kw)
    it.segments = segs
    it.sources = [it.pack, p2]
    return it


def test_sources_column_text(qtbot):
    m = QueueModel()
    m.upsert(item(id="s"))
    m.upsert(multi_item(id="m"))
    assert m.headerData(6, Qt.Horizontal) == "Fonti"
    assert m.index(0, 6).data() == "1"
    assert m.index(1, 6).data() == "2 (2 attive)"
    one = multi_item(id="u")
    one.segments[2].state = "done"
    m.upsert(one)
    assert m.index(2, 6).data() == "2 (1 attiva)"


def test_sources_tooltip_lists_segments(qtbot):
    m = QueueModel()
    m.upsert(multi_item(id="m"))
    tip = m.index(0, 0).data(Qt.ToolTipRole)
    lines = tip.splitlines()
    assert len(lines) == 3
    assert lines[0] == "0 B–3,8 MB · Bot su #c (Rete) · completato · —"
    assert "Bot2 su #altro (Rete) · in corso · 1,1 MB/s" in lines[1]
    assert m.index(0, 6).data(Qt.ToolTipRole) == tip
    m.upsert(item(id="s"))
    assert m.index(1, 0).data(Qt.ToolTipRole) is None


def test_failed_source_text_uses_known_sources():
    from xdccmule.ui.queue_model import failed_source_text
    it = multi_item(id="m")
    assert failed_source_text(it, "Rete/Bot2/#7: contenuto diverso") == \
        "Bot2 su Rete (#7): contenuto diverso"
    assert failed_source_text(it, "strano") == "strano"


# ---------------------------------------------------------------- sources panel
def test_panel_follows_selection_and_updates(qtbot):
    from PySide6.QtWidgets import QHeaderView
    from xdccmule.ui.sources_panel import SourcesPanel
    it = multi_item(id="m")
    it.failed_sources = ["Rete/Bot3/#9: bot assente"]
    single = item(id="z")
    w = make_window(qtbot, [it, single])
    menu = w.build_queue_menu([it])
    assert enabled(menu)["Dettagli fonti…"]
    assert not enabled(w.build_queue_menu([single]))["Dettagli fonti…"]
    p = w.sources_panel
    assert isinstance(p, SourcesPanel) and w.queue_view.isAncestorOf(p) is False
    assert p.empty_label.text() == "Seleziona un download per vederne le fonti"
    assert p.empty_label.isVisibleTo(w) and not p.table.isVisibleTo(w)
    w.queue_view.selectRow(0)
    assert p.item.id == "m" and p.table.isVisibleTo(w) and not p.empty_label.isVisibleTo(w)
    assert p.table.rowCount() == 3
    assert [p.table.horizontalHeaderItem(i).text() for i in range(9)] == [
        "Pezzo", "Da", "A", "Fonte", "Canale", "Rete", "Stato", "Velocità", "Ricevuto"]
    assert p.table.item(1, 3).text() == "Bot2"
    assert p.table.item(1, 6).text() == "in corso"
    assert p.failed.count() == 1 and p.failed.isVisibleTo(w) and not p.hint.isVisibleTo(w)
    assert p.failed.item(0).text() == "Bot3 su Rete (#9): bot assente"
    hdr = p.table.horizontalHeader()
    assert hdr.sectionResizeMode(3) == QHeaderView.Interactive and hdr.stretchLastSection()
    assert hdr.sectionResizeMode(4) == QHeaderView.ResizeToContents
    it.segments[1].state = "done"; it.segments[1].received = 5_000_000
    w.bridge.item_changed.emit(it)
    assert p.table.item(1, 6).text() == "completato"
    w.bridge.item_changed.emit(item(id="other"))        # another id: panel unchanged
    assert p.item.id == "m"
    w.queue_view.selectRow(1)
    assert not p.failed.isVisibleTo(w) and not p.failed_label.isVisibleTo(w)
    assert p.item.id == "z" and p.table.rowCount() == 0   # single source: no pieces
    assert not p.table.isVisibleTo(w)
    assert p.hint.text() == "Scaricato da una sola fonte: Bot su #c (Rete)"
    assert p.failed.maximumHeight() <= 60
    w.queue_view.clearSelection()
    assert p.item is None and p.empty_label.isVisibleTo(w)


def test_panel_follows_item_not_row_after_removals(qtbot):
    a, b = multi_item(id="a"), multi_item(id="b")
    w = make_window(qtbot, [a, b])
    w.queue_view.selectRow(1)
    assert w.sources_panel.item.id == "b"
    w.download_page._remove(a, False)                          # row of "b" shifts to 0
    assert w.sources_panel.item.id == "b"
    w.download_page._remove(b, False)
    assert w.sources_panel.item is None
    assert w.sources_panel.empty_label.isVisibleTo(w)


def test_remove_without_selection_clears_panel(qtbot):
    it = multi_item(id="m")
    w = make_window(qtbot, [it])
    w.sources_panel.show_item(it)
    w.download_page._remove(it, False)
    assert w.sources_panel.item is None


def test_details_entry_selects_row_and_focuses_panel(qtbot):
    a, b = multi_item(id="a"), multi_item(id="b")
    w = make_window(qtbot, [a, b])
    w.show_sources(b)
    assert w.sources_panel.item.id == "b"
    assert [i.id for i in w.download_page._selected_items()] == ["b"]
    assert w.sources_panel.table.hasFocus() or w.sources_panel.isAncestorOf(
        w.focusWidget())
