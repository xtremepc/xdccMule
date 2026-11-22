"""Asyncio IRC client connection (no Qt, no external IRC libraries)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import socket
import ssl
from typing import Callable

import certifi

from xdccmule.core.archive import read_text_tolerant
from xdccmule.core.irc.protocol import (
    ctcp, ctcp_payload, parse_dcc_accept, parse_dcc_send, parse_line,
)
from xdccmule.core.models import Network

log = logging.getLogger(__name__)

VERSION_REPLY = "xdccMule 1.0"
NICKSERV_TIMEOUT = 10.0
MAX_NICK_RETRIES = 5
HAPPY_EYEBALLS_DELAY = 0.25     # seconds before also trying the next address of the server
JOIN_ERRORS = {"403", "405", "471", "473", "474", "475", "477", "520"}
_NICK_PREFIXES = "~&@%+"


class IrcError(Exception):
    """IRC failure; ``reason`` is a user-facing Italian message.

    ``temporary`` marks failures worth retrying later (network trouble, timeouts),
    as opposed to refusals (channel closed, server ERROR, nick taken).
    """

    def __init__(self, reason: str, *, temporary: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.temporary = temporary


class IrcJoinTimeout(IrcError):
    """The server never confirmed the JOIN (we may be in the channel without knowing)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason, temporary=True)


def ssl_context() -> ssl.SSLContext:
    """TLS context with certifi's CA bundle: a frozen app may not find the system ones."""
    return ssl.create_default_context(cafile=certifi.where())


def _clean(text: str) -> str:
    return text.replace("\r", "").replace("\n", "")


