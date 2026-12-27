import httpx
import pytest

from xdccmule.core.models import Channel, Network
from xdccmule.core.search import (
    ListOutcome, check_list, parse_list_response, parse_size, search_all,
)

REAL = "#29     HD|1080-Silvan|01 2.3G Alienoid.Return.To.The.Future.2024.BDRip.1080x264.ITA.AC3.Sub.Ita.Silvan.mkv"


def test_parse_real_line():
    assert parse_list_response(REAL) == [(29, "HD|1080-Silvan|01", "2.3G",
        "Alienoid.Return.To.The.Future.2024.BDRip.1080x264.ITA.AC3.Sub.Ita.Silvan.mkv")]


def test_parse_ignores_html_and_noise():
    text = "<html><b>#3 Bot 700M Film uno.avi</b><br>\nciao\n#x Bot 1G a\n"
    assert parse_list_response(text) == [(3, "Bot", "700M", "Film uno.avi")]


def test_parse_size_with_space_and_unit_word():
    # Globalworld-style list (Xdccss.php): "791 MB", six-digit pack numbers, blank entries
    text = ("\r\nGlobalworld\r\n#1553  Globw0rld  \r\n"
            "#312659  Globw0rld 791 MB I Figli Di Dune 1x01 Parte 1 DVDMux avi\r\n"
            "#4  Bot 1.5 GB Film.mkv\r\n#5  Bot 700 KB nota.txt\r\n")
    assert parse_list_response(text) == [
        (312659, "Globw0rld", "791M", "I Figli Di Dune 1x01 Parte 1 DVDMux avi"),
        (4, "Bot", "1.5G", "Film.mkv"),
        (5, "Bot", "700K", "nota.txt"),
    ]


def test_parse_bare_number_then_name_starting_with_unit_letter():
    # the unit is only taken when a separate word follows it
    assert parse_list_response("#3 Bot 700 M.A.S.H.avi\n#4 Bot 1G Kill Bill.mkv") == [
        (3, "Bot", "700", "M.A.S.H.avi"), (4, "Bot", "1G", "Kill Bill.mkv")]


@pytest.mark.parametrize("t,b", [("2.3G", int(2.3*1024**3)), ("700M", 700*1024**2),
    ("512K", 512*1024), ("5.5G", int(5.5*1024**3)), ("1.1T", int(1.1*1024**4)),
    ("123", 123), ("??", 0)])
def test_parse_size(t, b):
    assert parse_size(t) == b


def _targets():
    net = Network(name="Rete", server="irc.x")
    return [
        (net, Channel("#ok", "http://ok.test/list.php", "Film", False)),
        (net, Channel("#404", "http://nf.test/list.php", "Film", True)),
        (net, Channel("#slow", "http://slow.test/list.php", "Serie", False)),
    ]


async def test_search_all_mixed_outcomes():
    requested_urls = []
    body = ("#1 BotÈ 1.5G Il film è bello.mkv\n#2 Bot2 700M Altro.avi\n").encode("latin-1")

    def handler(request):
        requested_urls.append(str(request.url))
        if request.url.host == "ok.test":
            return httpx.Response(200, content=body)
        if request.url.host == "nf.test":
            return httpx.Response(404)
        raise httpx.ReadTimeout("slow", request=request)

    packs, outcomes = [], []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await search_all(_targets(), "il film", 1.0,
                         lambda p: packs.extend(p), outcomes.append, client=client)
    assert sorted(o.ok for o in outcomes) == [False, False, True]
    assert len(outcomes) == 3
    assert len(packs) == 2 and packs[0].network == "Rete" and packs[0].size_bytes > 0
    assert packs[0].channel == "#ok" and packs[0].category == "Film"
    assert packs[0].filename == "Il film è bello.mkv"
    assert any(u.endswith("?m=1&q=il+film") for u in requested_urls)
    errs = {o.channel: o.error for o in outcomes}
    assert errs["#404"] == "errore 404" and errs["#slow"] == "timeout"
    assert [o for o in outcomes if o.ok][0].count == 2


async def test_search_all_html_page_counts_as_ok_zero():
    def handler(request):
        return httpx.Response(200, text="<html><body>Nessun risultato</body></html>")

    packs, outcomes = [], []
    net = Network(name="Rete", server="s")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await search_all([(net, Channel("#c", "http://a.test/l?x=1", "F", False))], "q",
                         1.0, lambda p: packs.extend(p), outcomes.append, client=client)
    assert packs == []
    assert outcomes == [ListOutcome("Rete", "#c", True, 0)]


async def test_check_list():
    def handler(request):
        return httpx.Response(200 if request.url.host == "a.test" else 500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await check_list(Channel("#a", "http://a.test/x", "", False), 1.0, client) is True
        assert await check_list(Channel("#b", "http://b.test/x", "", False), 1.0, client) is False
