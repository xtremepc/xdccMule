"""Engine objects as plain JSON dicts, with the same Italian texts as the desktop app."""
from __future__ import annotations

from dataclasses import asdict

from xdccmule.core import formatting as fmt
from xdccmule.core.destinations import list_destinations, public
from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.models import Channel, Network
from xdccmule.core.news import News, query_from_title
from xdccmule.core.search import ListOutcome, Pack
from xdccmule.core.settings import Settings
from xdccmule.core.uploads import copy_pending

_PACK_TYPES = {"network": str, "channel": str, "category": str, "bot": str, "number": int,
               "size_text": str, "size_bytes": int, "filename": str, "restricted": bool}


def source_key(p: Pack) -> str:
    return f"{p.network}/{p.bot}/#{p.number}"


def pack_to_dict(p: Pack) -> dict:
    d = asdict(p)
    d["size"] = fmt.format_size(p.size_bytes) if p.size_bytes > 0 else (p.size_text or fmt.UNKNOWN)
    d["key"] = source_key(p)
    d["kind"] = fmt.file_kind(p.filename)
    return d


def pack_from_dict(d: object) -> Pack:
    """A Pack from what a browser sent back; ValueError when anything is off."""
    if not isinstance(d, dict):
        raise ValueError("pacchetto non valido")
    values = {}
    for name, kind in _PACK_TYPES.items():
        v = d.get(name)
        if isinstance(v, bool) and kind is not bool or not isinstance(v, kind):
            raise ValueError(f"campo {name} non valido")
        values[name] = v
    if not values["network"].strip() or not values["bot"].strip() \
            or not values["filename"].strip():
        raise ValueError("pacchetto incompleto")
    if values["number"] < 0 or values["size_bytes"] < 0:
        raise ValueError("numeri non validi")
    return Pack(**values)


def outcome_to_dict(o: ListOutcome) -> dict:
    return asdict(o)


def news_to_dict(n: News) -> dict:
    return {"categories": [
        {"name": name, "items": [{"number": i.number, "title": i.title, "category": i.category,
                                  "query": query_from_title(i.title, i.category)}
                                 for i in items]}
        for name, items in n.categories]}


def segment_to_dict(it: DownloadItem, s) -> dict:
    bot, channel, network = fmt.source_label(it, s.source) if s.source else ("—", "", "")
    return {
        "index": s.index, "start": s.start, "end": s.end, "received": s.received,
        "source": s.source, "bot": bot, "channel": channel, "network": network,
        "state": s.state, "state_text": fmt.SEGMENT_STATES.get(s.state, s.state),
        "speed": s.speed, "speed_text": fmt.format_speed(s.speed),
        "start_text": fmt.format_size(s.start), "end_text": fmt.format_size(s.end),
        "received_text": fmt.format_size(s.received), "line": fmt.segment_line(it, s),
    }


def item_to_dict(it: DownloadItem) -> dict:
    sources, active = fmt.sources_count(it)
    return {
        "id": it.id,
        "pack": pack_to_dict(it.pack),
        "state": it.state.value,
        "state_key": it.state.name.lower(),
        "state_text": fmt.state_text(it),
        "active": it.state in fmt.ACTIVE,
        "total": it.total,
        "received": it.received,
        "size_text": fmt.size_text(it),
        "received_text": fmt.format_size(it.received),
        "percent": fmt.percent(it),
        "speed": it.speed if it.state == State.DOWNLOADING
        else it.upload_speed if it.state == State.UPLOADING else 0,
        "speed_text": fmt.speed_text(it),
        "eta": fmt.eta_seconds(it),
        "eta_text": fmt.eta_text(it),
        "queue_position": it.queue_position,
        "error": it.error,
        "dest_dir": it.dest_dir,
        "final_file": it.final_file,
        "spans": [list(s) for s in fmt.piece_spans(it)],
        "sources_count": sources,
        "sources_active": active,
        "sources_text": fmt.sources_text(it),
        "single_source_text": "" if it.segments else fmt.single_source_text(it),
        "segments": [segment_to_dict(it, s) for s in sorted(it.segments, key=lambda s: s.start)],
        "sources": [pack_to_dict(p) for p in it.sources],
        "failed_sources": [{"raw": f, "text": fmt.failed_source_text(it, f)}
                           for f in it.failed_sources],
        # copy to a network destination (remote_path never holds a user or a password)
        "destination": it.destination,
        "destination_name": it.destination_name,
        "upload_sent": it.upload_sent,
        "upload_total": it.upload_total,
        "upload_percent": fmt.upload_percent(it),
        "upload_text": _upload_text(it),
        "upload_speed": it.upload_speed if it.state == State.UPLOADING else 0,
        "remote_path": it.remote_path,
        "upload_failed": it.upload_failed,
        "upload_temporary": it.upload_temporary,
        "upload_waiting": it.state == State.UPLOADING and it.upload_waiting,
        "found_local": it.found_local,
        "copy_pending": copy_pending(it),
    }


def _upload_text(it: DownloadItem) -> str:
    """ "1,2 GB di 4,3 GB copiati" while the copy runs, "" otherwise."""
    if it.state != State.UPLOADING or it.upload_total <= 0 or it.upload_waiting:
        return ""
    return f"{fmt.format_size(it.upload_sent)} di {fmt.format_size(it.upload_total)} copiati"


def channel_to_dict(c: Channel) -> dict:
    return {**asdict(c), "check_text": fmt.check_text(c)}


def network_to_dict(n: Network) -> dict:
    d = asdict(n)
    d["channels"] = [channel_to_dict(c) for c in n.channels]
    return d


def settings_to_dict(s: Settings) -> dict:
    d = asdict(s)
    d["web_password_set"] = bool(d.pop("web_password_hash"))
    # the stored destinations hold passwords and keys: only their public form goes out
    d["destinations"] = [public(x) for x in list_destinations(s)]
    return d


def status_to_dict(speed: float, active: int, networks: int, lists_ok: int,
                   lists_total: int | None) -> dict:
    return {"speed": speed, "speed_text": fmt.format_speed(speed) if speed > 0 else "0 KB/s",
            "active": active, "networks": networks, "lists_ok": lists_ok,
            "lists_total": lists_total,
            "text": fmt.status_line(speed, active, networks, lists_ok, lists_total)}
