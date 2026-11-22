"""Final review of 1.4.0: data folder lock, Host message, desktop extras, demo folders, lists."""
import asyncio
import json
import subprocess
import sys

import pytest

from xdccmule.core.datalock import DataDirLocked
from xdccmule.core.engine import Engine


# ---------------------------------------------------------------------- engine.lock
async def test_two_engines_on_the_same_folder(tmp_path):
    first = Engine(tmp_path / "d", tmp_path / "dl")
    second = Engine(tmp_path / "d", tmp_path / "dl")
    await first.start()
    try:
        with pytest.raises(DataDirLocked) as exc:
            await second.start()
        msg = str(exc.value)
        assert msg.startswith("Un altro xdccMule sta usando questa cartella dati:")
        assert str(tmp_path / "d") in msg
        assert (tmp_path / "d" / "engine.lock").exists()
    finally:
        await first.stop()
    await second.start()                       # free again after stop()
    await second.stop()
    third = Engine(tmp_path / "d", tmp_path / "dl")
    await third.start()
    await third.stop()


async def test_refused_engine_never_touches_the_queue(tmp_path):
    first = Engine(tmp_path / "d", tmp_path / "dl")
    await first.start()
    queue = tmp_path / "d" / "queue.json"
    before = queue.read_bytes() if queue.exists() else None
    second = Engine(tmp_path / "d", tmp_path / "dl")
    try:
        with pytest.raises(DataDirLocked):
            await second.start()
        await second.stop()                    # harmless: nothing was started
        assert (queue.read_bytes() if queue.exists() else None) == before
    finally:
        await first.stop()


async def test_other_folders_are_independent(tmp_path):
    a = Engine(tmp_path / "a", tmp_path / "dl")
    b = Engine(tmp_path / "b", tmp_path / "dl")
    await a.start()
    await b.start()
    await a.stop()
    await b.stop()


def _cli(tmp_path, port, data):
    data.mkdir(exist_ok=True)
    (data / "settings.json").write_text(json.dumps({
        "download_dir": str(tmp_path / "dl"), "nick": "prova",
        "news_url": "http://127.0.0.1:9/", "web_require_password": False}), encoding="utf-8")
    return [sys.executable, "-m", "xdccmule.web", "--host", "127.0.0.1", "--port", str(port),
            "--data-dir", str(data), "--download-dir", str(tmp_path / "dl")]


async def test_web_service_exits_1_when_the_folder_is_in_use(tmp_path):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data = tmp_path / "dati"
    cmd = _cli(tmp_path, port, data)
    holder = Engine(data, tmp_path / "dl")
    await holder.start()                         # e.g. the Mac app on the same folder
    queue = data / "queue.json"
    before = queue.exists()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 30)
        assert queue.exists() == before          # the holder's queue is untouched
    finally:
        await holder.stop()
    assert proc.returncode == 1, (out, err)
    assert "Un altro xdccMule sta usando questa cartella dati" in err.decode()
    assert "Traceback" not in err.decode()


# ---------------------------------------------------------------------- unknown Host
async def test_unknown_host_on_a_page_gets_plain_text(web):
    c = await web(require=False, password=None)
    evil = {"Host": "nas.casa:9999"}
    r = await c.get("/", headers=evil)
    assert r.status == 403
    assert r.content_type == "text/plain"
    text = await r.text()
    assert "--allowed-host" in text and "nas.casa" in text
    r = await c.get("/api/state", headers=evil)             # the API keeps JSON
    assert r.status == 403 and r.content_type == "application/json"
    assert (await r.json())["error"] == "Richiesta rifiutata: indirizzo non riconosciuto."
    r = await c.get("/", headers={"Host": "<script>x</script>"})
    assert r.status == 403 and "<script>" not in await r.text()


# ---------------------------------------------------------------------- desktop extras
def test_desktop_entry_without_pyside_explains_what_to_install():
    code = ("import sys; sys.modules['PySide6'] = None; sys.modules['qasync'] = None; "
            "import xdccmule.__main__ as m; m.main()")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 1
    assert "Installa la versione desktop con: pip install -e '.[desktop]'" in r.stderr
    assert "Traceback" not in r.stderr


# ---------------------------------------------------------------------- --demo folders
def test_demo_refuses_folders_with_files(tmp_path, monkeypatch):
    from xdccmule.web.__main__ import parse_args
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    full = tmp_path / "piena"
    full.mkdir()
    (full / "settings.json").write_text("{}", encoding="utf-8")
    empty = tmp_path / "vuota"
    empty.mkdir()
    with pytest.raises(SystemExit):
        parse_args(["--demo", "--data-dir", str(full)])
    with pytest.raises(SystemExit):
        parse_args(["--demo", "--download-dir", str(full)])
    a = parse_args(["--demo", "--data-dir", str(empty), "--download-dir",
                    str(tmp_path / "nuova")])
    assert a.data_dir == empty and a.download_dir == tmp_path / "nuova"
    # without --demo any folder is fine
    assert parse_args(["--data-dir", str(full)]).data_dir == full


# ---------------------------------------------------------------------- liste x/y
async def test_status_bar_lists_follow_verify(web, monkeypatch):
    import xdccmule.core.search as search

    async def check(channel, timeout, client=None):
        return channel.name == "#film"
    monkeypatch.setattr(search, "check_list", check)
    c = await web(require=False)
    st = await (await c.get("/api/state")).json()
    assert st["status"]["lists_total"] is None
    assert await c.engine.verify_lists(0.1) == (1, 2)
    st = await (await c.get("/api/state")).json()
    assert (st["status"]["lists_ok"], st["status"]["lists_total"]) == (1, 2)


def test_disabling_the_password_warns_about_nickserv():
    from pathlib import Path
    import xdccmule.web.server as server
    js = (Path(server.STATIC_DIR) / "pages.js").read_text(encoding="utf-8")
    assert "password NickServ salvate nell'archivio" in js


async def test_desktop_bridge_refuses_a_folder_in_use(qtbot, tmp_path):
    from xdccmule.ui.bridge import EngineBridge
    holder = Engine(tmp_path / "d", tmp_path / "dl")
    await holder.start()
    bridge = EngineBridge(tmp_path / "d", tmp_path / "dl")
    try:
        with pytest.raises(DataDirLocked):
            await bridge.start()
    finally:
        await bridge.stop()
        await holder.stop()
