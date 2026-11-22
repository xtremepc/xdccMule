"""Channel archive: DataBase.db parsing and JSON persistence."""
from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import asdict
from pathlib import Path

from .models import Channel, Network
from .settings import write_json_atomic

log = logging.getLogger(__name__)

BUNDLED_DB = Path(__file__).parent.parent / "resources" / "DataBase.db"


def read_text_tolerant(data: bytes) -> str:
    """Decode bytes as utf-8, falling back to latin-1 (never raises)."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def parse_database_db(text: str) -> list[Network]:
    """Parse the INI-like DataBase.db format; malformed lines are skipped."""
    networks: list[Network] = []
    current: Network | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.fullmatch(r"\[(.+)\]", line)
        if m:
            current = None
            section = m.group(1)
            continue
        key, sep, value = line.partition("=")
        if not sep or not key.strip().isdigit():
            continue
        parts = value.split("*")
        if key.strip() == "0":
            if len(parts) < 2 or not parts[1].strip():
                continue
            current = Network(
                name=parts[0].strip() or section,
                server=parts[1].strip(),
                site=parts[2].strip() if len(parts) > 2 else "",
            )
            networks.append(current)
        else:
            if current is None or len(parts) < 4 or not parts[0].strip():
                continue
            category = re.sub(r"^\d+\s*", "", parts[2].strip())
            current.channels.append(
                Channel(
                    name=parts[0].strip(),
                    list_url=parts[1].strip(),
                    category=category,
                    restricted=parts[3].strip().lower() == "restricted",
                )
            )
    return networks


def _channel_from_dict(d: dict) -> Channel:
    return Channel(
        name=d["name"],
        list_url=d.get("list_url", ""),
        category=d.get("category", ""),
        restricted=bool(d.get("restricted", False)),
        enabled=d.get("enabled", True),
        last_check=d.get("last_check"),
        last_ok=d.get("last_ok"),
    )


def _network_from_dict(d: dict) -> Network:
    return Network(
        name=d["name"],
        server=d.get("server", ""),
        port=d.get("port", 6667),
        ssl=d.get("ssl", False),
        site=d.get("site", ""),
        nickserv_password=d.get("nickserv_password", ""),
        channels=[_channel_from_dict(c) for c in d.get("channels", [])],
    )


def merge_networks(networks: list[Network], incoming: list[Network]) -> int:
    """Merge ``incoming`` into ``networks`` in place by name; returns channels added."""
    by_name = {n.name.lower(): n for n in networks}
    added = 0
    for inc in incoming:
        net = by_name.get(inc.name.lower())
        if net is None:
            networks.append(inc)
            by_name[inc.name.lower()] = inc
            added += len(inc.channels)
            continue
        known = {c.name.lower() for c in net.channels}
        for ch in inc.channels:
            if ch.name.lower() not in known:
                net.channels.append(ch)
                known.add(ch.name.lower())
                added += 1
    return added


def validate_network(name: str, server: str, port: int = 6667) -> str:
    """"" when the network can be saved, otherwise the Italian reason (Archive window rules)."""
    if not name.strip():
        return "Il nome è obbligatorio."
    if not server.strip():
        return "Il server è obbligatorio."
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        return "La porta deve essere un numero da 1 a 65535."
    return ""


def validate_channel(name: str, list_url: str) -> str:
    """"" when the channel can be saved, otherwise the Italian reason."""
    name = name.strip()
    if not name.startswith("#") or len(name) < 2 or " " in name:
        return "Il nome del canale deve iniziare con # (senza spazi)."
    if not list_url.strip().startswith(("http://", "https://")):
        return "La lista web deve iniziare con http:// o https://."
    return ""


def disable_failing(networks: list[Network]) -> int:
    """Disable, in place, the enabled channels whose last check failed; returns how many."""
    n = 0
    for net in networks:
        for ch in net.channels:
            if ch.last_ok is False and ch.enabled:
                ch.enabled = False
                n += 1
    return n


class ArchiveStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[Network]:
        if not self.path.exists():
            return self._from_bundled()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [_network_from_dict(n) for n in data.get("networks", [])]
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            backup = self.path.with_name(self.path.name + ".bak")
            log.warning("archivio illeggibile (%s): copia in %s, riparto dall'archivio incluso",
                        e, backup.name)
            try:
                shutil.copy2(self.path, backup)
            except OSError as copy_err:
                log.warning("impossibile salvare la copia dell'archivio: %s", copy_err)
            return self._from_bundled()

    def _from_bundled(self) -> list[Network]:
        networks = parse_database_db(read_text_tolerant(BUNDLED_DB.read_bytes()))
        self.save(networks)
        return networks

    def save(self, networks: list[Network]) -> None:
        write_json_atomic(self.path, {"networks": [asdict(n) for n in networks]})

    def import_db(self, text: str) -> int:
        """Merge a DataBase.db text by name; returns the number of channels added."""
        networks = self.load()
        added = merge_networks(networks, parse_database_db(text))
        self.save(networks)
        return added

    def enabled_channels(self) -> list[tuple[Network, Channel]]:
        return [
            (n, c) for n in self.load() for c in n.channels if c.enabled
        ]
