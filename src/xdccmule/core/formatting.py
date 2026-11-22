"""Italian texts for sizes, speeds, times and download states (no Qt).

Shared by the desktop tables (ui/) and the web serialization (web/serialize.py), so both
show exactly the same strings.
"""
from __future__ import annotations

import re
from datetime import datetime

from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.models import Channel

UNKNOWN = "—"
_UNITS = ("KB", "MB", "GB", "TB")
# states counted as at work (status bar "download attivi", queue title). UPLOADING is
# one of them, though a copy holds no download slot (copies have their own limit)
ACTIVE = {State.CONNECTING, State.REQUESTED, State.BOT_QUEUE, State.DOWNLOADING, State.UPLOADING}
SEGMENT_STATES = {"pending": "in attesa", "active": "in corso", "done": "completato",
                  "verified": "verificato", "failed": "fallito"}


# ---------------------------------------------------------------------- numbers
def format_size(n: int | float) -> str:
    """Base 1024, decimal comma; one decimal below 10, none from 10 up."""
    if n < 1024:
        return f"{int(max(n, 0))} B"
    value = float(n)
    unit = 0
    value /= 1024
    while (round(value, 1) >= 1000 or round(value) >= 1000) and unit < len(_UNITS) - 1:
        value /= 1024
        unit += 1
    if round(value, 1) < 10:
        return f"{value:.1f}".replace(".", ",") + f" {_UNITS[unit]}"
    return f"{round(value)} {_UNITS[unit]}"


def format_speed(bps: float) -> str:
    return UNKNOWN if bps <= 0 else f"{format_size(bps)}/s"


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return UNKNOWN
    s = int(round(seconds))
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60:02d} min"
    if s >= 60:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s} s"


def status_line(speed: float, active: int, networks: int, lists_ok: int,
                lists_total: int | None) -> str:
    vel = format_speed(speed) if speed > 0 else "0 KB/s"
    downloads = "1 download attivo" if active == 1 else f"{active} download attivi"
    nets = "1 rete collegata" if networks == 1 else f"{networks} reti collegate"
    lists = "liste —" if lists_total is None else f"liste {lists_ok}/{lists_total}"
    return f"↓ {vel} · {downloads} · {nets} · {lists}"


# ---------------------------------------------------------------------- file kinds
_EXT = {
    "video": "mkv avi mp4 m4v mov wmv mpg mpeg ts",
    "audio": "mp3 flac aac ogg m4a wav",
    "archive": "rar zip 7z tar gz tgz bz2 xz",
    "document": "pdf epub mobi azw3 cbr cbz doc docx txt srt",
    "program": "exe dmg apk iso pkg msi",
}
_KIND = {ext: kind for kind, exts in _EXT.items() for ext in exts.split()}
_VOLUME = re.compile(r"\.(r\d{2,3}|part\d+\.rar)$", re.IGNORECASE)


def file_kind(filename: str) -> str:
    """video | audio | archive | document | program | other."""
    name = filename.strip().lower()
    if _VOLUME.search(name):
        return "archive"
    _, dot, ext = name.rpartition(".")
    return _KIND.get(ext, "other") if dot else "other"


# ---------------------------------------------------------------------- queue columns
def percent(it: DownloadItem) -> int:
    if it.state == State.DONE:
        return 100
    if it.total <= 0:
        return 0
    return max(0, min(100, int(it.received * 100 / it.total)))


def size_text(it: DownloadItem) -> str:
    size = it.total or it.pack.size_bytes
    return format_size(size) if size > 0 else (it.pack.size_text or UNKNOWN)


def speed_text(it: DownloadItem) -> str:
    if it.state == State.UPLOADING:
        return format_speed(it.upload_speed)
    return format_speed(it.speed) if it.state == State.DOWNLOADING else UNKNOWN


def eta_seconds(it: DownloadItem) -> float | None:
    if it.state == State.UPLOADING:
        if it.upload_speed > 0 and it.upload_total > 0:
            return max(0, it.upload_total - it.upload_sent) / it.upload_speed
        return None
    if it.state == State.DOWNLOADING and it.speed > 0 and it.total > 0:
        return (it.total - it.received) / it.speed
    return None


def upload_percent(it: DownloadItem) -> int:
    if it.upload_total <= 0:
        return 0
    return max(0, min(100, int(it.upload_sent * 100 / it.upload_total)))


def eta_text(it: DownloadItem) -> str:
    return format_eta(eta_seconds(it))


def state_text(it: DownloadItem) -> str:
    if it.state == State.UPLOADING:
        name = it.destination_name or it.destination
        if it.upload_waiting:                      # no free copy slot yet
            return f"copia su {name}: in attesa"
        return f"copia su {name} {upload_percent(it)}%"
    if it.state == State.BOT_QUEUE and it.queue_position is not None:
        return f"{it.state.value} (posizione {it.queue_position})"
    if it.state == State.ERROR:
        return f"errore: {it.error}" if it.error else it.state.value
    if it.state == State.WAITING and it.error:          # automatic retry pending
        return f"{it.state.value}: {it.error}"
    return it.state.value


