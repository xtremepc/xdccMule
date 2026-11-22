"""In-process fake IRC server, fake XDCC bot and fake DCC sender for the tests."""
from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
from typing import Callable

from xdccmule.core.irc.protocol import _tokenize, ctcp, ctcp_payload, parse_line
from xdccmule.core.models import Network

SERVER_NAME = "fake.server"
LOCALHOST_INT = 2130706433          # 127.0.0.1 as a DCC integer
_CHUNK = 4096
_LINGER = 5.0                       # max wait for the receiver to close / ack


def net_for(server: "FakeIrcServer") -> Network:
    return Network(name="Finta", server="127.0.0.1", port=server.port)


class EventLog:
    """Recorder usable as IrcConnection's on_event callback (``events.append``)."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []
        self._changed = asyncio.Event()

    def append(self, kind: str, data: dict) -> None:
        self.events.append((kind, data))
        self._changed.set()

    def of(self, kind: str) -> list[dict]:
        return [d for k, d in self.events if k == kind]

    async def wait(self, kind: str, timeout: float = 1.0, count: int = 1) -> dict:
        async with asyncio.timeout(timeout):
            while len(self.of(kind)) < count:
                self._changed.clear()
                await self._changed.wait()
        return self.of(kind)[count - 1]


class _Client:
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        self.nick: str | None = None
        self.user = False
        self.registered = False
        self.channels: set[str] = set()


class FakeIrcServer:
    def __init__(self) -> None:
        self.nick_in_use: set[str] = set()
        self.channel_errors: dict[str, tuple[str, str]] = {}
        self.channel_nicks: dict[str, list[str]] = {}
        self.received: list[str] = []
        self.refuse_with = ""           # when set: answer registration with ERROR :<text> and close
        self.silent = False             # when True: record lines but never answer
        self.nickserv_reply = True
        self.bots: dict[str, FakeXdccBot] = {}
        self.port = 0
        self._server: asyncio.Server | None = None
        self._clients: list[_Client] = []
        self._tasks: set[asyncio.Task] = set()
        self._changed = asyncio.Event()

    # -- lifecycle
    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            self._server.close()
        for cl in list(self._clients):
            cl.writer.close()
        for bot in self.bots.values():
            bot.close()

    async def wait_stopped(self) -> None:
        self.stop()
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=2)
        for t in list(self._tasks):
            t.cancel()
        if self._server is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), 2)

    # -- helpers for tests
    def client(self, nick: str) -> _Client | None:
        for cl in self._clients:
            if cl.nick and cl.nick.lower() == nick.lower():
                return cl
        return None

    async def send_to(self, nick: str, line: str) -> None:
        cl = self.client(nick)
        if cl is None:
            raise KeyError(nick)
        await self._write(cl, line)

    async def wait_received(self, match: str | Callable[[str], bool], timeout: float = 1.0) -> bool:
        pred = match if callable(match) else (lambda line: line == match)
        try:
            async with asyncio.timeout(timeout):
                while not any(pred(line) for line in self.received):
                    self._changed.clear()
                    await self._changed.wait()
        except TimeoutError:
            return False
        return True

    # -- internals
    async def _write(self, cl: _Client, line: str) -> None:
        if cl.writer.is_closing():
            return
        cl.writer.write(line.encode("utf-8") + b"\r\n")
        with contextlib.suppress(ConnectionError):
            await cl.writer.drain()

    def _nick_taken(self, nick: str, me: _Client) -> bool:
        low = nick.lower()
        if low in {n.lower() for n in self.nick_in_use} or low in self.bots:
            return True
        return any(c is not me and c.nick and c.nick.lower() == low for c in self._clients)

    def _channel_members(self, channel: str) -> list[str]:
        key = channel.lower()
        names = [n for ch, ns in self.channel_nicks.items() if ch.lower() == key for n in ns]
        names += [b.nick for b in self.bots.values() if b.in_channel(channel) and b.nick not in names]
        names += [c.nick for c in self._clients if key in c.channels and c.nick]
        return names

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._tasks.add(task)
        cl = _Client(writer)
        self._clients.append(cl)
        try:
            while line := await reader.readline():
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                self.received.append(text)
                self._changed.set()
                if not self.silent:
                    await self._dispatch(cl, text)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._clients.remove(cl)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            self._tasks.discard(task)

    async def _dispatch(self, cl: _Client, text: str) -> None:
        m = parse_line(text)
        cmd, p = m.command.upper(), m.params
        me = cl.nick or "*"
        if cmd == "NICK" and p:
            if self._nick_taken(p[0], cl):
                await self._write(cl, f":{SERVER_NAME} 433 {me} {p[0]} :Nickname is already in use")
                return
            cl.nick = p[0]
            await self._maybe_welcome(cl)
        elif cmd == "USER":
            cl.user = True
            await self._maybe_welcome(cl)
        elif cmd == "PING":
            await self._write(cl, f":{SERVER_NAME} PONG {SERVER_NAME} :{p[-1] if p else ''}")
        elif cmd == "JOIN" and p:
            await self._join(cl, p[0])
        elif cmd == "PRIVMSG" and len(p) >= 2:
            await self._privmsg(cl, p[0], p[1])
        elif cmd == "QUIT":
            cl.writer.close()

    async def _maybe_welcome(self, cl: _Client) -> None:
        if cl.nick and cl.user and not cl.registered:
            cl.registered = True
            if self.refuse_with:
                await self._write(cl, f"ERROR :{self.refuse_with}")
                cl.writer.close()
                return
            await self._write(cl, f":{SERVER_NAME} 001 {cl.nick} :Welcome to the Fake IRC Network {cl.nick}")
            await self._write(cl, f":{SERVER_NAME} 376 {cl.nick} :End of /MOTD command.")

    async def _join(self, cl: _Client, channel: str) -> None:
        err = next((v for k, v in self.channel_errors.items() if k.lower() == channel.lower()), None)
        if err:
            await self._write(cl, f":{SERVER_NAME} {err[0]} {cl.nick} {channel} :{err[1]}")
            return
        cl.channels.add(channel.lower())
        await self._write(cl, f":{cl.nick}!u@127.0.0.1 JOIN :{channel}")
        await self._write(cl, f":{SERVER_NAME} 353 {cl.nick} = {channel} :{' '.join(self._channel_members(channel))}")
        await self._write(cl, f":{SERVER_NAME} 366 {cl.nick} {channel} :End of /NAMES list.")

    async def _privmsg(self, cl: _Client, target: str, text: str) -> None:
        if target.lower() == "nickserv":
            if self.nickserv_reply and text.upper().startswith("IDENTIFY"):
                await self._write(cl, f":NickServ!services@{SERVER_NAME} NOTICE {cl.nick} "
                                      ":Password accepted - you are now recognized.")
            return
        bot = self.bots.get(target.lower())
        if bot is not None:
            await bot.on_privmsg(cl.nick, text)

    async def bot_say(self, bot_nick: str, command: str, to: str, text: str) -> None:
        cl = self.client(to)
        if cl is not None:
            await self._write(cl, f":{bot_nick}!bot@127.0.0.1 {command} {to} :{text}")


class FakeDccSender:
    """Sends ``payload[offset:]`` over one DCC connection (active or passive)."""

    def __init__(self, payload: bytes, *, offset: int = 0, drop_after: int | None = None,
                 ack_check: bool = False, hold_after: int | None = None,
                 chunk_delay: float = 0.0) -> None:
        self.payload = payload
        self.chunk_delay = chunk_delay     # pause after every chunk (a slow bot)
        self.offset = offset
        self.drop_after = drop_after
        self.hold_after = hold_after       # pause there until unhold() (transfer stays open)
        self.unheld = asyncio.Event()
        self.ack_check = ack_check
        self.sent = 0
        self.acks: list[int] = []
        self._server: asyncio.Server | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self._done = asyncio.Event()

    async def listen(self) -> int:
        self._server = await asyncio.start_server(self._on_connect, "127.0.0.1", 0)
        return self._server.sockets[0].getsockname()[1]

    async def connect_to(self, host: str, port: int) -> None:
        try:
            reader, writer = await asyncio.open_connection(host, port)
        except OSError:
            self._done.set()
            raise
        self._task = asyncio.create_task(self._serve(reader, writer))

    async def wait_done(self) -> None:
        await self._done.wait()

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
        if self._writer is not None:
            self._writer.close()
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._done.set()

    async def _on_connect(self, reader, writer) -> None:
        if self._writer is not None:           # one transfer per sender
            writer.close()
            return
        self._server.close()
        self._task = asyncio.current_task()
        await self._serve(reader, writer)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        acks = asyncio.create_task(self._read_acks(reader))
        try:
            pos = self.offset
            end = len(self.payload)
            if self.drop_after is not None:
                end = min(end, self.drop_after)
            while pos < end:
                limit = end
                if self.hold_after is not None and pos < self.hold_after:
                    limit = min(end, self.hold_after)
                chunk = self.payload[pos:min(pos + _CHUNK, limit)]
                writer.write(chunk)
                await writer.drain()
                pos += len(chunk)
                self.sent += len(chunk)
                if self.chunk_delay:
                    await asyncio.sleep(self.chunk_delay)
                if self.hold_after is not None and pos >= self.hold_after:
                    await self.unheld.wait()
                    self.hold_after = None
            dropped = self.drop_after is not None and end < len(self.payload)
            # End (graceful or a drop): wait for the final ack (ack_check), otherwise
            # half-close and wait for the receiver to close, so unread acks never
            # turn our close into a RST that loses data the receiver hasn't read yet.
            final = len(self.payload)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_LINGER):
                    if self.ack_check and not dropped:
                        while not (self.acks and self.acks[-1] >= final) and not acks.done():
                            await asyncio.sleep(0.005)
                    else:
                        if writer.can_write_eof():
                            writer.write_eof()
                        await asyncio.shield(acks)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            acks.cancel()
            with contextlib.suppress(BaseException):
                await acks
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            self._done.set()

    async def _read_acks(self, reader: asyncio.StreamReader) -> None:
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError):
            while True:
                self.acks.append(int.from_bytes(await reader.readexactly(4), "big"))


_XDCC_SEND = re.compile(r"^xdcc\s+send\s+#?(\d+)\s*$", re.I)


class FakeXdccBot:
    """Virtual user living inside a FakeIrcServer that answers ``xdcc send #N``."""

    def __init__(self, server: FakeIrcServer, nick: str, *, payload: bytes = b"",
                 filename: str = "file.bin", packs: dict[int, tuple[str, bytes]] | None = None,
                 passive: bool = False, drop_after: int | None = None,
                 queue_position: int | None = None, support_resume: bool = False,
                 ack_check: bool = False, channels: list[str] | None = None,
                 hold_after: int | None = None, chunk_delay: float = 0.0) -> None:
        self.server = server
        self.chunk_delay = chunk_delay        # seconds after each 4 KB chunk: a slow bot
        self.nick = nick
        self.packs = packs if packs is not None else {1: (filename, payload)}
        self.passive = passive
        self.drop_after = drop_after          # applied to the first transfer only
        self.hold_after = hold_after          # first transfer pauses there until unhold()
        self.queue_position = queue_position
        self.support_resume = support_resume
        self.ack_check = ack_check
        self.channels = None if channels is None else {c.lower() for c in channels}
        self.senders: list[FakeDccSender] = []
        self.requests: list[int] = []
        self._released = asyncio.Event()
        self._pending: dict[str, FakeDccSender] = {}   # "port:<n>" / "token:<t>" → sender
        self._tasks: set[asyncio.Task] = set()
        server.bots[nick.lower()] = self

    def in_channel(self, channel: str) -> bool:
        return self.channels is None or channel.lower() in self.channels

    def release(self) -> None:
        self._released.set()

    def unhold(self) -> None:
        for s in self.senders:
            s.unheld.set()

    def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        for s in self.senders:
            s.close()

    async def _say(self, to: str, text: str, command: str = "NOTICE") -> None:
        await self.server.bot_say(self.nick, command, to, text)

    async def on_privmsg(self, sender_nick: str, text: str) -> None:
        payload = ctcp_payload(text)
        if payload is not None:
            await self._on_ctcp(sender_nick, payload)
            return
        m = _XDCC_SEND.match(text.strip())
        if not m:
            return
        num = int(m.group(1))
        self.requests.append(num)
        if num not in self.packs:
            await self._say(sender_nick, "** Invalid Pack Number, Try Again")
            return
        task = asyncio.create_task(self._send_pack(sender_nick, num))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send_pack(self, to: str, num: int) -> None:
        filename, data = self.packs[num]
        if self.queue_position is not None:
            await self._say(to, f"** All Slots Full, Added you to the main queue in position {self.queue_position}")
            await self._released.wait()
        drop, self.drop_after = self.drop_after, None
        hold, self.hold_after = self.hold_after, None
        sender = FakeDccSender(data, drop_after=drop, ack_check=self.ack_check, hold_after=hold,
                               chunk_delay=self.chunk_delay)
        self.senders.append(sender)
        name = f'"{filename}"' if " " in filename else filename
        if self.passive:
            token = str(secrets.randbelow(10**6))
            self._pending[f"token:{token}"] = sender
            offer = f"DCC SEND {name} {LOCALHOST_INT} 0 {len(data)} {token}"
        else:
            port = await sender.listen()
            self._pending[f"port:{port}"] = sender
            offer = f"DCC SEND {name} {LOCALHOST_INT} {port} {len(data)}"
        await self._say(to, ctcp(offer), "PRIVMSG")

    async def _on_ctcp(self, nick: str, payload: str) -> None:
        t = _tokenize(payload) or []
        if len(t) < 2 or t[0].upper() != "DCC":
            return
        kind = t[1].upper()
        if kind == "RESUME" and self.support_resume and len(t) >= 5:
            file, port, offset = t[2], t[3], int(t[4])
            token = t[5] if len(t) > 5 else None
            sender = self._pending.get(f"token:{token}") if token else self._pending.get(f"port:{port}")
            if sender is None:
                return
            sender.offset = offset
            name = f'"{file}"' if " " in file else file
            reply = f"DCC ACCEPT {name} {port} {offset}" + (f" {token}" if token else "")
            await self._say(nick, ctcp(reply), "PRIVMSG")
        elif kind == "SEND" and len(t) >= 7:
            ip, port, token = t[3], int(t[4]), t[6]
            sender = self._pending.pop(f"token:{token}", None)
            if sender is None or port == 0:
                return
            host = ip if "." in ip or ":" in ip else ".".join(str((int(ip) >> s) & 255) for s in (24, 16, 8, 0))
            await sender.connect_to(host, port)
