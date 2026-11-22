import asyncio

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from xdccmule.core.models import Channel, Network
from xdccmule.ui.archive_dialog import ArchiveDialog, ChannelForm, NetworkForm
from xdccmule.ui.bridge import EngineBridge
from xdccmule.ui.settings_dialog import SettingsDialog

SAMPLE = """[Irc-Files]
0=Irc-Files*irc.irc-files.org*http://x.org
1=#Serie-TV*http://a/s.php*1 Serie Tv*public
1=#Nuovo*http://a/n.php*1 Mix*public
"""


def make_bridge(tmp_path):
    b = EngineBridge(tmp_path / "d", tmp_path / "dl", search_fn=None)
    b.archive.save([
        Network("Rete", "irc.r.org", channels=[
            Channel("#a", "http://a/", "Film", False),
            Channel("#b", "http://b/", "Film", False)]),
        Network("Altra", "irc.o.org", channels=[Channel("#c", "http://c/", "Mix", True)]),
    ])
    return b


def channel_items(dlg):
    out = []
    for i in range(dlg.tree.topLevelItemCount()):
        net = dlg.tree.topLevelItem(i)
        out += [net.child(j) for j in range(net.childCount())]
    return out


def test_toggle_channel_saved(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    dlg = ArchiveDialog(b); qtbot.addWidget(dlg)
    assert [dlg.tree.headerItem().text(i) for i in range(5)] == [
        "Nome", "Lista web", "Categoria", "Riservato", "Ultima verifica"]
    channel_items(dlg)[0].setCheckState(0, Qt.Unchecked)
    dlg.accept()
    nets = b.archive.load()
    assert nets[0].channels[0].enabled is False and nets[0].channels[1].enabled is True


def test_cancel_discards(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    dlg = ArchiveDialog(b); qtbot.addWidget(dlg)
    channel_items(dlg)[0].setCheckState(0, Qt.Unchecked)
    dlg.reject()
    assert b.archive.load()[0].channels[0].enabled is True


async def test_verify_marks_without_disabling(qtbot, tmp_path):
    b = make_bridge(tmp_path)

    async def fake(channel, timeout, client=None):
        return channel.name != "#b"
    dlg = ArchiveDialog(b, check_fn=fake); qtbot.addWidget(dlg)
    dlg.verify_btn.click()
    assert not dlg.verify_btn.isEnabled()
    for _ in range(100):
        if dlg.verify_btn.isEnabled():
            break
        await asyncio.sleep(0.01)
    assert dlg.verify_btn.isEnabled()
    a, bb, c = dlg.networks[0].channels + dlg.networks[1].channels
    assert (a.last_ok, bb.last_ok, c.last_ok) == (True, False, True)
    assert a.enabled and bb.enabled and c.enabled
    assert channel_items(dlg)[0].text(4).endswith("✓")
    assert channel_items(dlg)[1].text(4).endswith("✗")
    dlg.deactivate_btn.click()
    assert [x.enabled for x in (a, bb, c)] == [True, False, True]


async def test_close_cancels_verification(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    started = []

    async def slow(channel, timeout, client=None):
        started.append(1)
        await asyncio.sleep(10)
        return True
    dlg = ArchiveDialog(b, check_fn=slow); qtbot.addWidget(dlg)
    dlg.verify_btn.click()
    await asyncio.sleep(0.05)
    task = dlg._verify_task
    dlg.reject()
    await asyncio.sleep(0.05)
    assert task.cancelled() and started


def test_import_db(qtbot, tmp_path, monkeypatch):
    b = make_bridge(tmp_path)
    f = tmp_path / "DataBase.db"; f.write_bytes(SAMPLE.encode("latin-1"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(f), ""))
    dlg = ArchiveDialog(b); qtbot.addWidget(dlg)
    dlg.import_db()
    names = [c.text(0) for c in channel_items(dlg)]
    assert "#Nuovo" in names and "#Serie-TV" in names
    assert "Aggiunti 2 canali" in dlg.status.text()
    assert b.archive.load()[0].name == "Rete" and len(b.archive.load()) == 2   # not saved until OK


def test_network_form_validation(qtbot):
    f = NetworkForm(); qtbot.addWidget(f)
    f.name.setText("X"); f.accept()
    assert f.error.text() and f.result() == 0       # server missing: stays open
    f.server.setText("irc.x.org"); f.port.setValue(6697); f.ssl.setChecked(True)
    f.accept()
    n = f.network()
    assert (n.name, n.server, n.port, n.ssl) == ("X", "irc.x.org", 6697, True)
    from PySide6.QtWidgets import QLineEdit
    assert f.password.echoMode() == QLineEdit.Password
    assert f.port.minimum() == 1 and f.port.maximum() == 65535


def test_channel_form_validation(qtbot):
    f = ChannelForm(); qtbot.addWidget(f)
    f.name.setText("Film"); f.url.setText("http://x/"); f.accept()
    assert f.error.text() and f.result() == 0
    f.name.setText("#Film"); f.url.setText("ftp://x"); f.accept()
    assert f.error.text() and f.result() == 0
    f.url.setText("https://x/"); f.accept()
    assert f.error.text() == "" and f.result() == 1
    assert f.channel().name == "#Film"


def test_settings_validation(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    assert (dlg.parallel.minimum(), dlg.parallel.maximum()) == (1, 10)
    assert (dlg.timeout.minimum(), dlg.timeout.maximum()) == (2, 30)
    old = b.settings.nick
    dlg.nick.setText(""); dlg.accept()
    assert dlg.result() == 0 and dlg.error.text() and b.settings.nick == old
    dlg.nick.setText("two words"); dlg.accept()
    assert dlg.result() == 0 and b.settings.nick == old


def test_settings_save(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    calls = []
    b.manager.schedule = lambda: calls.append(1)
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    target = tmp_path / "nuova" / "cartella"
    dlg.folder.setText(str(target)); dlg.nick.setText("pippo")
    dlg.parallel.setValue(5); dlg.timeout.setValue(9); dlg.autostart.setChecked(False)
    dlg.accept()
    assert dlg.result() == 1 and target.is_dir() and calls
    s = b.settings
    assert (s.download_dir, s.nick, s.max_parallel, s.search_timeout, s.autostart_queue) == (
        str(target), "pippo", 5, 9, False)
    assert '"nick": "pippo"' in b.settings_path.read_text()


def test_last_check_display(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    nets = b.archive.load()
    nets[0].channels[0].last_check, nets[0].channels[0].last_ok = "2026-11-21T19:52:10", True
    nets[0].channels[1].last_check, nets[0].channels[1].last_ok = "2026-11-21T19:52:10", False
    b.archive.save(nets)
    dlg = ArchiveDialog(b); qtbot.addWidget(dlg)
    items = channel_items(dlg)
    assert items[0].text(4) == "21/11/2026 19:52 ✓"
    assert items[1].text(4) == "21/11/2026 19:52 ✗"
    assert items[2].text(4) == "—"


async def test_verify_progress_iso_and_logging(qtbot, tmp_path):
    from datetime import datetime
    b = make_bridge(tmp_path)
    logs = []
    b.log.connect(logs.append)
    gate = asyncio.Event()

    async def fake(channel, timeout, client=None):
        if channel.name == "#a":
            raise RuntimeError("boom")
        await gate.wait()
        return True
    dlg = ArchiveDialog(b, check_fn=fake); qtbot.addWidget(dlg)
    dlg.verify_btn.click()
    await asyncio.sleep(0.05)
    assert dlg.status.text() == "Verificate 1 di 3"
    gate.set()
    for _ in range(100):
        if dlg.verify_btn.isEnabled():
            break
        await asyncio.sleep(0.01)
    assert dlg.status.text().startswith("Verificate 3 di 3")
    ch = dlg.networks[0].channels[0]
    assert ch.last_ok is False
    datetime.fromisoformat(ch.last_check)
    assert any("#a" in line and "boom" in line for line in logs)


async def test_cancel_does_not_touch_deleted_dialog(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    errors = []
    asyncio.get_running_loop().set_exception_handler(lambda l, c: errors.append(c))

    async def slow(channel, timeout, client=None):
        await asyncio.sleep(10)
        return True
    dlg = ArchiveDialog(b, check_fn=slow)
    dlg.verify_btn.click()
    await asyncio.sleep(0.02)
    task = dlg._verify_task
    dlg.reject()
    dlg.deleteLater()
    await asyncio.sleep(0.05)
    assert task.cancelled() and not errors


# ---------------------------------------------------------------- v1.1 task 3
def test_settings_tabs_and_defaults(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == [
        "Download", "Al termine", "Rete", "Aspetto"]
    assert not dlg.ask_each_time.isChecked() and dlg.auto_retry.isChecked()
    assert dlg.notify_done.isChecked() and not dlg.sound_done.isChecked()
    assert not dlg.category_subfolders.isChecked()
    assert dlg.tabs.widget(1).isAncestorOf(dlg.category_subfolders)
    assert dlg.speed.value() == 0 and dlg.offer_timeout.value() == 120
    assert (dlg.offer_timeout.minimum(), dlg.offer_timeout.maximum()) == (30, 600)
    assert (dlg.speed.minimum(), dlg.speed.maximum()) == (0, 100000)
    assert dlg.speed.suffix() == " KB/s"
    assert [dlg.theme.itemText(i) for i in range(3)] == ["Come il sistema", "Chiaro", "Scuro"]
    assert dlg.theme.currentData() == "system"
    assert set(dlg.column_boxes) == {"Dimensione", "Fonti", "Bot", "Pacchetto", "Canale", "Rete",
                                     "Categoria", "File"}
    assert dlg.column_boxes["File"].isChecked() and not dlg.column_boxes["File"].isEnabled()


def test_settings_speed_zero_shows_nessun_limite(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    assert dlg.speed.specialValueText() == "Nessun limite"
    assert dlg.speed.text() == "Nessun limite"
    dlg.speed.setValue(500)
    assert dlg.speed.text() == "500 KB/s"


def test_settings_saves_all_new_fields(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    s = b.settings
    ref = s
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    dlg.folder.setText(str(tmp_path / "x")); dlg.nick.setText("pippo")
    dlg.ask_each_time.setChecked(True); dlg.speed.setValue(750)
    dlg.auto_retry.setChecked(False); dlg.notify_done.setChecked(False)
    dlg.sound_done.setChecked(True); dlg.category_subfolders.setChecked(True)
    dlg.offer_timeout.setValue(200)
    dlg.theme.setCurrentIndex(2)
    dlg.column_boxes["Bot"].setChecked(False); dlg.column_boxes["Rete"].setChecked(False)
    dlg.accept()
    assert dlg.result() == 1 and b.settings is ref
    assert (s.ask_each_time, s.speed_limit_kbps, s.auto_retry, s.notify_done, s.sound_done,
            s.category_subfolders, s.offer_timeout, s.theme) == (
        True, 750, False, False, True, True, 200, "dark")
    assert sorted(s.hidden_columns) == ["Bot", "Rete"]
    text = b.settings_path.read_text()
    assert '"speed_limit_kbps": 750' in text and '"theme": "dark"' in text


def test_settings_applies_theme_and_columns_immediately(qtbot, tmp_path):
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication, QWidget

    class Parent(QWidget):
        hidden = None
        def apply_columns(self, hidden): self.hidden = list(hidden)

    b = make_bridge(tmp_path)
    calls = []
    b.manager.schedule = lambda: calls.append(1)
    parent = Parent(); qtbot.addWidget(parent)
    app = QApplication.instance()
    try:
        dlg = SettingsDialog(b, parent); qtbot.addWidget(dlg)
        dlg.theme.setCurrentIndex(2)
        dlg.column_boxes["Canale"].setChecked(False)
        dlg.accept()
        assert calls and parent.hidden == ["Canale"]
        assert app.palette().color(QPalette.Window).lightness() < 80
    finally:
        from xdccmule.ui.theme import apply_theme
        apply_theme(app, "system")


def test_settings_open_folder_creates_and_opens(qtbot, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: opened.append(u.toLocalFile()))
    b = make_bridge(tmp_path)
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    target = tmp_path / "nuova"
    dlg.folder.setText(str(target))
    dlg.open_btn.click()
    assert target.is_dir() and opened == [str(target)]


def test_dialog_buttons_are_italian(qtbot, tmp_path):
    from PySide6.QtWidgets import QDialogButtonBox
    b = make_bridge(tmp_path)
    for dlg in (SettingsDialog(b), ArchiveDialog(b)):
        qtbot.addWidget(dlg)
        box = dlg.findChild(QDialogButtonBox)
        assert box.button(QDialogButtonBox.Cancel).text() == "Annulla"
        assert box.button(QDialogButtonBox.Ok).text() == "OK"


def test_settings_multi_source_controls(qtbot, tmp_path):
    b = make_bridge(tmp_path)
    s = b.settings
    dlg = SettingsDialog(b); qtbot.addWidget(dlg)
    assert dlg.multi_source.text() == "Scarica da più fonti"
    assert dlg.multi_source.isChecked() and dlg.max_sources.isEnabled()
    assert (dlg.max_sources.minimum(), dlg.max_sources.maximum()) == (1, 5)
    assert dlg.tabs.widget(0).isAncestorOf(dlg.max_sources)
    dlg.multi_source.setChecked(False)
    assert not dlg.max_sources.isEnabled()
    dlg.multi_source.setChecked(True)
    dlg.max_sources.setValue(4)
    dlg.accept()
    assert b.settings is s and s.multi_source is True and s.max_sources == 4
    dlg2 = SettingsDialog(b); qtbot.addWidget(dlg2)
    dlg2.multi_source.setChecked(False)
    dlg2.accept()
    assert s.multi_source is False and s.max_sources == 4
