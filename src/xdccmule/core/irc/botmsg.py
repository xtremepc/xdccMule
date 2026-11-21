"""Classify free-text notices sent by XDCC bots (English and Italian)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Kind = Literal["queued", "invalid_pack", "denied", "removed", "already_queued", "info"]

_MIRC = re.compile(r"\x03(?:\d{1,2}(?:,\d{1,2})?)?|[\x02\x0f\x16\x1d\x1f\x1e]")
_POSITION = re.compile(r"(?:position|posizione)\D{0,3}(\d+)", re.I)
_INVALID = re.compile(r"invalid pack|pack(?:et)?\s+(?:number\s+)?(?:does not exist|not found)|"
                      r"pacchett?o non (?:valido|esiste|trovato)|numero.{0,20}non valido", re.I)
_ALREADY = re.compile(r"already (?:requested|queued|in (?:the |my )?queue)|"
                      r"(?:hai )?già (?:richiesto|in coda)|gia(?:'|’)? richiesto", re.I)
_DENIED = re.compile(r"denied|not allowed|must be on|negato|non (?:sei|puoi)\b.{0,30}(?:autorizzat|richiedere)", re.I)
# "queue is full / try again later": the request was refused, nothing will come
_FULL = re.compile(r"\bis full\b|\bqueue full\b|\bpien[ao]\b|try again later|riprova(?:re)? più tardi", re.I)
# the bot dropped us from its queue (manually or after waiting too long)
_REMOVED = re.compile(r"removed you|giving up|rimoss[oa] dalla coda|ti ho rimosso|tolto dalla coda", re.I)
# an explicit place in the queue (with or without the position number)
_QUEUED = re.compile(r"added you to (?:the |my )?(?:\w+ )?queue|messo in coda|aggiunto alla coda|accodato", re.I)


@dataclass
class BotEvent:
    kind: Kind
    position: int | None
    text: str


def classify_bot_message(text: str) -> BotEvent:
    clean = _MIRC.sub("", text).strip()
    if _INVALID.search(clean):
        return BotEvent("invalid_pack", None, clean)
    if _ALREADY.search(clean):
        return BotEvent("already_queued", None, clean)
    if _REMOVED.search(clean):
        return BotEvent("removed", None, clean)
    if _DENIED.search(clean) or _FULL.search(clean):
        return BotEvent("denied", None, clean)
    pos = _POSITION.search(clean)
    if pos or _QUEUED.search(clean):
        return BotEvent("queued", int(pos.group(1)) if pos else None, clean)
    return BotEvent("info", None, clean)
