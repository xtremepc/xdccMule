import json
import re

from xdccmule.core.settings import HISTORY_SIZE, Settings, add_history, load_settings, save_settings


async def test_settings_defaults(tmp_path):
    path = tmp_path / "settings.json"
    s = load_settings(path, tmp_path / "dl")
    assert re.fullmatch(r"mule\d{5}", s.nick)
    assert s.max_parallel == 3
    assert s.search_timeout == 5.0
    assert s.autostart_queue is True
    assert s.history == []
    assert s.download_dir == str(tmp_path / "dl")
    # the generated nick is saved and stays the same on the next load
    assert path.exists()
    assert load_settings(path, tmp_path / "dl").nick == s.nick


def test_settings_roundtrip(tmp_path):
    path = tmp_path / "sub" / "settings.json"
    s = Settings(download_dir="/x", nick="pippo", max_parallel=5, search_timeout=8.0,
                 autostart_queue=False, history=["a", "b"])
    save_settings(path, s)
    assert load_settings(path, tmp_path / "dl") == s
    assert not list(path.parent.glob("*.tmp"))


def test_settings_corrupt_or_wrong_types(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{non json", encoding="utf-8")
    s = load_settings(path, tmp_path / "dl")
    assert s.max_parallel == 3 and s.nick.startswith("mule")
    path.write_text(json.dumps({"nick": "io", "max_parallel": "tanti", "history": "x",
                                "download_dir": 7}), encoding="utf-8")
    s = load_settings(path, tmp_path / "dl")
    assert s.nick == "io"
    assert s.max_parallel == 3
    assert s.history == []
    assert s.download_dir == str(tmp_path / "dl")


def test_add_history():
    s = Settings(download_dir="/x")
    for i in range(25):
        add_history(s, f"q{i}")
    assert len(s.history) == HISTORY_SIZE == 20
    assert s.history[0] == "q24"
    add_history(s, "q10")
    assert s.history[0] == "q10"
    assert s.history.count("q10") == 1
    add_history(s, "   ")
    assert s.history[0] == "q10"


def test_settings_v1_file_loads_with_new_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"download_dir": "/x", "nick": "pippo", "max_parallel": 2,
                                "search_timeout": 5.0, "autostart_queue": True,
                                "history": ["a"]}), encoding="utf-8")
    s = load_settings(path, tmp_path / "dl")
    assert (s.nick, s.max_parallel, s.history) == ("pippo", 2, ["a"])
    assert s.ask_each_time is False
    assert s.speed_limit_kbps == 0
    assert s.auto_retry is True
    assert s.notify_done is True
    assert s.sound_done is False
    assert s.category_subfolders is False
    assert s.offer_timeout == 120
    assert s.theme == "system"
    assert s.hidden_columns == []


def test_settings_new_fields_roundtrip(tmp_path):
    path = tmp_path / "settings.json"
    s = Settings(download_dir="/x", nick="pippo", ask_each_time=True, speed_limit_kbps=500,
                 auto_retry=False, notify_done=False, sound_done=True, category_subfolders=True,
                 offer_timeout=300, theme="dark", hidden_columns=["Bot", "Rete"])
    save_settings(path, s)
    assert load_settings(path, tmp_path / "dl") == s


def test_settings_invalid_values_clamped(tmp_path):
    path = tmp_path / "settings.json"

    def load(**values):
        path.write_text(json.dumps({"nick": "io", **values}), encoding="utf-8")
        return load_settings(path, tmp_path / "dl")

    assert load(offer_timeout=5).offer_timeout == 30
    assert load(offer_timeout=9999).offer_timeout == 600
    assert load(offer_timeout="tanto").offer_timeout == 120
    assert load(offer_timeout=True).offer_timeout == 120
    assert load(theme="blu").theme == "system"
    assert load(theme=3).theme == "system"
    assert load(theme="light").theme == "light"
    assert load(speed_limit_kbps=-3).speed_limit_kbps == 0
    assert load(speed_limit_kbps="x").speed_limit_kbps == 0
    assert load(hidden_columns="x").hidden_columns == []
    assert load(hidden_columns=["a", 3, None, "b"]).hidden_columns == ["a", "b"]
    s = load(ask_each_time="si", auto_retry=0, notify_done=None, sound_done=1,
             category_subfolders="true")
    assert (s.ask_each_time, s.auto_retry, s.notify_done, s.sound_done,
            s.category_subfolders) == (False, True, True, False, False)


def test_settings_multi_source_defaults_and_clamp(tmp_path):
    path = tmp_path / "settings.json"
    s = load_settings(path, tmp_path / "dl")
    assert s.multi_source is True and s.max_sources == 3
    for raw, expected in ((0, 1), (9, 5), (4, 4), ("tre", 3), (True, 3)):
        path.write_text(json.dumps({"nick": "io", "max_sources": raw, "multi_source": "no"}),
                        encoding="utf-8")
        s = load_settings(path, tmp_path / "dl")
        assert s.max_sources == expected
        assert s.multi_source is True
    s.multi_source, s.max_sources = False, 2
    save_settings(path, s)
    again = load_settings(path, tmp_path / "dl")
    assert again.multi_source is False and again.max_sources == 2


def test_settings_news_url_default_and_validation(tmp_path):
    from xdccmule.core.settings import NEWS_URL_DEFAULT
    path = tmp_path / "s.json"
    assert load_settings(path, tmp_path).news_url == NEWS_URL_DEFAULT == "http://xdccmule.org/news.php"
    for raw in (5, "", "ftp://x", "boh", None):
        path.write_text(json.dumps({"nick": "io", "news_url": raw}), encoding="utf-8")
        assert load_settings(path, tmp_path).news_url == NEWS_URL_DEFAULT
    path.write_text(json.dumps({"nick": "io", "news_url": " https://e.org/n.php "}), encoding="utf-8")
    s = load_settings(path, tmp_path)
    assert s.news_url == "https://e.org/n.php"
    save_settings(path, s)
    assert load_settings(path, tmp_path).news_url == "https://e.org/n.php"
