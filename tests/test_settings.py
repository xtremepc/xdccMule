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
