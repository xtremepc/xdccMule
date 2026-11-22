"""The "Novità" list from xdccmule.org: fetch and parse (no Qt)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx

from .archive import read_text_tolerant
from .search import USER_AGENT, _error_text

_TAG_RE = re.compile(r"<[^>]*>")
_LINE_RE = re.compile(r"^(\d+)\s+(\S+/\S+)(?:\s+(.*))?$")
_YEAR_RE = re.compile(r"^(?:19|20)\d\d$")
_EPISODE_RE = re.compile(r"^(?:\d+x\d+|S\d+E\d+)$", re.IGNORECASE)
_EXTENSIONS = frozenset(
    "avi mkv mp4 m4v mov wmv mpg ts srt sub mp3 flac aac m4a ogg wav rar zip 7z tar gz "
    "iso exe dmg apk pkg msi pdf epub mobi azw3 cbr cbz doc docx txt nfo".split())
DEFAULT_WORDS = 5
MAX_BYTES = 2 * 1024 * 1024


class NewsError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class NewsItem:
    number: int
    title: str
    category: str


@dataclass
class News:
    categories: list[tuple[str, list[NewsItem]]] = field(default_factory=list)


def _clean(raw: str) -> str:
    return " ".join(_TAG_RE.sub(" ", raw).split())


def parse_news(text: str) -> News:
    """Tolerant parser: whatever can be paired is returned, nothing raises."""
    tab: list[str] | None = None
    names: list[str] | None = None
    titles: dict[int, str] = {}
    for raw in text.splitlines():
        line = _clean(raw)
        if line.startswith("TAB:"):
            if tab is None:
                tab = line[4:].replace(" ", "").split("*")
        elif line.startswith("Categorie:"):
            if names is None:
                names = [n.strip() for n in line[len("Categorie:"):].split(",")]
        else:
            m = _LINE_RE.match(line)
            if m:
                title = (m.group(3) or "").strip()
                if m.group(2) != "--/--" and title and title != "--/--":
                    titles[int(m.group(1))] = title
    result = News()
    for name, group in zip(names or [], tab or []):
        items = []
        for part in group.split(","):
            if part.isdigit() and int(part) in titles:
                items.append(NewsItem(int(part), titles[int(part)], name))
        result.categories.append((name, items))
    return result


def query_from_title(title: str, category: str = "") -> str:
    words = _clean(title).split()
    if words and words[-1].lower() in _EXTENSIONS:
        words.pop()
    if words and category and words[0].lower() == category.lower():
        words.pop(0)
    for i, w in enumerate(words):
        if i and (_YEAR_RE.match(w) or _EPISODE_RE.match(w)):
            return " ".join(words[: i + 1])
    return " ".join(words[:DEFAULT_WORDS])


async def fetch_news(url: str, client: httpx.AsyncClient | None = None,
                     timeout: float = 10.0) -> News:
    own = client is None
    if own:
        client = httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    try:
        async with client.stream("GET", url, timeout=timeout,
                                 headers={"User-Agent": USER_AGENT}) as resp:
            if resp.status_code != 200:
                raise NewsError(f"errore {resp.status_code}")
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise NewsError("risposta troppo grande")
        return parse_news(read_text_tolerant(bytes(body)))
    except NewsError:
        raise
    except httpx.HTTPError as exc:
        raise NewsError(_error_text(exc)) from exc
    except Exception as exc:
        raise NewsError("errore di rete") from exc
    finally:
        if own:
            await client.aclose()
