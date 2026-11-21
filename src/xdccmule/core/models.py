"""Plain data models (no Qt)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Channel:
    name: str
    list_url: str
    category: str
    restricted: bool
    enabled: bool = True
    last_check: str | None = None
    last_ok: bool | None = None


@dataclass
class Network:
    name: str
    server: str
    port: int = 6667
    ssl: bool = False
    site: str = ""
    nickserv_password: str = ""
    channels: list[Channel] = field(default_factory=list)
