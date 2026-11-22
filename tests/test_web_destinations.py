"""Web routes of the network destinations: CRUD with Italian validation, connection tests
with explicit trust, download with a destination, removal of a copy that did not happen,
and above all no password, key or passphrase in any response, message, log or page."""
import asyncio
import json
from dataclasses import replace
from pathlib import Path

import asyncssh
import pytest

from webutil import ORIGIN_EVIL, origin_of
from xdccmule.core import destinations as dmod
from xdccmule.core.downloads import DownloadItem, State
from xdccmule.core.search import Pack
from xdccmule.web import serialize

PASSWORD = "Pw-Segretissima-91"
PASSPHRASE = "Frase-Segretissima-77"
KEY = asyncssh.generate_private_key("ssh-ed25519").export_private_key(
    "pkcs8-pem", passphrase=PASSPHRASE).decode()
KEY_LINE = KEY.splitlines()[1]                 # a line of the key's body
SECRETS = (PASSWORD, KEY_LINE, PASSPHRASE, "Pw-Nuova-55")
PACK = Pack("Rete", "#film", "Film", "Bot1", 7, "1.4G", 1_503_238_553, "Un Film 2024.mkv", False)
FP = "SHA256:AAAAbbbbCCCCddddEEEEffffGGGGhhhhIIIIjjjjKKK"


def clean(text: str) -> None:
    for s in SECRETS:
        assert s not in text, s


def smb_form(**kw) -> dict:
    d = {"name": "NAS di casa", "kind": "smb", "host": "nas", "port": 445, "share": "Film",
         "path": "xdcc", "user": "casa", "password": PASSWORD, "domain": "", "keep_local": False}
    d.update(kw)
    return d


def sftp_form(**kw) -> dict:
    d = {"name": "Server", "kind": "sftp", "host": "server.example", "port": "", "path": "/srv",
         "user": "utente", "password": PASSWORD, "passphrase": PASSPHRASE}
    d.update(kw)
    return d


class FakeProbe:
    """dmod.test without network: SFTP servers need a confirmed fingerprint (FP)."""

    def __init__(self) -> None:
        self.calls: list[tuple[dmod.Destination, object]] = []
        self.delay = 0.0

    async def __call__(self, dest, trust=None):
        self.calls.append((dmod.Destination(**{**dmod.to_stored(dest)}), trust))
        if self.delay:
            await asyncio.sleep(self.delay)
        if dest.kind == "sftp" and dest.host_key != FP:
            if trust == FP:
                dest.host_key = FP
                return dmod.ProbeResult(True, dmod.OK_MESSAGE, fingerprint=FP, pinned=True)
            return dmod.ProbeResult(False, dmod.TRUST_NEW_SFTP, fingerprint=FP, needs_trust=True)
        if dest.host == "spento":
            return dmod.ProbeResult(False, "server non raggiungibile", temporary=True)
        return dmod.ProbeResult(True, dmod.OK_MESSAGE)


@pytest.fixture
def probe(monkeypatch):
    fake = FakeProbe()
    monkeypatch.setattr(dmod, "test", fake)
    return fake


async def create(c, form) -> dict:
    r = await c.post("/api/destinations", json=form)
    text = await r.text()
    assert r.status == 200, text
    clean(text)
    return json.loads(text)["destination"]


def stored(c, dest_id) -> dmod.Destination:
    entry = next(d for d in c.engine.settings.destinations if d["id"] == dest_id)
    return dmod.from_stored(entry)


