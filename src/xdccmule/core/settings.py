"""User settings stored as JSON (no Qt: paths are parameters)."""
from __future__ import annotations

import json
import logging
import os
import random
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

log = logging.getLogger(__name__)

HISTORY_SIZE = 20
OFFER_TIMEOUT_DEFAULT = 120
OFFER_TIMEOUT_MIN = 30
OFFER_TIMEOUT_MAX = 600
THEMES = ("system", "light", "dark")
MAX_SOURCES_DEFAULT = 3
MAX_SOURCES_MIN = 1
MAX_SOURCES_MAX = 5
NEWS_URL_DEFAULT = "http://xdccmule.org/news.php"
# the ranges of the Settings window, also enforced by the web version
PARALLEL_MIN, PARALLEL_MAX = 1, 10
SPEED_LIMIT_MAX = 100000                   # KB/s
SEARCH_TIMEOUT_MIN, SEARCH_TIMEOUT_MAX = 2, 30
LOCAL_DESTINATION = "locale"               # id of the always present local folder


@dataclass
class Settings:
    download_dir: str
    nick: str = ""
    max_parallel: int = 3
    search_timeout: float = 5.0
    autostart_queue: bool = True
    history: list[str] = field(default_factory=list)
    ask_each_time: bool = False
    speed_limit_kbps: int = 0              # KB/s, 0 = no limit
    auto_retry: bool = True
    notify_done: bool = True
    sound_done: bool = False
    category_subfolders: bool = False
    offer_timeout: int = OFFER_TIMEOUT_DEFAULT   # seconds, OFFER_TIMEOUT_MIN..MAX
    theme: str = "system"
    hidden_columns: list[str] = field(default_factory=list)
    multi_source: bool = True              # download one file from several bots at once
    max_sources: int = MAX_SOURCES_DEFAULT   # sources per download, MAX_SOURCES_MIN..MAX
    news_url: str = NEWS_URL_DEFAULT
    web_require_password: bool = True      # web version: ask a password before anything
    web_password_hash: str = ""            # "scrypt$<salt hex>$<hash hex>", "" = not set yet
    # network destinations (core.destinations: stored dicts, secrets included, file 0600);
    # the local folder ("locale", download_dir) is implicit and never stored here
    destinations: list[dict] = field(default_factory=list, repr=False)
    default_destination: str = LOCAL_DESTINATION


def random_nick() -> str:
    return "mule" + "".join(random.choice("0123456789") for _ in range(5))


