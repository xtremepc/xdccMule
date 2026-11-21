import os
import random

import pytest

from xdccmule.core.segments import (
    OVERLAP,
    Segment,
    join_in_place,
    overlap_matches,
    segment_path,
    split_for_new_source,
    stop_point,
)


def test_segment_path(tmp_path):
    p = tmp_path / "a.mkv.part"
    assert segment_path(p, 0) == p
    assert segment_path(p, 2) == tmp_path / "a.mkv.part.2"


def test_stop_point():
    assert stop_point(Segment(0, 0, 1000), 10**6) == 1000 + OVERLAP
    assert stop_point(Segment(0, 0, 1000), 1010) == 1010


def test_repeated_splits_cover_without_gaps():
    total = 100 * 1024 * 1024
    min_split = 1024 * 1024
    segs = [Segment(0, 0, total)]
    rnd = random.Random(1)
    while True:
        for s in segs:                       # simulate some progress
            s.received = min(s.end - s.start, s.received + rnd.randrange(0, 300_000))
        new = split_for_new_source(segs, min_split)
        if new is None:
            break
        segs.append(new)
        assert len(segs) < 1000
    segs.sort(key=lambda s: s.start)
    assert segs[0].start == 0 and segs[-1].end == total
    for a, b in zip(segs, segs[1:]):
        assert a.end == b.start
    assert len(segs) > 2
    assert sorted(s.index for s in segs) == list(range(len(segs)))
    assert split_for_new_source([Segment(0, 0, 10)], 8) is None


def test_split_new_segment_fields():
    segs = [Segment(0, 0, 1000, received=200), Segment(1, 1000, 1500)]
    new = split_for_new_source(segs, 100)
    assert (new.index, new.start, new.end) == (2, 600, 1000)   # half of the missing 800
    assert segs[0].end == 600


def _write_parts(tmp_path, payload, bounds):
    part0 = tmp_path / "f.part"
    segs = []
    for i, (s, e) in enumerate(bounds):
        stop = min(e + OVERLAP, len(payload))
        segment_path(part0, i).write_bytes(payload[s:stop])
        segs.append(Segment(i, s, e, received=stop - s, state="done"))
    return part0, segs


def test_join_identical_to_original_in_place(tmp_path):
    payload = os.urandom(500_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 150_000), (150_000, 320_000), (320_000, 500_000)])
    inode = part0.stat().st_ino
    join_in_place(part0, segs, len(payload))
    assert part0.read_bytes() == payload
    assert part0.stat().st_ino == inode               # the .part itself: no second copy
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.part"]


def test_join_pieces_out_of_order(tmp_path):
    payload = os.urandom(400_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 100_000), (300_000, 400_000), (100_000, 300_000)])
    for i, s in enumerate(segs):                      # index 1 covers the tail, 2 the middle
        s.index = i
    join_in_place(part0, segs, len(payload))
    assert part0.read_bytes() == payload


def test_join_rejects_gap_without_touching_files(tmp_path):
    payload = os.urandom(300_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 100_000), (110_000, 300_000)])
    before = part0.read_bytes()
    with pytest.raises(ValueError):
        join_in_place(part0, segs, len(payload))
    assert segment_path(part0, 1).exists()
    assert part0.read_bytes() == before


def test_join_rejects_duplicate_coverage(tmp_path):
    payload = os.urandom(300_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 200_000), (100_000, 300_000)])
    with pytest.raises(ValueError):
        join_in_place(part0, segs, len(payload))


def test_join_rejects_short_file(tmp_path):
    payload = os.urandom(300_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 100_000), (100_000, 300_000)])
    segment_path(part0, 1).write_bytes(payload[100_000:200_000])
    before = part0.read_bytes()
    with pytest.raises(ValueError):
        join_in_place(part0, segs, len(payload))
    assert part0.read_bytes() == before


def test_join_failure_mid_append_then_retry(tmp_path, monkeypatch):
    """A write error while appending: the pieces stay, the .part holds only right bytes,
    and joining again gives the original file."""
    import xdccmule.core.segments as segments_mod
    payload = os.urandom(600_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 200_000), (200_000, 400_000), (400_000, 600_000)])
    real = segments_mod._append_range
    calls = []

    def failing(out, src, length):
        calls.append(length)
        if len(calls) == 2:
            with open(src, "rb") as f:
                out.write(f.read(1000))               # half written, then the disk is full
            raise OSError(28, "No space left on device")
        return real(out, src, length)

    monkeypatch.setattr(segments_mod, "_append_range", failing)
    with pytest.raises(OSError):
        join_in_place(part0, segs, len(payload))
    assert segment_path(part0, 1).exists() and segment_path(part0, 2).exists()
    got = part0.read_bytes()
    assert got == payload[:len(got)]                  # never wrong bytes
    monkeypatch.setattr(segments_mod, "_append_range", real)
    join_in_place(part0, segs, len(payload))
    assert part0.read_bytes() == payload
    assert not segment_path(part0, 1).exists() and not segment_path(part0, 2).exists()


def test_overlap_matches_true_false(tmp_path):
    payload = os.urandom(400_000)
    part0, segs = _write_parts(tmp_path, payload, [(0, 200_000), (200_000, 400_000)])
    f0, f1 = part0, segment_path(part0, 1)
    assert overlap_matches(f0, segs[0], f1, segs[1]) is True
    bad = bytearray(f1.read_bytes())
    bad[100] ^= 0xFF
    f1.write_bytes(bytes(bad))
    assert overlap_matches(f0, segs[0], f1, segs[1]) is False


def test_overlap_matches_true_when_no_overlap_available(tmp_path):
    payload = os.urandom(1000)
    part0 = tmp_path / "f.part"
    part0.write_bytes(payload[:500])
    segment_path(part0, 1).write_bytes(payload[500:])
    a, b = Segment(0, 0, 500, received=500), Segment(1, 500, 1000, received=500)
    assert overlap_matches(part0, a, segment_path(part0, 1), b) is True
