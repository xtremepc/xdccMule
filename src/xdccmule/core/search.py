"""Parallel search over the channels' web lists (no Qt)."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote_plus

import httpx

from .archive import read_text_tolerant
from .models import Channel, Network

USER_AGENT = "Mozilla/5.0 (compatible; xdccMule/1.0)"
MAX_PARALLEL = 16

# "#29 Bot 2.3G name" and also "#312659 Bot 791 MB name" (unit as a separate word, long numbers)
_LINE_RE = re.compile(
    r"^#(\d{1,9})\s+(\S+)\s+(?:(\d+(?:\.\d+)?)\s([KMGT])i?B|(\S+))\s+(.+?)\s*$", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")
_SIZE_RE = re.compile(r"^(\d+(?:\.\d+)?)([KMGT]?)$", re.IGNORECASE)
_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


@dataclass(frozen=True)
class Pack:
    network: str
    channel: str
    category: str
    bot: str
    number: int
    size_text: str
    size_bytes: int
    filename: str
    restricted: bool


@dataclass
class ListOutcome:
    network: str
    channel: str
    ok: bool
    count: int
    error: str = ""


def parse_size(text: str) -> int:
    m = _SIZE_RE.match(text.strip())
    if not m:
        return 0
    return int(float(m.group(1)) * _UNITS[m.group(2).upper()])


def parse_list_response(text: str) -> list[tuple[int, str, str, str]]:
    result = []
    for raw in text.splitlines():
        m = _LINE_RE.match(_TAG_RE.sub("", raw).strip())
        if m:
            size = m.group(3) + m.group(4).upper() if m.group(3) else m.group(5)
            result.append((int(m.group(1)), m.group(2), size, m.group(6)))
    return result


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True)


def _error_text(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connessione rifiutata"
    return "errore di rete"


async def search_all(
    targets: list[tuple[Network, Channel]],
    query: str,
    timeout: float,
    on_packs: Callable[[list[Pack]], None],
    on_outcome: Callable[[ListOutcome], None],
    client: httpx.AsyncClient | None = None,
) -> None:
    own = client is None
    if own:
        client = _new_client()
    sem = asyncio.Semaphore(MAX_PARALLEL)

    async def one(network: Network, channel: Channel) -> None:
        url = (channel.list_url + ("&" if "?" in channel.list_url else "?")
               + "m=1&q=" + quote_plus(query))
        outcome = ListOutcome(network.name, channel.name, False, 0)
        packs: list[Pack] = []
        try:
            async with sem:
                resp = await client.get(url, timeout=timeout)
            if resp.status_code != 200:
                outcome.error = f"errore {resp.status_code}"
            else:
                text = read_text_tolerant(resp.content)
                packs = [
                    Pack(network.name, channel.name, channel.category, bot, num,
                         size, parse_size(size), fname, channel.restricted)
                    for num, bot, size, fname in parse_list_response(text)
                ]
                outcome.ok, outcome.count = True, len(packs)
        except httpx.HTTPError as exc:
            outcome.error = _error_text(exc)
        except Exception:
            outcome.error = "errore di rete"
        if packs:
            on_packs(packs)
        on_outcome(outcome)

    try:
        await asyncio.gather(*(one(n, c) for n, c in targets))
    finally:
        if own:
            await client.aclose()


async def check_list(channel: Channel, timeout: float,
                     client: httpx.AsyncClient | None = None) -> bool:
    own = client is None
    if own:
        client = _new_client()
    try:
        resp = await client.get(channel.list_url, timeout=timeout)
        return resp.status_code == 200
    except Exception:
        return False
    finally:
        if own:
            await client.aclose()
