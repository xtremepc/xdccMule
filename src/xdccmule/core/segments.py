"""File segments for multi-source downloads: pure helpers, no I/O loop, no Qt."""
from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass, field
from pathlib import Path

OVERLAP = 64 * 1024
MIN_SPLIT = 8 * 1024 * 1024
CHUNK = 1024 * 1024


@dataclass
class Segment:
    index: int
    start: int
    end: int                  # exclusive
    received: int = 0         # bytes written to the segment's file (overlap included)
    source: str = ""          # source key "network/bot/#n"
    state: str = "pending"    # pending|active|done|verified|failed
    # who wrote the file, in order: (source key, absolute position it started writing at)
    writers: list[tuple[str, int]] = field(default_factory=list)
    speed: float = 0          # bytes/s while active; display only, kept up to date by the run


def segment_path(part0: Path, index: int) -> Path:
    return part0 if index == 0 else part0.with_name(part0.name + f".{index}")


def split_for_new_source(segments: list[Segment], min_split: int = MIN_SPLIT) -> Segment | None:
    """Shorten the unfinished segment with the most missing bytes to half of what
    is missing and return the new segment covering the cut-off tail."""
    best: Segment | None = None
    best_missing = 0
    for s in segments:
        missing = s.end - (s.start + s.received)
        if missing > best_missing:
            best, best_missing = s, missing
    if best is None or best_missing < 2 * min_split:
        return None
    mid = best.start + best.received + best_missing // 2
    new = Segment(index=max(s.index for s in segments) + 1, start=mid, end=best.end)
    best.end = mid
    return new


def stop_point(seg: Segment, total: int) -> int:
    return min(seg.end + OVERLAP, total)


def _read_at(path: Path, offset: int, length: int) -> bytes:
    with open(path, "rb") as f:
        f.seek(offset)
        return f.read(length)


def overlap_matches(prev_file: Path, prev: Segment, next_file: Path, next_: Segment) -> bool:
    """True if the bytes both files hold in the overlap zone starting at next_.start agree
    (also True when there is no overlap to compare)."""
    end = min(prev.start + prev.received, next_.start + OVERLAP, next_.start + next_.received)
    length = end - next_.start
    if length <= 0:
        return True
    a = _read_at(prev_file, next_.start - prev.start, length)
    b = _read_at(next_file, 0, length)
    return len(a) == len(b) == length and a == b


def _validate(part0: Path, segments: list[Segment], total: int) -> list[Segment]:
    """The pieces in file order; ValueError unless they cover ``[0, total)`` exactly once,
    piece 0 (the ``.part``) first, every file holding at least its piece."""
    ordered = sorted(segments, key=lambda s: s.start)
    pos = 0
    for s in ordered:
        if s.start != pos or s.end <= s.start:
            raise ValueError(f"segments do not cover the file at byte {pos}")
        f = segment_path(part0, s.index)
        if not f.exists() or f.stat().st_size < s.end - s.start:
            raise ValueError(f"segment {s.index} file is missing or too short")
        pos = s.end
    if pos != total:
        raise ValueError(f"segments cover {pos} bytes, expected {total}")
    if not ordered or ordered[0].index != 0:
        raise ValueError("the first segment is not the .part")
    return ordered


def _append_range(out, src: Path, length: int) -> None:
    """Append the first ``length`` bytes of ``src`` to ``out``."""
    with open(src, "rb") as f:
        while length > 0:
            chunk = f.read(min(CHUNK, length))
            if not chunk:
                raise ValueError(f"{src.name} ended early")
            out.write(chunk)
            length -= len(chunk)


def join_in_place(part0: Path, segments: list[Segment], total: int) -> None:
    """Join the pieces into the ``.part`` itself (no second copy of the file): cut it at
    the end of piece 0, append bytes ``[start, end)`` of every other piece in order, then
    delete the ``.part.<n>`` files. Blocking: run it in a thread.

    Raises ValueError (coverage, short files: nothing touched) or OSError. On a failure
    the ``.part`` holds a correct prefix of the file and every piece is still on disk, so
    joining again starts over from the cut."""
    ordered = _validate(part0, segments, total)
    with open(part0, "r+b") as out:
        out.truncate(ordered[0].end)
        out.seek(ordered[0].end)
        for s in ordered[1:]:
            _append_range(out, segment_path(part0, s.index), s.end - s.start)
        out.flush()
        os.fsync(out.fileno())
    if part0.stat().st_size != total:
        raise ValueError("joined file has the wrong size")
    for s in ordered[1:]:
        with contextlib.suppress(OSError):
            segment_path(part0, s.index).unlink(missing_ok=True)