def write_json_atomic(path: Path, data: object) -> None:
    """Write JSON to ``path`` via a temp file + os.replace (never a half-written file),
    readable only by the owner."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # private: settings hold the web password hash, the archive NickServ passwords
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2, ensure_ascii=False))
    os.chmod(tmp, 0o600)                 # a .tmp left over with other permissions
    os.replace(tmp, path)


def _typed(data: dict, key: str, kind: type | tuple[type, ...], default):
    value = data.get(key, default)
    if isinstance(value, bool) and kind is not bool:
        return default
    return value if isinstance(value, kind) else default


def _stored_destinations(items: list) -> list[dict]:
    """The well-formed stored destinations (a dict with a unique string id), in order."""
    seen = {LOCAL_DESTINATION}
    out = []
    for d in items:
        if isinstance(d, dict) and isinstance(d.get("id"), str) and d["id"] not in seen:
            seen.add(d["id"])
            out.append(dict(d))
    return out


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
    hidden = _typed(data, "hidden_columns", list, [])
    destinations = _stored_destinations(_typed(data, "destinations", list, []))
    default_dest = _typed(data, "default_destination", str, LOCAL_DESTINATION)
    if default_dest not in {d["id"] for d in destinations}:
        default_dest = LOCAL_DESTINATION
    theme = _typed(data, "theme", str, "system")
    news_url = _typed(data, "news_url", str, "").strip()
    if not news_url.lower().startswith(("http://", "https://")):
        news_url = NEWS_URL_DEFAULT
    s = Settings(
        download_dir=_typed(data, "download_dir", str, "") or str(default_download_dir),
        nick=_typed(data, "nick", str, "").strip(),
        max_parallel=max(1, _typed(data, "max_parallel", int, 3)),
        search_timeout=float(_typed(data, "search_timeout", (int, float), 5.0)),
        autostart_queue=_typed(data, "autostart_queue", bool, True),
        history=[h for h in history if isinstance(h, str)][:HISTORY_SIZE],
        ask_each_time=_typed(data, "ask_each_time", bool, False),
        speed_limit_kbps=max(0, _typed(data, "speed_limit_kbps", int, 0)),
        auto_retry=_typed(data, "auto_retry", bool, True),
        notify_done=_typed(data, "notify_done", bool, True),
        sound_done=_typed(data, "sound_done", bool, False),
        category_subfolders=_typed(data, "category_subfolders", bool, False),
        offer_timeout=min(OFFER_TIMEOUT_MAX, max(
            OFFER_TIMEOUT_MIN, _typed(data, "offer_timeout", int, OFFER_TIMEOUT_DEFAULT))),
        theme=theme if theme in THEMES else "system",
        hidden_columns=[c for c in hidden if isinstance(c, str)],
        multi_source=_typed(data, "multi_source", bool, True),
        max_sources=min(MAX_SOURCES_MAX, max(
            MAX_SOURCES_MIN, _typed(data, "max_sources", int, MAX_SOURCES_DEFAULT))),
        news_url=news_url,
        web_require_password=_typed(data, "web_require_password", bool, True),
        web_password_hash=_typed(data, "web_password_hash", str, ""),
        destinations=destinations,
        default_destination=default_dest,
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


class SettingsError(ValueError):
    """An Italian message for the user and the settings tab it belongs to."""

    def __init__(self, message: str, tab: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.tab = tab                    # "download" | "rete" | "" (the Settings tabs)


def check_texts(nick: str, news_url: str, folder: str) -> tuple[str, str, str]:
    """Validate the free-text settings; returns them cleaned (news_url defaulted).

    The download folder is created when missing. Raises SettingsError.
    """
    nick, folder = nick.strip(), folder.strip()
    if not nick or any(c.isspace() for c in nick):
        raise SettingsError("Il nick non può essere vuoto né contenere spazi.", "rete")
    news_url = news_url.strip() or NEWS_URL_DEFAULT
    if not news_url.lower().startswith(("http://", "https://")) or " " in news_url:
        raise SettingsError(
            "L'indirizzo delle novità deve iniziare con http:// o https://.", "rete")
    if not folder:
        raise SettingsError("Scegli una cartella di destinazione.", "download")
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SettingsError(f"Impossibile creare la cartella: {e}", "download") from e
    return nick, news_url, folder


# field → (type, min, max, Italian name) of the numeric settings
_RANGES = {
    "max_parallel": (int, PARALLEL_MIN, PARALLEL_MAX, "Download contemporanei"),
    "speed_limit_kbps": (int, 0, SPEED_LIMIT_MAX, "Limite di velocità"),
    "search_timeout": ((int, float), SEARCH_TIMEOUT_MIN, SEARCH_TIMEOUT_MAX, "Timeout ricerca"),
    "offer_timeout": (int, OFFER_TIMEOUT_MIN, OFFER_TIMEOUT_MAX, "Attesa del bot"),
    "max_sources": (int, MAX_SOURCES_MIN, MAX_SOURCES_MAX, "Fonti per download"),
}
_BOOLS = ("autostart_queue", "ask_each_time", "auto_retry", "notify_done", "sound_done",
          "category_subfolders", "multi_source", "web_require_password")
# what a client may change (history and the password hash have their own ways)
# (destinations have their own functions in core.destinations)
EDITABLE = frozenset({"download_dir", "nick", "news_url", "theme", "hidden_columns",
                      "default_destination", *_RANGES, *_BOOLS})


def updated_settings(s: Settings, changes: dict) -> Settings:
    """A validated copy of ``s`` with ``changes`` applied (same rules as the window).

    Raises SettingsError with an Italian message; ``s`` itself is never touched.
    """
    if not isinstance(changes, dict):
        raise SettingsError("Impostazioni non valide.")
    unknown = sorted(set(changes) - EDITABLE)
    if unknown:
        raise SettingsError(f"Impostazione sconosciuta: {unknown[0]}.")
    new = replace(s, history=list(s.history), hidden_columns=list(s.hidden_columns),
                  destinations=[dict(d) for d in s.destinations])
    for key, value in changes.items():
        if key in _RANGES:
            kind, lo, hi, label = _RANGES[key]
            if isinstance(value, bool) or not isinstance(value, kind) or not lo <= value <= hi:
                raise SettingsError(f"{label}: scegli un valore da {lo} a {hi}.")
            setattr(new, key, float(value) if key == "search_timeout" else value)
        elif key in _BOOLS:
            if not isinstance(value, bool):
                raise SettingsError(f"Impostazione non valida: {key}.")
            setattr(new, key, value)
        elif key == "theme":
            if value not in THEMES:
                raise SettingsError("Tema non valido.")
            new.theme = value
        elif key == "hidden_columns":
            if not isinstance(value, list) or not all(isinstance(c, str) for c in value):
                raise SettingsError("Colonne non valide.")
            new.hidden_columns = [c for c in value if c != "File"]
        elif key == "default_destination":
            if value != LOCAL_DESTINATION and value not in {d.get("id") for d in new.destinations}:
                raise SettingsError("Destinazione predefinita sconosciuta.")
            new.default_destination = value
        elif not isinstance(value, str):
            raise SettingsError(f"Impostazione non valida: {key}.")
        else:
            setattr(new, key, value)
    if {"nick", "news_url", "download_dir"} & set(changes):
        new.nick, new.news_url, new.download_dir = check_texts(
            new.nick, new.news_url, new.download_dir)
    return new


def add_history(s: Settings, query: str) -> None:
    """Most recent first, no duplicates (case-insensitive), at most HISTORY_SIZE."""
    query = query.strip()
    if not query:
        return
    s.history = [query] + [h for h in s.history if h.lower() != query.lower()]
    del s.history[HISTORY_SIZE:]
