import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QStyleOptionViewItem

from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.search import Pack
from xdccmule.core.segments import Segment
from xdccmule.ui.filetypes import file_kind
from xdccmule.ui.icons import icon_for_kind
from xdccmule.ui.pieces_delegate import PiecesDelegate, piece_spans
from xdccmule.ui.queue_model import QueueModel


def mk(state=State.DOWNLOADING, total=1000, received=0, segs=(), id="a"):
    p = Pack("Rete", "#c", "Film", "Bot", 1, "1K", 1000, "f.mkv", False)
    it = DownloadItem(id=id, pack=p, state=state, total=total, received=received)
    it.segments = list(segs)
    return it


@pytest.mark.parametrize("name,kind", [
    ("a.MKV", "video"), ("a.mp4", "video"), ("a.ts", "video"), ("a.mp3", "audio"),
    ("a.flac", "audio"), ("a.rar", "archive"), ("a.zip", "archive"),
    ("a.part01.rar", "archive"), ("a.r07", "archive"), ("a.7z", "archive"),
    ("a.pdf", "document"), ("a.srt", "document"), ("a.cbz", "document"),
    ("a.exe", "program"), ("a.iso", "program"), ("a.dmg", "program"),
    ("a.xyz", "other"), ("noext", "other"), ("", "other")])
def test_file_kind(name, kind):
    assert file_kind(name) == kind


def test_icons_for_all_kinds(qtbot):
    for k in ("video", "audio", "archive", "document", "program", "other"):
        ic = icon_for_kind(k)
        assert not ic.isNull() and not ic.pixmap(16, 16).isNull()


def test_spans_single_source():
    assert piece_spans(mk(total=0)) == []
    assert piece_spans(mk(state=State.DONE, received=1000)) == [(0.0, 1.0, "done")]
    assert piece_spans(mk(received=0)) == [(0.0, 1.0, "missing")]
    assert piece_spans(mk(received=420)) == [(0.0, 0.42, "incoming"), (0.42, 1.0, "missing")]


def test_spans_segments_unordered_split_merged():
    segs = [Segment(2, 900, 1000, 0, "k", "active"),
            Segment(0, 0, 400, 400, "k", "verified"),
            Segment(3, 600, 900, 0, "k", "pending"),
            Segment(1, 400, 600, 100, "k", "active"),
            Segment(4, 0, 0, 0, "k", "pending")]
    segs.insert(0, Segment(5, 400, 600, 0, "k", "failed"))   # duplicate range: harmless
    spans = piece_spans(mk(segs=segs, received=500))
    assert spans[0] == (0.0, 0.4, "done")
    assert spans[1] == (0.4, 0.5, "incoming")
    assert spans[-1][2] == "missing" and spans[-1][1] == 1.0
    assert all(a[1] <= b[0] + 1e-9 for a, b in zip(spans, spans[1:]))
    assert all(a[2] != b[2] or a[1] < b[0] - 1e-9 for a, b in zip(spans, spans[1:]))


def test_spans_clamp_received_to_segment():
    segs = [Segment(0, 0, 500, 564, "k", "done"), Segment(1, 500, 1000, 0, "k", "pending")]
    assert piece_spans(mk(segs=segs)) == [(0.0, 0.5, "done"), (0.5, 1.0, "missing")]


def test_delegate_paints_on_image(qtbot):
    segs = [Segment(0, 0, 400, 400, "k", "done"), Segment(1, 400, 1000, 100, "k", "active")]
    m = QueueModel(); m.upsert(mk(segs=segs, received=500)); m.upsert(mk(total=0, id="b"))
    m.upsert(mk(state=State.DONE, received=1000, id="c"))
    d = PiecesDelegate()
    for row in range(3):
        img = QImage(200, 24, QImage.Format_ARGB32)
        img.fill(QColor("white"))
        p = QPainter(img)
        opt = QStyleOptionViewItem()
        opt.rect = img.rect()
        d.paint(p, opt, m.index(row, 2))
        p.end()
    # first row, drawn last on a fresh image: green at the left, blue after the done part
    img = QImage(200, 24, QImage.Format_ARGB32); img.fill(QColor("white"))
    p = QPainter(img); opt = QStyleOptionViewItem(); opt.rect = img.rect()
    d.paint(p, opt, m.index(0, 2)); p.end()
    assert QColor(img.pixel(10, 3)) == QColor("#3cb371")
    assert QColor(img.pixel(85, 3)) == QColor("#3d7eff")


def test_queue_and_results_have_type_icons(qtbot):
    from xdccmule.ui.results_model import ResultsModel
    m = QueueModel(); m.upsert(mk())
    assert not m.index(0, 0).data(Qt.DecorationRole).isNull()
    assert m.index(0, 1).data(Qt.DecorationRole) is None
    r = ResultsModel(); r.append([Pack("R", "#c", "Film", "B", 1, "1K", 1000, "a.mp3", False)])
    assert not r.index(0, 0).data(Qt.DecorationRole).isNull()


def test_text_colour_contrasts_with_each_fill():
    from xdccmule.ui.pieces_delegate import DONE, INCOMING, _luminance, text_color_on
    for fill in (DONE, INCOMING):
        t = text_color_on(fill)
        lf, lt = _luminance(fill), _luminance(t)
        assert (max(lf, lt) + 0.05) / (min(lf, lt) + 0.05) >= 4.5
    assert text_color_on(DONE).lightness() < 100          # dark text on green


def test_finished_segment_is_fully_done():
    segs = [Segment(0, 0, 500, 100, "k", "done"), Segment(1, 500, 1000, 0, "k", "verified")]
    assert piece_spans(mk(segs=segs)) == [(0.0, 1.0, "done")]
