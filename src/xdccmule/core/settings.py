"""User settings stored as JSON (no Qt: paths are parameters)."""
from __future__ import annotations

import json
import logging
import os
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

HISTORY_SIZE = 20


@dataclass
class Settings:
    download_dir: str
    nick: str = ""
    max_parallel: int = 3
    search_timeout: float = 5.0
    autostart_queue: bool = True
    history: list[str] = field(default_factory=list)


def random_nick() -> str:
    return "mule" + "".join(random.choice("0123456789") for _ in range(5))


def write_json_atomic(path: Path, data: object) -> None:
    """Write JSON to ``path`` via a temp file + os.replace (never a half-written file)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _typed(data: dict, key: str, kind: type | tuple[type, ...], default):
    value = data.get(key, default)
    if isinstance(value, bool) and kind is not bool:
        return default
    return value if isinstance(value, kind) else default


def load_settings(path: Path, default_download_dir: Path) -> Settings:
    path = Path(path)
    data: dict = {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        log.warning("impostazioni illeggibili (%s): uso i valori predefiniti", e)
    history = _typed(data, "history", list, [])
    s = Settings(
        download_dir=_typed(data, "download_dir", str, "") or str(default_download_dir),
        nick=_typed(data, "nick", str, "").strip(),
        max_parallel=max(1, _typed(data, "max_parallel", int, 3)),
        search_timeout=float(_typed(data, "search_timeout", (int, float), 5.0)),
        autostart_queue=_typed(data, "autostart_queue", bool, True),
        history=[h for h in history if isinstance(h, str)][:HISTORY_SIZE],
    )
    if not s.nick:
        s.nick = random_nick()
        try:
            save_settings(path, s)
        except OSError as e:
            log.warning("impossibile salvare le impostazioni: %s", e)
    return s


def save_settings(path: Path, s: Settings) -> None:
    write_json_atomic(Path(path), asdict(s))


def add_history(s: Settings, query: str) -> None:
    """Most recent first, no duplicates (case-insensitive), at most HISTORY_SIZE."""
    query = query.strip()
    if not query:
        return
    s.history = [query] + [h for h in s.history if h.lower() != query.lower()]
    del s.history[HISTORY_SIZE:]
