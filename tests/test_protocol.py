import pytest

from xdccmule.core.irc.protocol import (
    ctcp, ctcp_payload, format_dcc_resume, format_dcc_send_reply,
    parse_dcc_accept, parse_dcc_send, parse_line, safe_filename,
)


def test_parse_privmsg():
    m = parse_line(":Bot!u@h PRIVMSG me :\x01DCC SEND file.mkv 3232235777 5000 1048576\x01\r\n")
    assert (m.nick, m.command, m.params[0]) == ("Bot", "PRIVMSG", "me")
    o = parse_dcc_send(ctcp_payload(m.params[1]))
    assert (o.filename, o.ip, o.port, o.size, o.passive) == ("file.mkv", "192.168.1.1", 5000, 1048576, False)


def test_parse_line_variants():
    m = parse_line("@time=2026 :srv.example 001 me :Welcome to IRC")
    assert (m.prefix, m.command, m.params, m.nick) == ("srv.example", "001", ["me", "Welcome to IRC"], "srv.example")
    m = parse_line("PING :abc")
    assert (m.prefix, m.nick, m.command, m.params) == ("", "", "PING", ["abc"])
    m = parse_line(":n!u@h JOIN #chan")
    assert m.params == ["#chan"]


def test_ctcp():
    assert ctcp("VERSION") == "\x01VERSION\x01"
    assert ctcp_payload("\x01VERSION\x01") == "VERSION"
    assert ctcp_payload("hello") is None


def test_dcc_send_quoted_and_passive():
    o = parse_dcc_send('DCC SEND "Il mio film.mkv" 3232235777 0 6000000000 77')
    assert o.filename == "Il mio film.mkv" and o.size == 6000000000 and o.passive and o.token == "77"


def test_dcc_send_ip_forms_and_errors():
    assert parse_dcc_send("dcc send f 10.0.0.1 5000 10").ip == "10.0.0.1"
    assert parse_dcc_send("DCC SEND f ::1 5000 10").ip == "::1"
    assert parse_dcc_send("DCC SEND f 3232235777 5000").size == 0
    for bad in ["DCC SEND f", "DCC SEND f abc 5000 10", "DCC SEND f 3232235777 x 10",
                "DCC SEND f 3232235777 70000 10", "DCC CHAT x 1 2", "", "DCC SEND f \u00b2 5000 1", "DCC SEND f 1 \u00b2 1", "DCC SEND f 1 5000 \u00b2", 'DCC SEND "f 1 2 3']:
        assert parse_dcc_send(bad) is None


def test_dcc_accept():
    assert parse_dcc_accept("DCC ACCEPT file.mkv 5000 1024") == ("file.mkv", 5000, 1024, None)
    assert parse_dcc_accept('DCC ACCEPT "a b.mkv" 0 1024 9') == ("a b.mkv", 0, 1024, "9")
    assert parse_dcc_accept("DCC ACCEPT f x 1") is None
    assert parse_dcc_accept("DCC SEND f 1 2") is None


def test_format_resume_and_send_reply():
    assert format_dcc_resume("f.mkv", 5000, 100, None) == "DCC RESUME f.mkv 5000 100"
    assert format_dcc_resume("a b.mkv", 0, 100, "7") == 'DCC RESUME "a b.mkv" 0 100 7'
    assert format_dcc_send_reply("a b.mkv", 3232235777, 6000, 99, "7") == 'DCC SEND "a b.mkv" 3232235777 6000 99 7'
    assert format_dcc_send_reply("f", 1, 2, 3, "t") == "DCC SEND f 1 2 3 t"


@pytest.mark.parametrize("raw,clean", [("../../etc/passwd", "passwd"), ('a"b:c.mkv', "abc.mkv"),
    ("C:\\x\\y.avi", "y.avi"), ("..", "file"), ("", "file"), ("  .hid. ", "hid"), ("a\x00b\x1f.txt", "ab.txt")])
def test_safe_filename(raw, clean):
    assert safe_filename(raw) == clean
