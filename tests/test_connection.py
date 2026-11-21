import asyncio

import pytest

from xdccmule.core.irc import connection as connection_mod
from xdccmule.core.irc.connection import IrcConnection, IrcError, IrcJoinTimeout
from xdccmule.core.irc.protocol import DccOffer, format_dcc_resume, format_dcc_send_reply

from fakes import EventLog, FakeDccSender, FakeXdccBot, net_for


@pytest.fixture
async def client(fake_server):
    """Factory: build IrcConnections closed automatically after the test."""
    made: list[IrcConnection] = []

    def make(nick="mule", net=None, **kw):
        events = EventLog()
        c = IrcConnection(net or net_for(fake_server), nick, events.append, **kw)
        made.append(c)
        return c, events

    yield make
    for c in made:
        await c.close()


async def test_connect_and_welcome(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    assert c.connected and c.nick == "mule"
    assert c.local_ip == "127.0.0.1"
    assert "NICK mule" in fake_server.received
    assert any(line.startswith("USER mule ") for line in fake_server.received)


async def test_connect_retries_nick_in_use(fake_server, client):
    fake_server.nick_in_use = {"mule"}
    c, events = client()
    await c.connect(timeout=1)
    assert c.connected and c.nick.startswith("mule") and c.nick != "mule"
    assert len(c.nick) == len("mule") + 3 and c.nick[4:].isdigit()


async def test_connect_gives_up_after_five_retries(fake_server, client, monkeypatch):
    import xdccmule.core.irc.connection as conn
    monkeypatch.setattr(conn.random, "randint", lambda a, b: 7)   # always "mule007"
    fake_server.nick_in_use = {"mule", "mule007"}
    c, _ = client()
    with pytest.raises(IrcError) as e:
        await c.connect(timeout=1)
    assert "nick" in e.value.reason.lower()
    assert sum(1 for line in fake_server.received if line.startswith("NICK")) == 6
    assert not c.connected


async def test_connect_refused_port_gives_reason(client):
    from xdccmule.core.models import Network
    c, _ = client(net=Network(name="x", server="127.0.0.1", port=1))
    with pytest.raises(IrcError) as e:
        await c.connect(timeout=1)
    assert e.value.reason and not c.connected


async def test_connect_timeout_when_no_welcome(fake_server, client):
    fake_server.silent = True
    c, _ = client()
    with pytest.raises(IrcError) as e:
        await c.connect(timeout=0.3)
    assert "timeout" in e.value.reason.lower() or "tempo" in e.value.reason.lower()


async def test_ping_pong(fake_server, client):
    c, _ = client()
    await c.connect(timeout=1)
    await fake_server.send_to("mule", "PING :x")
    assert await fake_server.wait_received("PONG :x")


async def test_join_returns_nicks(fake_server, client):
    fake_server.channel_nicks["#irc-HD"] = ["@HD|1080-Silvan|01", "+altro", "~a", "&b", "%c"]
    c, events = client()
    await c.connect(timeout=1)
    nicks = await c.join("#irc-HD", timeout=1)
    assert {"HD|1080-Silvan|01", "altro", "a", "b", "c", "mule"} <= nicks
    names = events.of("names")
    assert names and names[-1]["channel"] == "#irc-HD" and "altro" in names[-1]["nicks"]


async def test_join_already_inside_does_not_rejoin(fake_server, client):
    fake_server.channel_nicks["#c"] = ["bot"]
    c, _ = client()
    await c.connect(timeout=1)
    first = await c.join("#c", timeout=1)
    second = await c.join("#C", timeout=1)
    assert first == second
    assert sum(1 for line in fake_server.received if line.startswith("JOIN")) == 1


async def test_join_refused_gives_reason(fake_server, client):
    fake_server.channel_errors["#chiuso"] = ("473", "Cannot join channel (+i)")
    c, _ = client()
    await c.connect(timeout=1)
    with pytest.raises(IrcError) as e:
        await c.join("#chiuso", timeout=1)
    assert "+i" in e.value.reason
    assert not isinstance(e.value, IrcJoinTimeout) and not e.value.temporary


@pytest.mark.parametrize("code", ["471", "474", "475", "477", "520"])
async def test_join_refused_codes(fake_server, client, code):
    fake_server.channel_errors["#no"] = (code, f"motivo {code}")
    c, _ = client()
    await c.connect(timeout=1)
    with pytest.raises(IrcError) as e:
        await c.join("#no", timeout=1)
    assert f"motivo {code}" in e.value.reason


async def test_join_timeout(fake_server, client):
    c, _ = client()
    await c.connect(timeout=1)
    fake_server.silent = True
    with pytest.raises(IrcJoinTimeout) as e:
        await c.join("#muto", timeout=0.2)
    assert e.value.temporary


async def test_connect_refused_is_temporary(client):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]          # closed again: nobody listens there
    from xdccmule.core.models import Network
    c, _ = client(net=Network(name="Chiusa", server="127.0.0.1", port=port))
    with pytest.raises(IrcError) as e:
        await c.connect(timeout=1)
    assert e.value.temporary


