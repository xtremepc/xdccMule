"""``xdccmule-web`` / ``python -m xdccmule.web``: engine + web server, no Qt."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import tempfile
from pathlib import Path

from xdccmule.core.engine import Engine
from xdccmule.web.server import serve

log = logging.getLogger("xdccmule.web")

# network libraries of the destinations: their INFO lines (every SSH/SMB step) are noise
NOISY_LOGGERS = ("asyncssh", "smbprotocol", "smbclient", "spnego")


def quiet_network_logs() -> None:
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def default_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base).expanduser() / "xdccmule"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="xdccmule-web", description="xdccMule da browser: motore e server web.")
    p.add_argument("--host", default=None, help="indirizzo di ascolto (predefinito 0.0.0.0)")
    p.add_argument("--port", type=int, default=9999, help="porta (predefinita 9999)")
    p.add_argument("--data-dir", type=Path, default=None,
                   help="cartella di impostazioni, coda e archivio")
    p.add_argument("--download-dir", type=Path, default=None,
                   help="cartella di download predefinita")
    p.add_argument("--allowed-host", action="append", default=[], metavar="NOME",
                   help="nome con cui raggiungi il server oltre a IP, localhost e il nome "
                        "del computer (ripetibile)")
    p.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)  # dati finti, senza rete
    a = p.parse_args(argv)
    if a.demo:
        # fake data must never land in the real folders, nor be reachable from the network
        if a.data_dir is None:
            a.data_dir = Path(tempfile.mkdtemp(prefix="xdccmule-demo-dati-"))
        elif a.data_dir.expanduser().resolve() == default_data_dir().resolve():
            p.error("--demo non può usare la cartella dati vera: indica un'altra --data-dir.")
        for opt, folder in (("--data-dir", a.data_dir), ("--download-dir", a.download_dir)):
            if folder is not None and _has_files(folder):
                p.error(f"--demo vuole una cartella vuota per {opt}: {folder} contiene già "
                        "dei file (ometti l'opzione per usare una cartella temporanea).")
        if a.download_dir is None:
            a.download_dir = Path(tempfile.mkdtemp(prefix="xdccmule-demo-scaricati-"))
        if a.host is None:
            a.host = "127.0.0.1"
    a.host = a.host or "0.0.0.0"
    a.data_dir = (a.data_dir or default_data_dir()).expanduser()
    a.download_dir = (a.download_dir or Path.home() / "Downloads" / "xdccMule").expanduser()
    return a


def _has_files(folder: Path) -> bool:
    folder = folder.expanduser()
    if not folder.exists():
        return False
    if not folder.is_dir():
        return True
    return any(folder.iterdir())


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    quiet_network_logs()
    # the Engine locks the data folder (engine.lock) when it starts: serve() exits with 1
    # and an Italian message if the Mac app or another service already uses it
    if args.demo:
        from xdccmule.web.demo import demo_engine
        engine = demo_engine(args.data_dir, args.download_dir)
    else:
        engine = Engine(args.data_dir, args.download_dir)
    engine.add_listener(lambda name, data: log.info("%s", data["line"]) if name == "log" else None)
    code = asyncio.run(serve(engine, args.host, args.port, allowed_hosts=args.allowed_host))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
