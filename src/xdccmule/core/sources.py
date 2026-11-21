"""Finding other bots that offer the same file (no Qt)."""
from __future__ import annotations

import re
from typing import Callable

from .names import norm_name
from .search import Pack, search_all

_WORD_RE = re.compile(r"[^\W_]+")
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,5}$")
MAX_WORDS = 4
MIN_WORD = 3


def _base_name(filename: str) -> str:
    return _EXT_RE.sub("", filename.strip())


def query_for(filename: str) -> str:
    base = _base_name(filename)
    words = _WORD_RE.findall(base)
    good = [(i, w) for i, w in enumerate(words) if len(w) >= MIN_WORD]
    if not good:
        return base
    best = sorted(good, key=lambda t: (-len(t[1]), t[0]))[:MAX_WORDS]
    return " ".join(w for _, w in sorted(best))


def group_of(pack: Pack) -> tuple[str, str]:
    return (pack.network.casefold(), pack.bot.split("|")[0].casefold())


def matching_sources(pack: Pack, candidates: list[Pack]) -> list[Pack]:
    name = norm_name(pack.filename)
    own = (pack.network, pack.bot)
    seen = {own}
    result: list[Pack] = []
    for c in candidates:
        key = (c.network, c.bot)
        if key in seen or c.size_text != pack.size_text or norm_name(c.filename) != name:
            continue
        seen.add(key)
        result.append(c)
    return result


def place_of(pack: Pack) -> tuple[str, str]:
    return (pack.network.casefold(), pack.channel.casefold())


def rank_sources(pack: Pack, sources: list[Pack], used_groups: set[tuple[str, str]],
                 used_places: set[tuple[str, str]] = frozenset()) -> list[Pack]:
    """New bot groups first; among them, those on a channel/network the primary and the
    sources in use are not on (spread the load instead of leeching one channel)."""
    own_group, own_place = group_of(pack), place_of(pack)
    places = {own_place, *used_places}

    def tier(s: Pack) -> int:
        g = group_of(s)
        if g not in used_groups and g != own_group:
            return 0 if place_of(s) not in places else 1
        if place_of(s) != own_place:
            return 2
        return 3

    return sorted(sources, key=tier)  # stable: original order within a tier


async def find_sources(pack: Pack, targets, search_fn: Callable = search_all,
                       timeout: float = 5.0) -> list[Pack]:
    found: list[Pack] = []
    await search_fn(targets, query_for(pack.filename), timeout,
                    found.extend, lambda outcome: None)
    return matching_sources(pack, found)