def source_label(it: DownloadItem, key: str) -> tuple[str, str, str]:
    """(bot, channel, network) of a source key, or (key, "", "") when it is unknown."""
    for p in [it.pack, *it.sources]:
        if f"{p.network}/{p.bot}/#{p.number}" == key:
            return p.bot, p.channel, p.network
    return key, "", ""


def failed_source_text(it: DownloadItem, entry: str) -> str:
    """ "network/bot/#n: reason" → "bot su network (#n): reason" (as is when unreadable)."""
    key, sep, reason = entry.partition(": ")
    parts = key.rsplit("/", 2)
    if not sep or len(parts) != 3 or not parts[2].startswith("#"):
        return entry
    bot, _, network = source_label(it, key)
    if not network:                       # a source no longer listed: read the key
        network, bot = parts[0], parts[1]
    return f"{bot} su {network} ({parts[2]}): {reason}"


def segment_line(it: DownloadItem, seg) -> str:
    bot, channel, network = source_label(it, seg.source) if seg.source else ("—", "", "")
    where = f"{bot} su {channel} ({network})" if channel else bot
    return (f"{format_size(seg.start)}–{format_size(seg.end)} · {where} · "
            f"{SEGMENT_STATES.get(seg.state, seg.state)} · {format_speed(seg.speed)}")


def sources_count(it: DownloadItem) -> tuple[int, int]:
    """(distinct sources with a piece assigned or written, pieces being received)."""
    if not it.segments:
        return 1, 0
    keys = {f"{it.pack.network}/{it.pack.bot}/#{it.pack.number}"}
    for s in it.segments:
        if s.source:
            keys.add(s.source)
        keys.update(k for k, _ in s.writers)
    return len(keys), sum(s.state == "active" for s in it.segments)


def sources_text(it: DownloadItem) -> str:
    if not it.segments:
        return "1"
    n, a = sources_count(it)
    return f"{n} ({a} {'attiva' if a == 1 else 'attive'})"


def single_source_text(it: DownloadItem) -> str:
    """Hint of the sources panel for a download with no pieces."""
    p = it.pack
    where = f"{p.bot} su {p.channel} ({p.network})" if p.channel else f"{p.bot} su {p.network}"
    return f"Scaricato da una sola fonte: {where}"


# ---------------------------------------------------------------------- pieces bar
def piece_spans(item: DownloadItem) -> list[tuple[float, float, str]]:
    """Fractions (start, end, state) in file order, adjacent equal states merged.
    State is ``done``, ``incoming`` (received, not yet complete) or ``missing``."""
    total = item.total
    if total <= 0:
        return []
    pieces: list[tuple[int, int, str]] = []
    if not item.segments:
        got = total if item.state == State.DONE else max(0, min(item.received, total))
        pieces.append((0, got, "done" if item.state == State.DONE else "incoming"))
        pieces.append((got, total, "missing"))
    else:
        for s in item.segments:
            start, end = max(0, s.start), min(s.end, total)
            if end <= start:
                continue
            finished = s.state in ("done", "verified")
            got = end - start if finished else min(max(s.received, 0), end - start)
            pieces.append((start, start + got, "done" if finished else "incoming"))
            pieces.append((start + got, end, "missing"))
    pieces = sorted((p for p in pieces if p[1] > p[0]), key=lambda p: (p[0], p[1]))
    # lay the pieces on a cursor: a received range wins over an overlapping missing one
    out: list[list] = []
    pos = 0
    for start, end, state in pieces:
        if state == "missing":
            start = max(start, pos)
            if end <= start:
                continue
        elif start < pos:                      # overlap with a piece already placed
            start = pos
            if end <= start:
                continue
        if start > pos:                        # gap nobody covers
            _push(out, pos, start, "missing")
        _push(out, start, end, state)
        pos = max(pos, end)
    if pos < total:
        _push(out, pos, total, "missing")
    return [(a / total, b / total, st) for a, b, st in out]


def _push(out: list[list], start: int, end: int, state: str) -> None:
    if out and out[-1][2] == state and out[-1][1] == start:
        out[-1][1] = end
    else:
        out.append([start, end, state])


# ---------------------------------------------------------------------- archive
def check_text(ch: Channel) -> str:
    """ "Ultima verifica" column: date and ✓/✗, or — before the first check."""
    if not ch.last_check or ch.last_ok is None:
        return "—"
    try:
        when = datetime.fromisoformat(ch.last_check).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        when = ch.last_check
    return f"{when} {'✓' if ch.last_ok else '✗'}"
