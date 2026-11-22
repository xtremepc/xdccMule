from pathlib import Path

import httpx
import pytest

from xdccmule.core.news import (
    News, NewsError, NewsItem, fetch_news, parse_news, query_from_title,
)

DATA = Path(__file__).parent / "data"


def _titles(news: News, name: str) -> list[str]:
    return [t.title for n, items in news.categories if n == name for t in items]


def test_parse_sample():
    news = parse_news((DATA / "news_sample.txt").read_text(encoding="utf-8"))
    assert [c for c, _ in news.categories] == ["CINEMA", "ANDROID", "SERIE-TV-Pir8"]
    cinema = news.categories[0][1]
    assert [i.number for i in cinema] == [1, 2, 3, 4]
    assert cinema[0] == NewsItem(1, "Zootropolis 2 2025 iTALiAN MD WEBDL XviD WRS avi", "CINEMA")
    assert _titles(news, "ANDROID")[0].startswith("ANDROID Shazam")
    assert _titles(news, "SERIE-TV-Pir8")[-1] == "Viola Come Il Mare 3x03 Terza Puntata"
    assert all("<" not in t for _, items in news.categories for t in (i.title for i in items))


def test_parse_full_real_file():
    news = parse_news((DATA / "news_full.txt").read_text(encoding="utf-8"))
    assert len(news.categories) == 20
    assert ("Nord Sud Ovest Est 1x08 Episodio 8 iTALiAN WEBRip XviD Pir8 srt"
            in _titles(news, "SERIE-TV-Pir8"))
    assert sum(len(i) for _, i in news.categories) >= 150


def test_header_lines_last():
    text = ("1 1/1  Film Uno 2020 avi<br>\n2 2/2  Film Due 2021 mkv<br>\n"
            "TAB:1*2<br>\nCategorie:A,B\n")
    news = parse_news(text)
    assert [(c, [i.title for i in it]) for c, it in news.categories] == [
        ("A", ["Film Uno 2020 avi"]), ("B", ["Film Due 2021 mkv"])]


def test_malformed_never_crashes():
    assert parse_news("").categories == []
    assert parse_news("<html>boh</html>").categories == []
    assert parse_news("TAB:1,2\n").categories == []


def test_tab_longer_than_categories_and_missing_numbers():
    text = ("TAB:1,99*2*3<br>\nCategorie:A,B\n"
            "1 1/1  Uno<br>\n2 2/2  Due<br>\n3 3/3  Tre<br>\n")
    news = parse_news(text)
    assert [(c, [i.number for i in it]) for c, it in news.categories] == [("A", [1]), ("B", [2])]


def test_categories_longer_than_tab():
    news = parse_news("TAB:1<br>\nCategorie:A,B,C\n1 1/1  Uno<br>\n")
    assert [c for c, _ in news.categories] == ["A"]


def test_empty_titles_and_placeholders_skipped_unreferenced_ignored():
    text = ("TAB:1,2,3,4<br>\nCategorie:A\n"
            "1 1/1  <br>\n2 --/--  Fantasma<br>\n3 3/3  --/--<br>\n4 4/4  Vero<br>\n"
            "5 5/5  Orfano<br>\nrumore senza numero\n")
    news = parse_news(text)
    assert news.categories == [("A", [NewsItem(4, "Vero", "A")])]


def test_html_tags_stripped_and_whitespace_collapsed():
    text = "TAB:1<br>\nCategorie:A\n1 1/1  <b>Film   Uno</b>  2020 <br/>\n"
    assert parse_news(text).categories[0][1][0].title == "Film Uno 2020"


@pytest.mark.parametrize("title,category,expected", [
    ("Zootropolis 2 2025 iTALiAN MD WEBDL XviD WRS avi", "CINEMA", "Zootropolis 2 2025"),
    ("Nord Sud Ovest Est 1x08 Episodio 8 iTALiAN WEBRip XviD Pir8 srt",
     "SERIE-TV-Pir8", "Nord Sud Ovest Est 1x08"),
    ("ANDROID Who Uses My WiFi Pro v2 1 3 apk ITA rar", "ANDROID", "Who Uses My WiFi Pro"),
    ("Show Name S01E02 Titolo mkv", "", "Show Name S01E02"),
    ("show s10e11 x", "", "show s10e11"),
    ("Uno Due Tre Quattro Cinque Sei Sette", "", "Uno Due Tre Quattro Cinque"),
    ("Uno Due", "", "Uno Due"),
    ("", "A", ""),
])
def test_query_from_title(title, category, expected):
    assert query_from_title(title, category) == expected


def test_query_category_word_only_if_equal_ignoring_case():
    assert query_from_title("android Foo 2020 rar", "ANDROID") == "Foo 2020"
    assert query_from_title("Androidi Foo 2020", "ANDROID") == "Androidi Foo 2020"


def test_query_extension_only_when_known_last_word():
    assert query_from_title("Film 2020 MKV", "") == "Film 2020"
    assert query_from_title("A B C D E F xyz", "") == "A B C D E"


def test_query_year_first_word_is_not_a_terminator():
    assert query_from_title("2001 Odissea Nello Spazio 1968 iTALiAN avi", "") == \
        "2001 Odissea Nello Spazio 1968"
    assert query_from_title("1917 2019 BDRip mkv", "") == "1917 2019"


async def _fetch(handler) -> News:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        return await fetch_news("http://x.test/news.php", client=c)


async def test_fetch_ok_latin1_and_user_agent():
    seen = {}

    def handler(req):
        seen["ua"] = req.headers["user-agent"]
        return httpx.Response(200, content="TAB:1<br>\nCategorie:A\n1 1/1  Città 2020 avi<br>\n"
                              .encode("latin-1"))
    news = await _fetch(handler)
    assert news.categories[0][1][0].title == "Città 2020 avi"
    assert "xdccMule" in seen["ua"]


async def test_fetch_404():
    with pytest.raises(NewsError) as e:
        await _fetch(lambda r: httpx.Response(404))
    assert e.value.reason == "errore 404"


async def test_fetch_timeout():
    def handler(req):
        raise httpx.ReadTimeout("t", request=req)
    with pytest.raises(NewsError) as e:
        await _fetch(handler)
    assert e.value.reason == "timeout"


async def test_fetch_refused():
    def handler(req):
        raise httpx.ConnectError("c", request=req)
    with pytest.raises(NewsError) as e:
        await _fetch(handler)
    assert e.value.reason == "connessione rifiutata"