def test_ssl_context_uses_certifi(monkeypatch):
    import certifi
    seen = {}

    def fake(*a, **kw):
        seen.update(kw)
        return "ctx"
    monkeypatch.setattr(connection_mod.ssl, "create_default_context", fake)
    assert connection_mod.ssl_context() == "ctx"
    assert seen["cafile"] == certifi.where()


async def test_part_and_quit_events(fake_server, client):
    fake_server.channel_nicks["#c"] = ["bot", "altro"]
    c, events = client()
    await c.connect(timeout=1)
    await c.join("#c", timeout=1)
    await fake_server.send_to("mule", ":bot!b@h PART #c :ciao")
    await fake_server.send_to("mule", ":altro!a@h QUIT :bye")
    await events.wait("quit")
    assert events.of("part")[-1]["nick"] == "bot"
    assert events.of("quit")[-1]["nick"] == "altro"
    assert "bot" not in await c.join("#c")


async def test_dcc_send_event(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    await fake_server.send_to(
        "mule", ":Bot!b@h PRIVMSG mule :\x01DCC SEND file.mkv 2130706433 5000 100\x01")
    data = await events.wait("dcc_send")
    assert data["bot"] == "Bot"
    assert data["offer"] == DccOffer("file.mkv", "127.0.0.1", 5000, 100, None)


async def test_dcc_accept_event(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    await fake_server.send_to("mule", ":Bot!b@h PRIVMSG mule :\x01DCC ACCEPT file.mkv 5000 42 tok\x01")
    data = await events.wait("dcc_accept")
    assert data == {"bot": "Bot", "filename": "file.mkv", "port": 5000, "offset": 42, "token": "tok"}


async def test_channel_messages_and_ctcp_in_channel_are_ignored(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    await fake_server.send_to("mule", ":Bot!b@h PRIVMSG #c :\x01DCC SEND f 2130706433 5000 1\x01")
    await fake_server.send_to("mule", ":Bot!b@h PRIVMSG #c :ciao a tutti")
    await fake_server.send_to("mule", ":Bot!b@h NOTICE mule :sentinella")
    await events.wait("bot_text")
    assert events.of("dcc_send") == []
    assert [d["text"] for d in events.of("bot_text")] == ["sentinella"]


async def test_bot_text_and_server_text(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    await fake_server.send_to("mule", ":Bot!b@h PRIVMSG mule :ciao")
    await fake_server.send_to("mule", ":fake.server NOTICE mule :avviso del server")
    await fake_server.send_to("mule", ":fake.server 372 mule :- motd")
    await events.wait("bot_text")
    await asyncio.sleep(0.05)
    texts = [d["text"] for d in events.of("server_text")]
    assert "avviso del server" in texts and any("motd" in t for t in texts)
    assert events.of("bot_text")[0] == {"bot": "Bot", "text": "ciao"}


async def test_ctcp_version_reply(fake_server, client):
    c, _ = client()
    await c.connect(timeout=1)
    await fake_server.send_to("mule", ":Bot!b@h PRIVMSG mule :\x01VERSION\x01")
    assert await fake_server.wait_received("NOTICE Bot :\x01VERSION xdccMule 1.0\x01")


async def test_on_event_exception_does_not_kill_loop(fake_server):
    seen = []

    def cb(kind, data):
        seen.append(kind)
        if kind == "bot_text":
            raise RuntimeError("boom")

    c = IrcConnection(net_for(fake_server), "mule", cb)
    try:
        await c.connect(timeout=1)
        await fake_server.send_to("mule", ":Bot!b@h PRIVMSG mule :uno")
        await fake_server.send_to("mule", "PING :vivo")
        assert await fake_server.wait_received("PONG :vivo")
        assert c.connected and "bot_text" in seen
    finally:
        await c.close()


async def test_privmsg_and_ctcp_strip_newlines(fake_server, client):
    c, _ = client()
    await c.connect(timeout=1)
    await c.privmsg("Bot", "xdcc send #1\r\nQUIT :x")
    await c.ctcp("Bot", "PING 1")
    assert await fake_server.wait_received("PRIVMSG Bot :\x01PING 1\x01")
    assert "PRIVMSG Bot :xdcc send #1QUIT :x" in fake_server.received


async def test_nickserv_identify(fake_server, client):
    net = net_for(fake_server)
    net.nickserv_password = "segreta"
    c, events = client(net=net)
    await c.connect(timeout=1)
    assert "PRIVMSG NickServ :IDENTIFY segreta" in fake_server.received
    assert any(d["bot"] == "NickServ" for d in events.of("bot_text"))


async def test_nickserv_without_reply_returns_after_timeout(fake_server, client):
    fake_server.nickserv_reply = False
    net = net_for(fake_server)
    net.nickserv_password = "segreta"
    c, events = client(net=net, nickserv_timeout=0.2)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await c.connect(timeout=1)
    assert c.connected and 0.15 <= loop.time() - t0 < 1
    assert any(d["text"] == "Identificazione NickServ non confermata" for d in events.of("server_text"))


async def test_disconnect_event(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    fake_server.stop()
    data = await events.wait("disconnected")
    assert data["reason"]
    assert not c.connected
    await c.close()
    assert len(events.of("disconnected")) == 1


async def test_close_racing_server_drop_fires_disconnected_once(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    real_wait_closed = c._writer.wait_closed

    async def slow_wait_closed():
        await asyncio.sleep(0.2)
        await real_wait_closed()

    c._writer.wait_closed = slow_wait_closed      # widen the read task's teardown window
    fake_server.stop()
    async with asyncio.timeout(1):
        while c.connected:
            await asyncio.sleep(0.005)
    assert not c._read_task.done()                # read task is inside _shutdown
    await c.close()
    assert len(events.of("disconnected")) == 1


async def test_cancelled_connect_tears_down(fake_server, client):
    fake_server.silent = True
    c, events = client()
    task = asyncio.create_task(c.connect(timeout=5))
    assert await fake_server.wait_received(lambda l: l.startswith("NICK"))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not c.connected and c._read_task.done()
    async with asyncio.timeout(1):
        while fake_server._clients:
            await asyncio.sleep(0.005)
    assert events.of("disconnected") == []


async def test_close_fires_disconnected_once(fake_server, client):
    c, events = client()
    await c.connect(timeout=1)
    await c.close()
    await c.close()
    assert not c.connected
    assert len(events.of("disconnected")) == 1
    assert await fake_server.wait_received(lambda l: l.startswith("QUIT"))
    with pytest.raises(IrcError):
        await c.privmsg("Bot", "ciao")


# ---------------------------------------------------------------- fake XDCC bot

async def _read_all(host, port, *, ack=False):
    r, w = await asyncio.open_connection(host, port)
    data = b""
    try:
        while chunk := await r.read(65536):
            data += chunk
            if ack:
                w.write(len(data).to_bytes(4, "big"))
                await w.drain()
    finally:
        w.close()
        await w.wait_closed()
    return data


async def _ready(fake_server, client, bot_nick="HD|Bot"):
    fake_server.channel_nicks["#irc-HD"] = []
    c, events = client()
    await c.connect(timeout=1)
    nicks = await c.join("#irc-HD", timeout=1)
    assert bot_nick in nicks
    return c, events


async def test_bot_active_send(fake_server, client):
    payload = bytes(range(256)) * 100
    bot = FakeXdccBot(fake_server, "HD|Bot", filename="film.mkv", payload=payload)
    c, events = await _ready(fake_server, client)
    await c.privmsg("HD|Bot", "xdcc send #1")
    offer = (await events.wait("dcc_send"))["offer"]
    assert (offer.filename, offer.ip, offer.size, offer.passive) == ("film.mkv", "127.0.0.1", len(payload), False)
    assert await _read_all(offer.ip, offer.port) == payload
    await bot.senders[-1].wait_done()
    assert bot.senders[-1].sent == len(payload)


async def test_bot_invalid_pack(fake_server, client):
    FakeXdccBot(fake_server, "HD|Bot", packs={3: ("a.bin", b"abc")})
    c, events = await _ready(fake_server, client)
    await c.privmsg("HD|Bot", "xdcc send #1")
    data = await events.wait("bot_text")
    assert data == {"bot": "HD|Bot", "text": "** Invalid Pack Number, Try Again"}


async def test_bot_queue_then_release(fake_server, client):
    bot = FakeXdccBot(fake_server, "HD|Bot", payload=b"x" * 10, queue_position=4)
    c, events = await _ready(fake_server, client)
    await c.privmsg("HD|Bot", "xdcc send #1")
    data = await events.wait("bot_text")
    assert data["text"] == "** All Slots Full, Added you to the main queue in position 4"
    await asyncio.sleep(0.05)
    assert events.of("dcc_send") == []
    bot.release()
    offer = (await events.wait("dcc_send"))["offer"]
    assert await _read_all(offer.ip, offer.port) == b"x" * 10


async def test_bot_drop_after(fake_server, client):
    bot = FakeXdccBot(fake_server, "HD|Bot", payload=b"y" * 50000, drop_after=20000)
    c, events = await _ready(fake_server, client)
    await c.privmsg("HD|Bot", "xdcc send #1")
    offer = (await events.wait("dcc_send"))["offer"]
    assert await _read_all(offer.ip, offer.port) == b"y" * 20000
    await bot.senders[-1].wait_done()
    assert bot.senders[-1].sent == 20000


async def test_bot_resume_active(fake_server, client):
    payload = bytes(range(200)) * 50
    FakeXdccBot(fake_server, "HD|Bot", filename="f.bin", payload=payload, support_resume=True)
    c, events = await _ready(fake_server, client)
    await c.privmsg("HD|Bot", "xdcc send #1")
    offer = (await events.wait("dcc_send"))["offer"]
    await c.ctcp("HD|Bot", format_dcc_resume("f.bin", offer.port, 1234, None))
    acc = await events.wait("dcc_accept")
    assert (acc["filename"], acc["port"], acc["offset"]) == ("f.bin", offer.port, 1234)
    assert await _read_all(offer.ip, offer.port) == payload[1234:]


async def test_bot_passive_send_with_acks(fake_server, client):
    payload = b"z" * 30000
    bot = FakeXdccBot(fake_server, "HD|Bot", filename="p.bin", payload=payload,
                      passive=True, ack_check=True)
    c, events = await _ready(fake_server, client)
    await c.privmsg("HD|Bot", "xdcc send #1")
    offer = (await events.wait("dcc_send"))["offer"]
    assert offer.passive and offer.size == len(payload)

    got = asyncio.get_running_loop().create_future()

    async def on_conn(r, w):
        data = b""
        while chunk := await r.read(65536):
            data += chunk
            w.write(len(data).to_bytes(4, "big"))
            await w.drain()
        w.close()
        got.set_result(data)

    srv = await asyncio.start_server(on_conn, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    try:
        await c.ctcp("HD|Bot", format_dcc_send_reply("p.bin", 2130706433, port, len(payload), offer.token))
        assert await asyncio.wait_for(got, 2) == payload
        sender = bot.senders[-1]
        await asyncio.wait_for(sender.wait_done(), 2)
        assert sender.acks and sender.acks[-1] == len(payload)
    finally:
        srv.close()
        await srv.wait_closed()


async def test_fake_dcc_sender_offset_and_close():
    s = FakeDccSender(b"0123456789", offset=4)
    port = await s.listen()
    assert await _read_all("127.0.0.1", port) == b"456789"
    await s.wait_done()
    assert s.sent == 6
    s.close()


def _two_addresses(monkeypatch, dead: str, port: int):
    """Patch the loop so the server name resolves to ``dead`` first, then 127.0.0.1;
    connecting to ``dead`` hangs forever (a blackholed server). Returns the attempts."""
    import socket
    loop = asyncio.get_running_loop()
    attempts: list[str] = []
    real_connect = loop.sock_connect

    async def fake_getaddrinfo(host, p, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (dead, port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    async def fake_sock_connect(sock, address):
        attempts.append(address[0])
        if address[0] == dead:
            await asyncio.Event().wait()          # never answers
        return await real_connect(sock, address)

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(loop, "sock_connect", fake_sock_connect)
    return attempts


async def test_connect_tries_other_addresses_in_parallel(fake_server, monkeypatch):
    """A server name with a dead address among its records must not stall the connection:
    the addresses are raced, the next one tried after a short delay."""
    attempts = _two_addresses(monkeypatch, "192.0.2.1", fake_server.port)
    c = IrcConnection(net_for(fake_server), "mule", lambda *a: None)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await c.connect(timeout=5)
    try:
        assert c.connected
        assert attempts == ["192.0.2.1", "127.0.0.1"]
        assert loop.time() - t0 < 2
    finally:
        await c.close()


def _no_resource_warnings(caught) -> None:
    import gc
    gc.collect()
    leaks = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert not leaks, [str(w.message) for w in leaks]


@pytest.mark.parametrize("addresses", [1, 2])
async def test_cancel_right_after_connect_leaves_no_socket(monkeypatch, addresses):
    """Cancelled just after the server accepted (pool teardown, connect timeout): the
    connected socket must be closed, not dropped to the garbage collector."""
    import warnings
    from xdccmule.core.models import Network
    accepted = asyncio.Event()
    writers = []

    async def handle(reader, writer):
        writers.append(writer)
        accepted.set()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    loop = asyncio.get_running_loop()
    real_connect = loop.sock_connect
    holder = {}

    async def connect_then_cancel(sock, address):
        await real_connect(sock, address)
        await accepted.wait()
        holder["task"].cancel()                  # cancelled the moment it connected

    if addresses == 2:
        _two_addresses(monkeypatch, "192.0.2.1", port)
        inner = loop.sock_connect

        async def connect_then_cancel(sock, address, inner=inner):  # noqa: F811
            await inner(sock, address)
            if address[0] == "127.0.0.1":
                await accepted.wait()
            holder["task"].cancel()
    monkeypatch.setattr(loop, "sock_connect", connect_then_cancel)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        c = IrcConnection(Network(name="x", server="127.0.0.1", port=port), "mule",
                          lambda *a: None)
        holder["task"] = asyncio.create_task(c.connect(timeout=5))
        with pytest.raises(asyncio.CancelledError):
            await holder["task"]
        await c.close()
        for w in writers:
            w.close()
        srv.close()
        await srv.wait_closed()
        _no_resource_warnings(caught)