def on_disk(c) -> dict:
    return json.loads(c.engine.settings_path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- CRUD
async def test_create_list_update_delete(web):
    c = await web(require=False)
    d = await create(c, smb_form())
    assert d["kind"] == "smb" and d["has_password"] and "password" not in d
    assert d["id"] != "locale" and len(d["id"]) == 8
    assert stored(c, d["id"]).password == PASSWORD                     # kept on the device
    assert any(x["id"] == d["id"] for x in on_disk(c)["destinations"])

    r = await c.get("/api/destinations")
    body = await r.json()
    assert [x["id"] for x in body["destinations"]] == ["locale", d["id"]]
    assert body["default_destination"] == "locale"

    # empty secret = keep the saved one
    r = await c.put(f"/api/destinations/{d['id']}", json=smb_form(name="NAS", password="", path="altro"))
    assert r.status == 200, await r.text()
    clean(await r.text())
    now = stored(c, d["id"])
    assert (now.name, now.path, now.password) == ("NAS", "altro", PASSWORD)
    # a new one replaces it
    r = await c.put(f"/api/destinations/{d['id']}", json=smb_form(password="Pw-Nuova-55"))
    assert r.status == 200 and stored(c, d["id"]).password == "Pw-Nuova-55"
    clean(await r.text())

    r = await c.delete(f"/api/destinations/{d['id']}")
    assert r.status == 200
    assert c.engine.settings.destinations == [] and on_disk(c)["destinations"] == []
    assert (await c.delete(f"/api/destinations/{d['id']}")).status == 404
    assert (await c.put(f"/api/destinations/{d['id']}", json=smb_form())).status == 404


async def test_validation_messages_in_italian(web):
    c = await web(require=False)
    r = await c.post("/api/destinations", json=smb_form(name="", host="", share="", password=""))
    assert r.status == 400
    msg = (await r.json())["error"]
    assert "Il nome è obbligatorio" in msg and "Il server è obbligatorio" in msg
    assert "La condivisione SMB è obbligatoria" in msg
    r = await c.post("/api/destinations", json=smb_form(port=70000))
    assert "Porta non valida (1-65535)" in (await r.json())["error"]
    r = await c.post("/api/destinations", json=sftp_form(password="", passphrase=""))
    assert "Serve la password o la chiave privata" in (await r.json())["error"]
    r = await c.post("/api/destinations", json=smb_form(kind="local", path="/tmp"))
    assert r.status == 400 and "Tipo di destinazione non valido" in (await r.json())["error"]
    r = await c.post("/api/destinations", json=sftp_form(key="non una chiave"))
    assert r.status == 400 and "Chiave privata non valida" in (await r.json())["error"]
    assert (await c.post("/api/destinations", json=["lista"])).status == 400
    assert c.engine.settings.destinations == []


async def test_client_never_sets_id_or_fingerprints(web):
    c = await web(require=False)
    d = await create(c, sftp_form(id="locale", host_key=FP, tls_fingerprint="SHA256:AA"))
    s = stored(c, d["id"])
    assert s.id != "locale" and s.host_key == "" and s.tls_fingerprint == ""


async def test_local_folder_cannot_be_changed_or_deleted(web):
    c = await web(require=False)
    r = await c.delete("/api/destinations/locale")
    assert r.status == 400 and "non si può eliminare" in (await r.json())["error"]
    assert (await c.put("/api/destinations/locale", json=smb_form())).status == 400


async def test_saved_secret_never_goes_to_another_server(web):
    """Changing the server without typing the password again drops it (and the key)."""
    c = await web(require=False)
    d = await create(c, sftp_form(password=PASSWORD))
    r = await c.put(f"/api/destinations/{d['id']}", json=sftp_form(host="altro.example", password=""))
    assert r.status == 400 and "Serve la password o la chiave privata" in (await r.json())["error"]
    assert stored(c, d["id"]).host == "server.example"
    r = await c.put(f"/api/destinations/{d['id']}", json=sftp_form(host="altro.example",
                                                                    password="Pw-Nuova-55"))
    assert r.status == 200 and stored(c, d["id"]).password == "Pw-Nuova-55"
    # FTP allows anonymous access: the old password is not kept either
    f = await create(c, smb_form(kind="ftp", share=""))
    r = await c.put(f"/api/destinations/{f['id']}", json=smb_form(kind="ftp", host="nas2", password=""))
    assert r.status == 200 and stored(c, f["id"]).password == ""


async def test_default_destination(web):
    c = await web(require=False)
    d = await create(c, smb_form())
    r = await c.put("/api/settings", json={"default_destination": d["id"]})
    assert r.status == 200 and (await r.json())["default_destination"] == d["id"]
    r = await c.put("/api/settings", json={"default_destination": "nessuna"})
    assert r.status == 400 and "Destinazione predefinita sconosciuta" in (await r.json())["error"]
    r = await c.put("/api/settings", json={"destinations": []})        # never through settings
    assert r.status == 400 and c.engine.settings.destinations
    await c.delete(f"/api/destinations/{d['id']}")                     # the default goes back
    assert c.engine.settings.default_destination == "locale"
    assert on_disk(c)["default_destination"] == "locale"


async def test_routes_keep_origin_and_login_rules(web):
    c = await web(require=True, password="segreta1")
    assert (await c.get("/api/destinations")).status == 401
    assert (await c.post("/api/destinations", json=smb_form())).status == 401
    assert (await c.post("/api/destinations/test", json=smb_form())).status == 401
    await c.login("segreta1")
    d = await create(c, smb_form())
    for method, path in (("POST", "/api/destinations"), ("PUT", f"/api/destinations/{d['id']}"),
                         ("DELETE", f"/api/destinations/{d['id']}"),
                         ("POST", "/api/destinations/test"),
                         ("POST", f"/api/destinations/{d['id']}/test")):
        r = await c.request(method, path, json=smb_form(), headers={"Origin": ORIGIN_EVIL})
        assert r.status == 403, (method, path)
    assert len(c.engine.settings.destinations) == 1
    r = await c.get("/api/destinations", headers={"Host": "sito-cattivo.example"})
    assert r.status == 403


# ---------------------------------------------------------------------- secrets (Review Focus 4)
async def test_secrets_never_leave_the_server(web, probe):
    c = await web(require=False)
    c.engine.manager.add(PACK)
    ws = await c.ws_connect("/ws", headers={"Origin": origin_of(c)})
    hello = await ws.receive_str()
    assert json.loads(hello)["type"] == "hello"
    texts = []
    d = await create(c, sftp_form(key=KEY))
    assert stored(c, d["id"]).key == KEY and d["has_key"] and d["has_passphrase"]
    texts.append(json.dumps(await (await c.get("/api/destinations")).json()))
    r = await c.put(f"/api/destinations/{d['id']}", json=sftp_form(password="Pw-Nuova-55"))
    texts.append(await r.text())
    for path, body in ((f"/api/destinations/{d['id']}/test", {}),
                       (f"/api/destinations/{d['id']}/test", {"trust": FP}),
                       ("/api/destinations/test", {**sftp_form(password=""), "id": d["id"]}),
                       ("/api/destinations", sftp_form(name=""))):
        texts.append(await (await c.post(path, json=body)).text())
    item = c.engine.manager.add(replace(PACK, number=9, filename="Copia.mkv"), destination=d["id"])
    texts.append(json.dumps(serialize.item_to_dict(item)))
    for path in ("/api/settings", "/api/state", "/api/log", "/", "/static/app.js",
                 "/static/pages.js"):
        texts.append(await (await c.get(path)).text())
    await c.delete(f"/api/destinations/{d['id']}")
    ws2 = await c.ws_connect("/ws", headers={"Origin": origin_of(c)})
    texts.append(await ws2.receive_str())                              # a fresh hello
    await ws2.close()
    while True:                                                          # every broadcast
        try:
            async with asyncio.timeout(0.3):
                texts.append(await ws.receive_str())
        except TimeoutError:
            break
    await ws.close()
    texts += c.engine.log_backlog()
    assert sum('"settings_changed"' in t for t in texts) >= 3           # broadcasts were seen
    for t in texts:
        clean(t)


async def test_broadcast_after_change_has_no_secret(web):
    c = await web(require=False)
    ws = await c.ws_connect("/ws", headers={"Origin": origin_of(c)})
    await ws.receive_str()
    await create(c, smb_form())
    async with asyncio.timeout(3):
        while True:
            msg = await ws.receive_str()
            if json.loads(msg)["type"] == "settings_changed":
                break
    clean(msg)
    dests = json.loads(msg)["settings"]["destinations"]
    assert dests[1]["name"] == "NAS di casa" and dests[1]["has_password"] is True
    await ws.close()


# ---------------------------------------------------------------------- connection tests
async def test_probe_ok_and_failure(web, probe):
    c = await web(require=False)
    d = await create(c, smb_form())
    r = await c.post(f"/api/destinations/{d['id']}/test")
    body = await r.json()
    assert body["ok"] is True and body["message"] == dmod.OK_MESSAGE and not body["pinned"]
    assert probe.calls[-1][1] is None                                    # no trust asked
    assert probe.calls[-1][0].password == PASSWORD                       # the saved one is used
    r = await c.post("/api/destinations/test", json=smb_form(host="spento"))
    body = await r.json()
    assert body["ok"] is False and body["temporary"] and body["message"] == "server non raggiungibile"
    assert c.engine.settings.destinations[0]["host"] == "nas"            # an unsaved test saves nothing
    assert len(c.engine.settings.destinations) == 1
    assert (await c.post("/api/destinations/zzz/test")).status == 404
    assert (await c.post(f"/api/destinations/{d['id']}/test", json={"trust": 5})).status == 400


async def test_unsaved_test_of_an_edited_destination_uses_its_saved_password(web, probe):
    c = await web(require=False)
    d = await create(c, smb_form())
    r = await c.post("/api/destinations/test", json={**smb_form(password="", path="nuova"),
                                                     "id": d["id"]})
    assert (await r.json())["ok"] is True
    tested = probe.calls[-1][0]
    assert tested.password == PASSWORD and tested.path == "nuova"
    assert stored(c, d["id"]).path == "xdcc"                            # not saved
    r = await c.post("/api/destinations/test", json={**smb_form(host="altro", password=""),
                                                     "id": d["id"]})
    assert probe.calls[-1][0].password == ""                             # another server: no


async def test_trust_only_when_the_client_confirms(web, probe):
    c = await web(require=False)
    d = await create(c, sftp_form())
    r = await c.post(f"/api/destinations/{d['id']}/test")
    body = await r.json()
    assert body["ok"] is False and body["needs_trust"] and body["fingerprint"] == FP
    assert probe.calls[-1][1] is None and stored(c, d["id"]).host_key == ""
    # an unsaved test never pins (and never passes trust), even if asked
    r = await c.post("/api/destinations/test", json={**sftp_form(), "trust": FP})
    body = await r.json()
    assert body["needs_trust"] and not body["pinned"] and probe.calls[-1][1] is None
    # the person confirmed the fingerprint shown: pinned and saved
    r = await c.post(f"/api/destinations/{d['id']}/test", json={"trust": FP})
    body = await r.json()
    assert body["ok"] is True and body["pinned"] is True
    assert probe.calls[-1][1] == FP
    assert stored(c, d["id"]).host_key == FP
    assert next(x for x in on_disk(c)["destinations"] if x["id"] == d["id"])["host_key"] == FP
    assert stored(c, d["id"]).password == PASSWORD                       # secrets untouched
    pub = next(x for x in body["destinations"] if x["id"] == d["id"])
    assert pub["host_key"] == FP
    r = await c.post(f"/api/destinations/{d['id']}/test")                # trusted from now on
    assert (await r.json())["ok"] is True and probe.calls[-1][1] is None


async def test_pin_is_not_saved_onto_a_server_changed_meanwhile(web, probe):
    c = await web(require=False)
    d = await create(c, sftp_form())
    probe.delay = 0.3
    task = asyncio.ensure_future(c.post(f"/api/destinations/{d['id']}/test", json={"trust": FP}))
    await asyncio.sleep(0.1)
    r = await c.put(f"/api/destinations/{d['id']}", json=sftp_form(host="altro.example"))
    assert r.status == 200
    body = await (await task).json()
    assert body["pinned"] is False and stored(c, d["id"]).host_key == ""


async def test_too_many_probes_at_once(web, probe):
    c = await web(require=False)
    d = await create(c, smb_form())
    probe.delay = 0.3
    tasks = [asyncio.ensure_future(c.post(f"/api/destinations/{d['id']}/test")) for _ in range(5)]
    codes = sorted([(await t).status for t in tasks])
    assert codes.count(200) == 3 and codes.count(429) == 2


# ---------------------------------------------------------------------- downloads
async def test_download_with_destination(web):
    c = await web(require=False)
    d = await create(c, smb_form())
    pack = serialize.pack_to_dict(PACK)
    r = await c.post("/api/downloads", json={"pack": pack, "destination": d["id"]})
    assert r.status == 200
    item = (await r.json())["item"]
    assert item["destination"] == d["id"] and item["destination_name"] == "NAS di casa"
    r = await c.post("/api/downloads", json={"pack": pack, "destination": "sconosciuta"})
    assert r.status == 400 and "Destinazione sconosciuta" in (await r.json())["error"]
    assert (await c.post("/api/downloads", json={"pack": pack, "destination": 3})).status == 400
    # without a choice: the default one
    c.engine.settings.default_destination = d["id"]
    other = serialize.pack_to_dict(replace(PACK, number=8, filename="Altro.mkv"))
    item = (await (await c.post("/api/downloads", json={"pack": other})).json())["item"]
    assert item["destination"] == d["id"]


def _copy_item(c, tmp_path: Path, name: str, **kw) -> DownloadItem:
    f = tmp_path / name
    f.write_bytes(b"x" * 1000)
    item = DownloadItem(id=name, pack=PACK, state=State.ERROR, total=1000, received=1000,
                        final_file=str(f), destination="nasx", destination_name="NAS",
                        upload_total=1000, upload_failed=True, error="copia non riuscita", **kw)
    c.engine.manager._items.append(item)
    return item


async def test_serialized_copy_fields(web, tmp_path):
    c = await web(require=False)
    it = _copy_item(c, tmp_path, "a.mkv")
    d = serialize.item_to_dict(it)
    assert d["copy_pending"] is True and d["upload_failed"] is True and d["found_local"] is False
    it.state, it.upload_sent, it.upload_speed = State.UPLOADING, 250, 1024 * 1024
    d = serialize.item_to_dict(it)
    assert d["state_key"] == "uploading" and d["upload_percent"] == 25
    assert d["state_text"] == "copia su NAS 25%" and d["upload_text"] == "250 B di 1000 B copiati"
    assert d["speed_text"] == "1,0 MB/s" and d["upload_speed"] == 1024 * 1024
    it.state, it.remote_path, it.final_file = State.DONE, r"\\nas\Film\a.mkv", ""
    d = serialize.item_to_dict(it)
    assert d["copy_pending"] is False and d["remote_path"] == r"\\nas\Film\a.mkv"
    assert d["upload_text"] == ""


async def test_remove_and_delete_local_file(web, tmp_path):
    c = await web(require=False)
    failed = _copy_item(c, tmp_path, "fallito.mkv")
    found = _copy_item(c, tmp_path, "trovato.mkv", found_local=True)
    done = _copy_item(c, tmp_path, "finito.mkv")
    done.state, done.upload_failed = State.DONE, False
    kept = _copy_item(c, tmp_path, "tenuto.mkv")
    # delete_partial never deletes a complete file
    r = await c.post(f"/api/downloads/{kept.id}/remove", json={"delete_partial": True})
    assert r.status == 200 and Path(kept.final_file).exists()
    # a file that was on the disk before is never deleted
    r = await c.post(f"/api/downloads/{found.id}/remove", json={"delete_local": True})
    assert r.status == 200 and Path(found.final_file).exists()
    # nor the file of a finished item
    r = await c.post(f"/api/downloads/{done.id}/remove", json={"delete_local": True})
    assert r.status == 200 and Path(done.final_file).exists()
    assert (await c.post(f"/api/downloads/{failed.id}/remove",
                         json={"delete_local": "sì"})).status == 400
    r = await c.post(f"/api/downloads/{failed.id}/remove", json={"delete_local": True})
    assert r.status == 200 and not Path(failed.final_file).exists()
    assert c.engine.manager.items() == []


async def test_deleted_destination_items_stay_in_the_queue(web):
    c = await web(require=False)
    d = await create(c, smb_form())
    item = c.engine.manager.add(PACK, destination=d["id"])
    await c.delete(f"/api/destinations/{d['id']}")
    st = await (await c.get("/api/state")).json()
    q = next(i for i in st["queue"] if i["id"] == item.id)
    assert q["destination"] == d["id"] and q["destination_name"] == "NAS di casa"


async def test_ftps_to_plain_ftp_wipes_saved_secrets(web):
    """Switching FTPS off (same host and port) is like changing server: the saved password
    is not kept, it would travel in clear."""
    c = await web(require=False)
    d = await create(c, smb_form(kind="ftp", share="", ftps=True))
    assert stored(c, d["id"]).password == PASSWORD
    r = await c.put(f"/api/destinations/{d['id']}", json=smb_form(kind="ftp", share="", ftps=False,
                                                                   password=""))
    assert r.status == 200 and stored(c, d["id"]).password == ""
    # still FTPS: the saved password stays
    e = await create(c, smb_form(kind="ftp", share="", ftps=True))
    r = await c.put(f"/api/destinations/{e['id']}", json=smb_form(kind="ftp", share="", ftps=True,
                                                                   password="", name="Altro"))
    assert r.status == 200 and stored(c, e["id"]).password == PASSWORD


async def test_serialized_copy_waiting_for_a_slot(web, tmp_path):
    c = await web(require=False)
    it = _copy_item(c, tmp_path, "attesa.mkv")
    it.state, it.upload_failed, it.upload_waiting = State.UPLOADING, False, True
    d = serialize.item_to_dict(it)
    assert d["state_text"] == "copia su NAS: in attesa" and d["upload_waiting"] is True
    assert d["upload_text"] == ""


async def test_failed_copy_to_a_deleted_destination_goes_elsewhere(web, tmp_path):
    """Riprova on a copy whose destination was deleted: «Copia su…» another one."""
    c = await web(require=False)
    d = await create(c, smb_form())
    gone = _copy_item(c, tmp_path, "sparita.mkv",
                      upload_temporary=False)
    gone.error = "la destinazione «NAS» non esiste più"
    url = f"/api/downloads/{gone.id}/destination"
    assert (await c.post(url, json={})).status == 400
    r = await c.post(url, json={"destination": "sconosciuta"})
    assert r.status == 400 and "Destinazione sconosciuta" in (await r.json())["error"]
    r = await c.post(url, json={"destination": d["id"]})
    assert r.status == 200, await r.text()
    item = (await r.json())["item"]
    assert item["destination"] == d["id"] and item["destination_name"] == "NAS di casa"
    assert item["state_key"] == "uploading" and not item["upload_failed"]
    assert item["state_text"] == "copia su NAS di casa: in attesa"
    assert Path(gone.final_file).is_file()
    # only for a copy that failed or is stopped
    r = await c.post(url, json={"destination": d["id"]})
    assert r.status == 409
    assert (await c.post("/api/downloads/nessuno/destination",
                         json={"destination": d["id"]})).status == 404
    # «Questo computer» with the file gone: refused with the reason, nothing changed
    lost = _copy_item(c, tmp_path, "perso.mkv")
    Path(lost.final_file).unlink()
    r = await c.post(f"/api/downloads/{lost.id}/destination", json={"destination": "locale"})
    assert r.status == 409
    assert (await r.json())["error"] == "il file scaricato non c'è più sul disco: riscaricalo"
    assert lost.state == State.ERROR and lost.upload_failed and lost.destination != "locale"
    # «Questo computer»: the file is already there, the item is done
    local = _copy_item(c, tmp_path, "qui.mkv")
    r = await c.post(f"/api/downloads/{local.id}/destination", json={"destination": "locale"})
    item = (await r.json())["item"]
    assert item["state_key"] == "done" and item["copy_pending"] is False
    assert Path(local.final_file).is_file() and item["final_file"] == local.final_file


def test_copy_elsewhere_in_the_page():
    js = (Path(__file__).parents[1] / "src/xdccmule/web/static/downloads.js").read_text()
    assert "/destination`, { destination: chosen }" in js
    assert 'destinationGone(item)) await copyElsewhere(item)' in js
    assert '"Copia su…"' in js
