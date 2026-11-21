"""Pure IRC / CTCP / DCC parsing helpers (no networking)."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass


@dataclass
class Message:
    prefix: str
    command: str
    params: list[str]

    @property
    def nick(self) -> str:
        return self.prefix.split("!", 1)[0]


def parse_line(line: str) -> Message:
    line = line.rstrip("\r\n")
    if line.startswith("@"):
        _, _, line = line.partition(" ")
        line = line.lstrip(" ")
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
        line = line.lstrip(" ")
    trailing: str | None = None
    if line.startswith(":"):
        trailing, line = line[1:], ""
    elif " :" in line:
        line, trailing = line.split(" :", 1)
    parts = line.split()
    command = parts[0] if parts else ""
    params = parts[1:]
    if trailing is not None:
        params.append(trailing)
    return Message(prefix, command, params)


def ctcp(text: str) -> str:
    return f"\x01{text}\x01"


def ctcp_payload(text: str) -> str | None:
    if len(text) >= 2 and text.startswith("\x01"):
        body = text[1:]
        return body[:-1] if body.endswith("\x01") else body
    return None


@dataclass
class DccOffer:
    filename: str
    ip: str
    port: int
    size: int
    token: str | None

    @property
    def passive(self) -> bool:
        return self.port == 0 and self.token is not None


def _tokenize(payload: str) -> list[str] | None:
    """Split on spaces, keeping a double-quoted token (with spaces) whole."""
    tokens: list[str] = []
    s = payload.strip()
    i = 0
    while i < len(s):
        if s[i] == " ":
            i += 1
        elif s[i] == '"':
            end = s.find('"', i + 1)
            if end == -1:
                return None
            tokens.append(s[i + 1:end])
            i = end + 1
        else:
            end = s.find(" ", i)
            end = len(s) if end == -1 else end
            tokens.append(s[i:end])
            i = end
    return tokens


def _parse_ip(text: str) -> str | None:
    if text.isdigit():
        n = int(text)
        return str(ipaddress.IPv4Address(n)) if n <= 0xFFFFFFFF else None
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


def _uint(text: str) -> int | None:
    return int(text) if text.isascii() and text.isdigit() else None


def parse_dcc_send(payload: str) -> DccOffer | None:
    t = _tokenize(payload)
    if not t or len(t) < 4 or t[0].upper() != "DCC" or t[1].upper() != "SEND":
        return None
    filename, ip = t[2], _parse_ip(t[3]) if len(t) > 3 else None
    port = _uint(t[4]) if len(t) > 4 else None
    if not filename or ip is None or port is None or port > 65535:
        return None
    size = 0
    token = None
    if len(t) > 5:
        size = _uint(t[5])
        if size is None:
            return None
    if len(t) > 6:
        token = t[6]
    return DccOffer(filename, ip, port, size, token)


def parse_dcc_accept(payload: str) -> tuple[str, int, int, str | None] | None:
    t = _tokenize(payload)
    if not t or len(t) < 5 or t[0].upper() != "DCC" or t[1].upper() != "ACCEPT":
        return None
    port, offset = _uint(t[3]), _uint(t[4])
    if port is None or offset is None or not t[2]:
        return None
    return t[2], port, offset, t[5] if len(t) > 5 else None


def _q(name: str) -> str:
    return f'"{name}"' if " " in name else name


def format_dcc_resume(filename: str, port: int, offset: int, token: str | None) -> str:
    s = f"DCC RESUME {_q(filename)} {port} {offset}"
    return f"{s} {token}" if token is not None else s


def format_dcc_send_reply(filename: str, ip_int: int, port: int, size: int, token: str) -> str:
    return f"DCC SEND {_q(filename)} {ip_int} {port} {size} {token}"


_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f:*?"<>|]')


def safe_filename(name: str) -> str:
    base = re.split(r"[/\\]", name)[-1]
    base = _FORBIDDEN.sub("", base).replace("..", "")
    base = base.strip(" .")
    return base or "file"