async def open_stream(host: str, port: int, ctx: ssl.SSLContext | None,
                      delay: float = HAPPY_EYEBALLS_DELAY
                      ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open the IRC stream, racing the server's addresses when it has several.

    asyncio's own happy eyeballs (``staggered_race``) drops an already connected
    socket unclosed when the caller is cancelled at the wrong moment: we resolve
    first and race the addresses ourselves, closing every socket we do not return.
    """
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"{host} non trovato")
    hostname = host if ctx else None
    if len(infos) == 1:
        return await asyncio.open_connection(infos[0][4][0], port, ssl=ctx,
                                             server_hostname=hostname)
    sock = await _race_connect(infos, delay)
    try:
        return await asyncio.open_connection(sock=sock, ssl=ctx, server_hostname=hostname)
    except BaseException:
        sock.close()
        raise


async def _race_connect(infos: list, delay: float) -> socket.socket:
    """Start one connection attempt per address, ``delay`` seconds apart (sooner when
    an attempt fails); the first to connect wins, the others are cancelled."""
    loop = asyncio.get_running_loop()
    socks: list[socket.socket] = []

    async def attempt(info) -> socket.socket:
        family, type_, proto, _, address = info
        sock = socket.socket(family, type_, proto)
        socks.append(sock)
        sock.setblocking(False)
        await loop.sock_connect(sock, address)
        return sock

    todo, pending = list(infos), set()
    winner: socket.socket | None = None
    errors: list[BaseException] = []
    returning = False
    try:
        while winner is None and (todo or pending):
            if todo:
                pending.add(asyncio.create_task(attempt(todo.pop(0))))
            done, pending = await asyncio.wait(pending, timeout=delay if todo else None,
                                               return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception() is not None:
                    errors.append(t.exception())
                elif winner is None:
                    winner = t.result()
        if winner is None:
            raise errors[-1]
        returning = True
        return winner
    finally:
        keep = False
        try:
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.wait(pending)
            keep = returning
        finally:
            for s in socks:
                if not (keep and s is winner):
                    s.close()


class IrcConnection:
    def __init__(self, network: Network, nick: str, on_event: Callable[[str, dict], None], *,
                 nickserv_timeout: float = NICKSERV_TIMEOUT) -> None:
        self.network = network
        self._base_nick = nick
        self._nick = nick
        self._on_event = on_event
        self._nickserv_timeout = nickserv_timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task | None = None
        self._write_lock = asyncio.Lock()
        self._registered = False
        self._closed = False
        self._disconnect_emitted = False
        self._reader_shutting_down = False
        self._nick_retries = 0
        self._welcome: asyncio.Future | None = None
        self._nickserv_seen: asyncio.Event | None = None
        self._channels: dict[str, set[str]] = {}            # joined channel (lower) → nicks
        self._joining: dict[str, tuple[asyncio.Future, set[str]]] = {}

    # ------------------------------------------------------------------ properties
    @property
    def connected(self) -> bool:
        return self._registered and not self._closed

    @property
    def nick(self) -> str:
        return self._nick

    @property
    def local_ip(self) -> str:
        if self._writer is None:
            return ""
        sock = self._writer.get_extra_info("sockname")
        return sock[0] if sock else ""

    # ------------------------------------------------------------------ public API
    async def connect(self, timeout: float = 30) -> None:
        if self._writer is not None:
            raise IrcError("Connessione già avviata")
        net = self.network
        loop = asyncio.get_running_loop()
        self._welcome = loop.create_future()
        self._nickserv_seen = asyncio.Event()
        try:
            async with asyncio.timeout(timeout):
                ctx = ssl_context() if net.ssl else None
                try:
                    self._reader, self._writer = await open_stream(net.server, net.port, ctx)
                except OSError as e:
                    raise IrcError(f"Impossibile connettersi a {net.server}:{net.port} ({e.strerror or e})",
                                   temporary=True) from e
                self._read_task = asyncio.create_task(self._read_loop())
                await self._send(f"NICK {self._nick}")
                await self._send(f"USER {self._base_nick} 0 * :xdccMule")
                await asyncio.shield(self._welcome)
        except TimeoutError:
            await self._shutdown("Timeout")
            raise IrcError(f"Timeout: {net.server} non ha risposto in tempo", temporary=True) from None
        except IrcError:
            await self._shutdown("Connessione fallita")
            raise
        except asyncio.CancelledError:
            await self._shutdown("Annullato")
            raise
        if net.nickserv_password:
            await self._send(f"PRIVMSG NickServ :IDENTIFY {_clean(net.nickserv_password)}")
            try:
                async with asyncio.timeout(self._nickserv_timeout):
                    await self._nickserv_seen.wait()
            except TimeoutError:
                self._emit("server_text", {"text": "Identificazione NickServ non confermata"})

    async def join(self, channel: str, timeout: float = 20) -> set[str]:
        self._require_connected()
        key = channel.lower()
        if key in self._channels:
            return set(self._channels[key])
        if key in self._joining:
            fut = self._joining[key][0]
        else:
            fut = asyncio.get_running_loop().create_future()
            self._joining[key] = (fut, set())
            await self._send(f"JOIN {_clean(channel)}")
        try:
            async with asyncio.timeout(timeout):
                return set(await asyncio.shield(fut))
        except TimeoutError:
            if self._joining.get(key, (None,))[0] is fut:
                del self._joining[key]
            raise IrcJoinTimeout(f"Timeout entrando in {channel}") from None

    async def privmsg(self, target: str, text: str) -> None:
        self._require_connected()
        await self._send(f"PRIVMSG {_clean(target)} :{_clean(text)}")

    async def ctcp(self, target: str, text: str) -> None:
        await self.privmsg(target, ctcp(text))

    async def close(self) -> None:
        if self._writer is not None and not self._closed and not self._writer.is_closing():
            with contextlib.suppress(Exception):
                async with asyncio.timeout(1):
                    await self._send("QUIT :xdccMule")
        await self._shutdown("Disconnesso")

    # ------------------------------------------------------------------ internals
    def _require_connected(self) -> None:
        if not self.connected:
            raise IrcError("Non connesso al server", temporary=True)

    def _emit(self, kind: str, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:
            log.exception("on_event(%s) failed", kind)

    async def _send(self, line: str) -> None:
        if self._writer is None or self._writer.is_closing():
            raise IrcError("Connessione chiusa", temporary=True)
        async with self._write_lock:
            try:
                self._writer.write(line.encode("utf-8") + b"\r\n")
                await self._writer.drain()
            except (ConnectionError, OSError) as e:
                raise IrcError(f"Errore di scrittura: {e}", temporary=True) from e

    async def _shutdown(self, reason: str) -> None:
        """Idempotent teardown; fires ``disconnected`` once if we were registered."""
        self._closed = True
        # Claim the event before any await: a concurrent close() may cancel
        # the read task while it is still tearing down.
        if self._registered and not self._disconnect_emitted:
            self._disconnect_emitted = True
            self._emit("disconnected", {"reason": reason})
        err = IrcError(f"Connessione chiusa ({reason})", temporary=True)
        if self._welcome is not None and not self._welcome.done():
            self._welcome.set_exception(err)
            self._welcome.exception()          # mark retrieved
        for fut, _ in self._joining.values():
            if not fut.done():
                fut.set_exception(err)
                fut.exception()
        self._joining.clear()
        task, current = self._read_task, asyncio.current_task()
        if task is current:
            self._reader_shutting_down = True
        elif task is not None and not task.done():
            if not self._reader_shutting_down:
                task.cancel()      # never cancel it mid-teardown: let it finish
            with contextlib.suppress(BaseException):
                await task
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(Exception):
                # shield: the close waiter future is shared by every wait_closed()
                async with asyncio.timeout(1):
                    await asyncio.shield(self._writer.wait_closed())

    async def _read_loop(self) -> None:
        reason = "Connessione chiusa dal server"
        try:
            while True:
                try:
                    raw = await self._reader.readline()
                except ValueError:                      # line longer than the limit
                    continue
                if not raw:
                    break
                line = read_text_tolerant(raw).rstrip("\r\n")
                if not line:
                    continue
                try:
                    await self._dispatch(line)
                except IrcError as e:
                    reason = e.reason
                    break
                except Exception:
                    log.exception("error handling IRC line %r", line)
        except asyncio.CancelledError:
            raise
        except (ConnectionError, OSError) as e:
            reason = f"Connessione persa ({e})"
        await self._shutdown(reason)

    async def _dispatch(self, line: str) -> None:
        m = parse_line(line)
        cmd, p = m.command.upper(), m.params
        if cmd == "PING":
            await self._send(f"PONG :{p[-1] if p else ''}")
        elif cmd == "001":
            if p:
                self._nick = p[0]
            self._registered = True
            if self._welcome is not None and not self._welcome.done():
                self._welcome.set_result(None)
            self._emit("server_text", {"text": " ".join(p[1:])})
        elif cmd in ("433", "432", "436") and not self._registered:
            await self._nick_rejected(cmd)
        elif cmd == "353" and len(p) >= 4:
            self._names(p[2], p[3])
        elif cmd == "366" and len(p) >= 2:
            self._end_names(p[1])
        elif cmd in JOIN_ERRORS and len(p) >= 2 and p[1].lower() in self._joining:
            fut, _ = self._joining.pop(p[1].lower())
            text = p[2] if len(p) > 2 else cmd
            if not fut.done():
                fut.set_exception(IrcError(f"Impossibile entrare in {p[1]}: {text}"))
            self._emit("server_text", {"text": f"{p[1]}: {text}"})
        elif cmd == "JOIN" and p:
            self._on_join(m.nick, p[0])
        elif cmd == "PART" and p:
            self._remove_nick(m.nick, p[0].lower())
            if m.nick.lower() == self._nick.lower():
                self._channels.pop(p[0].lower(), None)
            self._emit("part", {"nick": m.nick, "channel": p[0]})
        elif cmd == "KICK" and len(p) >= 2:
            if p[1].lower() == self._nick.lower():
                self._channels.pop(p[0].lower(), None)
            else:
                self._remove_nick(p[1], p[0].lower())
            self._emit("part", {"nick": p[1], "channel": p[0]})
        elif cmd == "QUIT":
            self._remove_nick(m.nick, None)
            self._emit("quit", {"nick": m.nick})
        elif cmd == "NICK" and p:
            self._on_nick(m.nick, p[0])
        elif cmd == "PRIVMSG" and len(p) >= 2:
            await self._on_privmsg(m, p[0], p[1])
        elif cmd == "NOTICE" and len(p) >= 2:
            self._on_notice(m, p[0], p[1])
        elif cmd == "ERROR":
            self._emit("server_text", {"text": p[-1] if p else "ERROR"})
            raise IrcError(p[-1] if p else "Errore dal server")
        elif cmd.isdigit():
            self._emit("server_text", {"text": " ".join(p[1:])})

    async def _nick_rejected(self, code: str) -> None:
        if self._nick_retries >= MAX_NICK_RETRIES:
            if self._welcome is not None and not self._welcome.done():
                self._welcome.set_exception(IrcError(f"Nick {self._base_nick} già in uso (anche le varianti)"))
            return
        self._nick_retries += 1
        self._nick = f"{self._base_nick}{random.randint(0, 999):03d}"
        await self._send(f"NICK {self._nick}")

    def _is_me(self, nick: str) -> bool:
        return nick.lower() == self._nick.lower()

    def _names(self, channel: str, names: str) -> None:
        key = channel.lower()
        target = self._joining[key][1] if key in self._joining else self._channels.get(key)
        if target is None:
            return
        for n in names.split():
            n = n.lstrip(_NICK_PREFIXES)
            if n:
                target.add(n)

    def _end_names(self, channel: str) -> None:
        key = channel.lower()
        if key in self._joining:
            fut, nicks = self._joining.pop(key)
            self._channels[key] = nicks
            if not fut.done():
                fut.set_result(set(nicks))
        nicks = self._channels.get(key)
        if nicks is not None:
            self._emit("names", {"channel": channel, "nicks": set(nicks)})

    def _on_join(self, nick: str, channel: str) -> None:
        key = channel.lower()
        if self._is_me(nick):
            return
        if key in self._channels:
            self._channels[key].add(nick)

    def _remove_nick(self, nick: str, key: str | None) -> None:
        for ch, nicks in self._channels.items():
            if key is None or ch == key:
                nicks.discard(nick)

    def _on_nick(self, old: str, new: str) -> None:
        if self._is_me(old):
            self._nick = new
        for nicks in self._channels.values():
            if old in nicks:
                nicks.discard(old)
                nicks.add(new)

    async def _on_privmsg(self, m, target: str, text: str) -> None:
        if "!" not in m.prefix or not self._is_me(target):
            return                                   # channel or server messages
        bot = m.nick
        payload = ctcp_payload(text)
        if payload is None:
            self._emit("bot_text", {"bot": bot, "text": text})
            return
        word = payload.split(" ", 1)[0].upper()
        if word == "DCC":
            offer = parse_dcc_send(payload)
            if offer is not None:
                self._emit("dcc_send", {"bot": bot, "offer": offer})
                return
            acc = parse_dcc_accept(payload)
            if acc is not None:
                filename, port, offset, token = acc
                self._emit("dcc_accept", {"bot": bot, "filename": filename, "port": port,
                                          "offset": offset, "token": token})
        elif word == "VERSION":
            await self._send(f"NOTICE {_clean(bot)} :{ctcp('VERSION ' + VERSION_REPLY)}")
        elif word == "PING":
            await self._send(f"NOTICE {_clean(bot)} :{ctcp(_clean(payload))}")

    def _on_notice(self, m, target: str, text: str) -> None:
        if "!" not in m.prefix:
            self._emit("server_text", {"text": text})
            return
        if not self._is_me(target) or ctcp_payload(text) is not None:
            return
        if m.nick.lower() == "nickserv" and self._nickserv_seen is not None:
            self._nickserv_seen.set()
        self._emit("bot_text", {"bot": m.nick, "text": text})
