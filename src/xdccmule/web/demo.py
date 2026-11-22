"""Hidden ``--demo`` mode: an Engine with fake search, news, lists and downloads.

Nothing touches the network: searches and news are generated here, the list check is
simulated, the download manager never starts a real transfer or copy (a timer moves the
fake downloads and copies forward) and the two network destinations are only tested by a
fake that answers without connecting. Used for screenshots and to try the web page by hand.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
from pathlib import Path

from xdccmule.core import destinations as dmod
from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.engine import Engine
from xdccmule.core.models import Channel, Network
from xdccmule.core.news import News, NewsItem
from xdccmule.core.search import ListOutcome, Pack
from xdccmule.core.segments import Segment

log = logging.getLogger(__name__)

GB, MB = 1024 ** 3, 1024 ** 2
TICK = 1.0
BIG_QUERY = "tutto"            # a query containing it returns about 40 000 results
EMPTY_QUERY = "niente"         # a query containing it returns nothing

TITLES = (
    "Il Grande Viaggio", "La Casa sul Lago", "Notte a Milano", "Ombre di Venezia",
    "Il Segreto del Faro", "Cronache di Pietra", "Viaggio nel Tempo", "Le Strade del Sud",
    "Il Mondo Nuovo", "Storie di Mare", "La Valle Incantata", "Ultimo Treno per Roma",
)
# (pattern, size range in MB, category)
FORMATS = (
    ("{t} 2024 1080p WEB-DL ITA ENG.mkv", (1800, 4600), "Film"),
    ("{t} 2024 720p HDTV ITA.mkv", (700, 1400), "Film"),
    ("{t} 2160p HDR10 ITA ENG.mkv", (9000, 16000), "Film"),
    ("{t} S01E0{n} 1080p WEB ITA.mkv", (900, 1800), "Serie TV"),
    ("{t} - Colonna Sonora (2023) FLAC.rar", (300, 600), "Musica"),
    ("{t} - Audiolibro integrale.mp3", (150, 400), "Libri"),
    ("{t} - Edizione illustrata.epub", (2, 30), "Libri"),
)


def demo_networks() -> list[Network]:
    def ch(name, cat, restricted=False, ok=True):
        return Channel(name, f"http://liste.example/{name.strip('#')}", cat, restricted,
                       True, "2026-11-21T21:40:00", ok)
    return [
        Network("Aurora", "irc.aurora.example", 6697, True, site="https://aurora.example",
                channels=[ch("#film-ita", "Film"), ch("#serie-ita", "Serie TV"),
                          ch("#musica", "Musica")]),
        Network("Borealis", "irc.borealis.example", 6667, False,
                channels=[ch("#cinema", "Film"), ch("#libri", "Libri", restricted=True),
                          ch("#vecchi-film", "Film", ok=False)]),
        Network("Cometa", "irc.cometa.example", 6667, False,
                channels=[ch("#hd", "Film"), ch("#serie", "Serie TV")]),
    ]


# bots of each channel: "Name|n" bots of the same name prefix are one group
_BOTS = {
    "#film-ita": ("ITA|Film01", "ITA|Film02"), "#serie-ita": ("ITA|Serie01",),
    "#musica": ("Melodia",), "#cinema": ("BRL-Cinema", "BRL-Cinema2"),
    "#libri": ("Biblio",), "#vecchi-film": ("Vecchio",), "#hd": ("CMT|HD", "CMT|HD2"),
    "#serie": ("CMT|Serie",),
}


def _size_text(n: int) -> str:
    return f"{n / GB:.1f}G" if n >= GB else f"{max(1, round(n / MB))}M"


def _seed(*parts: object) -> int:
    return int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def _files(query: str) -> list[tuple[str, int, str]]:
    """(filename, size in bytes, category) for a query."""
    q = query.strip().lower()
    if EMPTY_QUERY in q:
        return []
    if BIG_QUERY in q:
        titles = [f"{t} {k}" for t in TITLES for k in range(1, 91)]
    else:
        words = [w for w in q.split() if len(w) >= 3]
        titles = [t for t in TITLES if any(w in t.lower() for w in words)]
        if not titles:
            titles = [query.strip().title()]
    out = []
    for t in titles:
        for pattern, (lo, hi), cat in FORMATS:
            for n in (range(1, 7) if "{n}" in pattern else (0,)):
                name = pattern.format(t=t, n=n)
                size = (lo + _seed(name) % (hi - lo + 1)) * MB
                out.append((name, size, cat))
    return out


async def fake_search(targets, query, timeout, on_packs, on_outcome) -> None:
    files = _files(query)
    big = BIG_QUERY in query.lower()

    async def one(net: Network, chan: Channel) -> None:
        rnd = random.Random(_seed(query, net.name, chan.name))
        await asyncio.sleep(0.3 + rnd.random() * 1.7)
        if chan.name == "#vecchi-film":
            on_outcome(ListOutcome(net.name, chan.name, False, 0, "timeout"))
            return
        bots = _BOTS.get(chan.name, (f"{net.name}Bot",))
        packs, number = [], 1
        for name, size, cat in files:
            if not big and cat != chan.category and rnd.random() < 0.7:
                continue
            if rnd.random() < (0.55 if big else 0.35):
                continue
            packs.append(Pack(net.name, chan.name, chan.category, rnd.choice(bots), number,
                              _size_text(size), size, name, chan.restricted))
            number += rnd.randint(1, 4)
        for i in range(0, len(packs), 500):
            on_packs(packs[i:i + 500])
            await asyncio.sleep(0.05)
        on_outcome(ListOutcome(net.name, chan.name, True, len(packs)))

    await asyncio.gather(*(one(n, c) for n, c in targets))


async def fake_news(url: str) -> News:
    await asyncio.sleep(0.2)
    n = iter(range(1, 1000))
    film = [NewsItem(next(n), f"{t} 2024 1080p WEB-DL mkv", "Film") for t in TITLES[:8]]
    serie = [NewsItem(next(n), f"{t} S01E0{k} 720p mkv", "Serie TV")
             for t in TITLES[4:8] for k in (1, 2)]
    musica = [NewsItem(next(n), f"{t} Colonna Sonora 2023 flac", "Musica") for t in TITLES[:5]]
    libri = [NewsItem(next(n), f"{t} Edizione illustrata epub", "Libri") for t in TITLES[6:]]
    return News([("Film", film), ("Serie TV", serie), ("Musica", musica), ("Libri", libri)])


async def fake_check(channel: Channel, timeout: float) -> bool:
    await asyncio.sleep(0.1 + random.random() * 0.6)
    return channel.name != "#vecchi-film"


NAS_ID, SERVER_ID = "demonas1", "demosrv1"
FAKE_FINGERPRINT = "SHA256:q3J8Zk1mVx7Rb2NcT9wYpLs4HdE6fGu0aKoXiMjQnWc"


def demo_destinations() -> list[dict]:
    """An SMB NAS (already working) and an SFTP server never confirmed (its test asks
    whether to trust the fingerprint). The passwords are fake and never leave the folder."""
    nas = dmod.Destination(NAS_ID, "NAS di casa", "smb", host="nas", share="Film",
                           path="xdcc", user="casa", password="demo-non-usata")
    srv = dmod.Destination(SERVER_ID, "Server", "sftp", host="server.example", path="/srv/xdcc",
                           user="utente", password="demo-non-usata", keep_local=True)
    return [dmod.to_stored(nas), dmod.to_stored(srv)]


async def fake_probe(dest: dmod.Destination, trust: str = "") -> dmod.ProbeResult:
    """The connection test of the demo: no network."""
    await asyncio.sleep(0.6)
    if dest.kind == "sftp" and not dest.host_key:
        if trust != FAKE_FINGERPRINT:
            return dmod.ProbeResult(False, dmod.TRUST_NEW_SFTP, fingerprint=FAKE_FINGERPRINT,
                                    needs_trust=True)
        dest.host_key = FAKE_FINGERPRINT
        return dmod.ProbeResult(True, dmod.OK_MESSAGE, fingerprint=FAKE_FINGERPRINT,
                                pinned=True)
    if dest.host.endswith(".invalid"):
        return dmod.ProbeResult(False, "server non trovato", temporary=True)
    return dmod.ProbeResult(True, dmod.OK_MESSAGE, fingerprint=dest.host_key)


def _pack(net, chan, bot, number, name, size, cat="Film") -> Pack:
    return Pack(net, chan, cat, bot, number, _size_text(size), size, name, False)


def demo_items(download_dir: Path) -> list[DownloadItem]:
    name = "Il Grande Viaggio 2024 1080p WEB-DL ITA ENG.mkv"
    size = 4_380 * MB
    main = _pack("Aurora", "#film-ita", "ITA|Film01", 112, name, size)
    other = _pack("Borealis", "#cinema", "BRL-Cinema", 37, name, size)
    third = _pack("Cometa", "#hd", "CMT|HD", 5, name, size)
    third_key = "Cometa/CMT|HD/#5"
    multi = DownloadItem(
        id="demo-multi", pack=main, state=State.DOWNLOADING, total=size, speed=0,
        sources=[main, other, third],
        failed_sources=["Cometa/CMT|HD2/#9: il bot non ha risposto"])
    third_seg = size * 2 // 3
    multi.segments = [
        Segment(0, 0, size // 3, received=size // 3 - 40 * MB, source="Aurora/ITA|Film01/#112",
                state="active", speed=2.6 * MB),
        Segment(1, size // 3, third_seg, received=size // 3 - 410 * MB,
                source="Borealis/BRL-Cinema/#37", state="active", speed=1.9 * MB),
        Segment(2, third_seg, size, received=size // 3 - 980 * MB, source=third_key,
                state="active", speed=1.1 * MB),
    ]
    for s in multi.segments:
        s.writers = [(s.source, s.start)]
    multi.received = sum(s.received for s in multi.segments)
    multi.speed = sum(s.speed for s in multi.segments)

    flac = "La Casa sul Lago - Colonna Sonora (2023) FLAC.rar"
    single = DownloadItem(
        id="demo-single", pack=_pack("Aurora", "#musica", "Melodia", 8, flac, 420 * MB,
                                     "Musica"),
        state=State.DOWNLOADING, total=420 * MB, received=372 * MB, speed=1.6 * MB)
    queued = DownloadItem(
        id="demo-botqueue", pack=_pack("Borealis", "#cinema", "BRL-Cinema2", 41,
                                       "Notte a Milano 2024 720p HDTV ITA.mkv", 1_120 * MB),
        state=State.BOT_QUEUE, total=1_120 * MB, queue_position=3)
    waiting = DownloadItem(
        id="demo-waiting", pack=_pack("Cometa", "#serie", "CMT|Serie", 14,
                                      "Ombre di Venezia S01E02 1080p WEB ITA.mkv", 1_430 * MB,
                                      "Serie TV"),
        state=State.WAITING, total=1_430 * MB)
    stopped = DownloadItem(
        id="demo-stopped", pack=_pack("Aurora", "#film-ita", "ITA|Film02", 77,
                                      "Il Segreto del Faro 2160p HDR10 ITA ENG.mkv", 12_800 * MB),
        state=State.STOPPED, total=12_800 * MB, received=5_210 * MB)
    error = DownloadItem(
        id="demo-error", pack=_pack("Borealis", "#libri", "Biblio", 3,
                                    "Cronache di Pietra - Audiolibro integrale.mp3", 260 * MB,
                                    "Libri"),
        state=State.ERROR, total=260 * MB, error="il bot non ha risposto")
    done = DownloadItem(
        id="demo-done", pack=_pack("Cometa", "#hd", "CMT|HD2", 2,
                                   "Storie di Mare 2024 1080p WEB-DL ITA ENG.mkv", 2_950 * MB),
        state=State.DONE, total=2_950 * MB, received=2_950 * MB,
        final_file=str(download_dir / "Storie di Mare 2024 1080p WEB-DL ITA ENG.mkv"))
    done.destination, done.destination_name = NAS_ID, "NAS di casa"
    done.remote_path = r"\\nas\Film\xdcc\Storie di Mare 2024 1080p WEB-DL ITA ENG.mkv"
    done.final_file = ""
    copy_name = "La Valle Incantata 2024 1080p WEB-DL ITA ENG.mkv"
    copying = DownloadItem(
        id="demo-copy", pack=_pack("Aurora", "#film-ita", "ITA|Film01", 58, copy_name, 3_640 * MB),
        state=State.UPLOADING, total=3_640 * MB, received=3_640 * MB,
        final_file=str(download_dir / copy_name), destination=NAS_ID,
        destination_name="NAS di casa", upload_sent=1_310 * MB, upload_total=3_640 * MB,
        upload_speed=11.2 * MB)
    failed_name = "Ultimo Treno per Roma 2024 720p HDTV ITA.mkv"
    failed = DownloadItem(
        id="demo-copy-failed", pack=_pack("Cometa", "#hd", "CMT|HD", 21, failed_name, 1_180 * MB),
        state=State.ERROR, total=1_180 * MB, received=1_180 * MB,
        final_file=str(download_dir / failed_name), destination=SERVER_ID,
        destination_name="Server", upload_total=1_180 * MB, upload_failed=True,
        error="copia non riuscita su Server: impronta del server non ancora confermata: "
              "usa «Prova connessione»")
    return [multi, single, copying, failed, queued, waiting, stopped, error, done]


class _Demo:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.task: asyncio.Future | None = None
        self.waiting_since: dict[str, int] = {}

    def install(self) -> None:
        eng, mgr = self.engine, self.engine.manager
        mgr.schedule = lambda: None               # no real transfer ever starts
        mgr._uploads.pump = lambda: None           # nor a real copy: _tick moves them
        eng.probe_destination = fake_probe         # read by the web server's test route
        eng.connected_networks = lambda: 2
        original_verify = eng.verify_lists

        async def verify_lists(timeout=None, *, networks=None, check_fn=None, on_progress=None):
            return await original_verify(timeout, networks=networks, check_fn=fake_check,
                                         on_progress=on_progress)
        eng.verify_lists = verify_lists
        original_start, original_stop = eng.start, eng.stop

        async def start() -> None:
            await original_start()
            have = {i.id for i in mgr.items()}
            for item in demo_items(Path(eng.settings.download_dir)):
                if item.final_file and item.state != State.DONE:
                    _placeholder(Path(item.final_file))    # "Riprova copia" finds the file
                if item.id not in have:
                    mgr._items.append(item)
                    mgr._changed(item, save=True)
            eng.emit_log("[Demo] modalità dimostrativa: ricerche, novità e download sono finti")
            eng.emit_log("[Demo] cerca «tutto» per circa 40 000 risultati, «niente» per nessuno")
            self.task = asyncio.ensure_future(self._tick())

        async def stop() -> None:
            if self.task is not None:
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
            await original_stop()
        eng.start, eng.stop = start, stop

    async def _tick(self) -> None:
        mgr = self.engine.manager
        rnd = random.Random(7)
        while True:
            await asyncio.sleep(TICK)
            for item in mgr.items():
                try:
                    self._advance(item, rnd)
                except Exception:
                    log.exception("demo: avanzamento fallito")

    def _advance(self, item: DownloadItem, rnd: random.Random) -> None:
        mgr = self.engine.manager
        if item.state == State.WAITING:
            n = self.waiting_since.get(item.id, 0) + 1
            self.waiting_since[item.id] = n
            if n >= 3 and item.id != "demo-waiting":
                item.state = State.DOWNLOADING
                item.total = item.total or item.pack.size_bytes or 500 * MB
                item.speed = (0.8 + rnd.random() * 2) * MB
                mgr._changed(item)
            return
        if item.state == State.UPLOADING:
            self._copy(item, rnd)
            return
        if item.state != State.DOWNLOADING:
            return
        if item.segments:
            for s in item.segments:
                if s.state != "active":
                    continue
                s.speed = max(0.2 * MB, s.speed * (0.85 + rnd.random() * 0.3))
                s.received = min(s.end - s.start, s.received + int(s.speed * TICK))
                if s.received >= s.end - s.start:
                    s.state, s.speed = "done", 0
            item.received = sum(s.received for s in item.segments)
            item.speed = sum(s.speed for s in item.segments)
        else:
            item.speed = max(0.3 * MB, item.speed * (0.85 + rnd.random() * 0.3))
            item.received = min(item.total, item.received + int(item.speed * TICK))
        if item.total and item.received >= item.total:
            item.state, item.speed = State.DONE, 0
            item.final_file = str(Path(self.engine.settings.download_dir) / item.pack.filename)
            mgr._changed(item, save=True)
            self.engine._emit("item_done", item=item)
            mgr._log(f"completato: {item.pack.filename}")
        else:
            mgr._changed(item)

    def _copy(self, item: DownloadItem, rnd: random.Random) -> None:
        mgr = self.engine.manager
        total = item.upload_total or item.total or 500 * MB
        item.upload_total = total
        item.upload_waiting = False
        item.upload_speed = max(2 * MB, (item.upload_speed or 9 * MB) * (0.9 + rnd.random() * 0.2))
        item.upload_sent = min(total, item.upload_sent + int(item.upload_speed * TICK))
        if item.upload_sent < total:
            mgr._changed(item)
            return
        name = item.destination_name or "destinazione"
        item.remote_path = f"xdcc/{item.pack.filename}"
        item.state, item.upload_speed, item.final_file = State.DONE, 0, ""
        mgr._changed(item, save=True)
        self.engine._emit("item_done", item=item)
        mgr._log(f"copiato su {name}: {item.remote_path}")


def _placeholder(path: Path) -> None:
    """An empty stand-in for a downloaded file (only in the demo's own folder)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(b"")
    except OSError as e:
        log.warning("demo: file finto non creato: %s", e)


def demo_engine(data_dir: Path, download_dir: Path) -> Engine:
    """An Engine on ``data_dir`` with the demo archive, fake search/news and fake downloads.

    On a fresh data folder the web password is turned off (screenshots need no login)."""
    first = not (Path(data_dir) / "settings.json").exists()
    engine = Engine(data_dir, download_dir, search_fn=fake_search, news_fn=fake_news)
    if first:
        engine.settings.web_require_password = False
        engine.settings.history = ["Il Grande Viaggio", "Notte a Milano"]
        engine.settings.destinations = demo_destinations()
        engine.settings.default_destination = NAS_ID
        engine.save_settings()
    if not engine.archive.path.exists() or first:
        engine.archive.save(demo_networks())
    _Demo(engine).install()
    return engine
