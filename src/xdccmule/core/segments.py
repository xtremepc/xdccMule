"""File segments for multi-source downloads: pure helpers, no I/O loop, no Qt."""
from __future__ import annotations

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


def assemble(part0: Path, segments: list[Segment], dest: Path, total: int) -> None:
    """Concatenate bytes [start, end) of every segment into ``dest`` and delete the
    ``.part.<n>`` files (n >= 1). Raises ValueError if coverage is wrong."""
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
    try:
        with open(dest, "wb") as out:
            for s in ordered:
                left = s.end - s.start
                with open(segment_path(part0, s.index), "rb") as src:
                    while left > 0:
                        chunk = src.read(min(CHUNK, left))
                        if not chunk:
                            raise ValueError(f"segment {s.index} ended early")
                        out.write(chunk)
                        left -= len(chunk)
        if dest.stat().st_size != total:
            raise ValueError("assembled file has the wrong size")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    for s in ordered:
        if s.index >= 1:
            segment_path(part0, s.index).unlink(missing_ok=True)
