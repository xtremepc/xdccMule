"""Network destinations: model, validation and the copy backends (local fake servers only)."""
import asyncio
import datetime
import errno
import ipaddress
import json
import os
import socket
import ssl
import threading
from pathlib import Path

import pytest

from xdccmule.core import destinations as dmod
from xdccmule.core.destinations import (
    Destination, UploadError, from_stored, get_destination, list_destinations, merged, public,
    to_stored, upload, validate,
)
from xdccmule.core.settings import (
    Settings, SettingsError, load_settings, save_settings, updated_settings,
)

asyncssh = pytest.importorskip("asyncssh")

USER, PASSWORD = "mario", "s3gret0-Pw!"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _file(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(size))
    return path


class Calls:
    def __init__(self):
        self.calls = []

    def __call__(self, sent, total):
        self.calls.append((sent, total))


# --- model, validation, settings ------------------------------------------------------

def _ftp(**kw):
    base = dict(id="abc", name="NAS", kind="ftp", host="127.0.0.1", user=USER,
                password=PASSWORD)
    base.update(kw)
    return Destination(**base)


def test_validate_by_kind():
    assert validate(_ftp()) == []
    assert validate(_ftp(user="", password="")) == []          # anonymous FTP
    assert "Il server è obbligatorio" in validate(_ftp(host=" "))
    assert "Server non valido" in validate(_ftp(host="a b"))
    assert "Porta non valida (1-65535)" in validate(_ftp(port=70000))
    assert "Porta non valida (1-65535)" in validate(_ftp(port=-1))
    assert "Il nome è obbligatorio" in validate(_ftp(name=""))
    assert "Cartella non valida" in validate(_ftp(path="a/../../etc"))
    assert "La password non può andare a capo" in validate(_ftp(password="a\r\nDELE x"))
    assert validate(_ftp(kind="afp")) == ["Tipo di destinazione non valido"]
    smb = Destination(id="s", name="NAS", kind="smb", host="nas.local", user=USER)
    assert "La condivisione SMB è obbligatoria" in validate(smb)
    smb.share = "a/b"
    assert "Condivisione SMB non valida" in validate(smb)
    smb.share = "Video"
    assert validate(smb) == []
    smb.user = ""
    assert "L'utente è obbligatorio" in validate(smb)
    sftp = Destination(id="x", name="Server", kind="sftp", host="h", user=USER)
    assert "Serve la password o la chiave privata" in validate(sftp)
    sftp.key = "non è una chiave"
    assert "Chiave privata non valida" in validate(sftp)
    key = asyncssh.generate_private_key("ssh-ed25519")
    sftp.key = key.export_private_key("pkcs8-pem", passphrase="pp").decode()
    assert validate(sftp) == []               # cheap check only: key_problem parses it
    local = Destination(id="locale", name="Questo computer", kind="local", path="")
    assert "La cartella è obbligatoria" in validate(local)
    # only the built-in local folder: no other local destinations
    other = Destination(id="altra", name="Disco", kind="local", path="/tmp")
    assert validate(other) == ["Tipo di destinazione non valido"]
    assert from_stored(to_stored(other)) is None
    assert merged(None, {"name": "x", "kind": "local", "path": "/"}).kind == "local"
    assert validate(merged(None, {"name": "x", "kind": "local", "path": "/"})) == [
        "Tipo di destinazione non valido"]


async def test_key_problem_parses_off_the_loop():
    key = asyncssh.generate_private_key("ssh-ed25519")
    sftp = Destination(id="x", name="Server", kind="sftp", host="h", user=USER,
                       key=key.export_private_key("pkcs8-pem", passphrase="pp").decode())
    assert await dmod.key_problem(sftp) == "La chiave privata richiede la passphrase"
    sftp.passphrase = "sbagliata"
    assert await dmod.key_problem(sftp) == "Passphrase della chiave privata errata"
    sftp.passphrase = "pp"
    assert await dmod.key_problem(sftp) == ""
    sftp.key = "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"
    assert await dmod.key_problem(sftp) == "Chiave privata non valida"


def test_repr_has_no_secrets():
    d = _ftp(key="KEY-SEGRETA", passphrase="FRASE-SEGRETA")
    s = Settings(download_dir="/x", nick="io", destinations=[to_stored(d)])
    for text in (repr(d), repr(s), str(d)):
        assert PASSWORD not in text and "KEY-SEGRETA" not in text
        assert "FRASE-SEGRETA" not in text


def test_public_hides_secrets_and_merged_keeps_them():
    d = _ftp(key="-----BEGIN-----", passphrase="pp", ftps=True)
    pub = public(d)
    text = json.dumps(pub)
    assert PASSWORD not in text and "BEGIN" not in text and "pp" not in pub.values()
    assert not {"password", "key", "passphrase"} & set(pub)
    assert pub["has_password"] and pub["has_key"] and pub["has_passphrase"]
    assert public(_ftp(password=""))["has_password"] is False
    # an empty secret keeps the saved one; id and host_key never come from the form
    d.host_key, d.tls_fingerprint = "SHA256:abc", "SHA256:AB"
    m = merged(d, {"id": "x", "name": " Nuovo ", "password": "", "path": "a/b",
                   "host_key": "SHA256:evil", "tls_fingerprint": "evil", "ftps": "si"})
    assert (m.id, m.name, m.password, m.path, m.ftps) == ("abc", "Nuovo", PASSWORD, "a/b", True)
    assert (m.host_key, m.tls_fingerprint) == ("SHA256:abc", "SHA256:AB")
    assert merged(d, {"ftps": False}).tls_fingerprint == ""
    assert merged(d, {"port": "2121"}).port == 2121
    assert merged(d, {"port": "2121"}).host_key == ""         # other server: forget the key
    assert merged(d, {"host": "altro"}).host_key == ""
    new = merged(None, {"name": "A", "kind": "sftp", "host": "h"}, {"zzz"})
    assert new.kind == "sftp" and new.id not in ("locale", "zzz") and len(new.id) == 8


def test_settings_store_destinations(tmp_path):
    path = tmp_path / "settings.json"
    d = _ftp()
    s = Settings(download_dir=str(tmp_path / "dl"), nick="io",
                 destinations=[to_stored(d)], default_destination="abc")
    save_settings(path, s)
    assert (path.stat().st_mode & 0o777) == 0o600
    loaded = load_settings(path, tmp_path / "dl")
    assert loaded.default_destination == "abc"
    assert [x.id for x in list_destinations(loaded)] == ["locale", "abc"]
    local = get_destination(loaded, "locale")
    assert (local.kind, local.name, local.path) == ("local", "Questo computer",
                                                    str(tmp_path / "dl"))
    assert get_destination(loaded, "abc") == d
    assert from_stored({"id": "q", "kind": "afp"}) is None
    # an unknown default falls back to the local folder; junk entries are dropped
    raw = json.loads(path.read_text())
    raw["destinations"] = [{"id": "locale", "kind": "ftp"}, "x", {"kind": "ftp"}]
    path.write_text(json.dumps(raw))
    loaded = load_settings(path, tmp_path / "dl")
    assert loaded.destinations == [] and loaded.default_destination == "locale"
    s2 = updated_settings(s, {"default_destination": "locale"})
    assert s2.default_destination == "locale" and s.default_destination == "abc"
    with pytest.raises(SettingsError):
        updated_settings(s, {"default_destination": "boh"})


async def test_invalid_destination_is_not_temporary(tmp_path):
    result = await dmod.test(_ftp(host=""))
    assert (result.ok, result.message, result.temporary) == (
        False, "Il server è obbligatorio", False)
    src = _file(tmp_path / "a.bin", 10)
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp(host=""), "")
    assert e.value.reason == "Il server è obbligatorio" and not e.value.temporary
    with pytest.raises(UploadError) as e:
        dmod._source(tmp_path / "sparito.bin")
    assert e.value.reason == dmod.SOURCE_GONE and not e.value.temporary


async def test_web_never_sends_secrets(web):
    c = await web(require=False)
    s = c.engine.settings
    s.destinations = [to_stored(_ftp(key="KEY-SEGRETA", passphrase="FRASE-SEGRETA",
                                     kind="sftp", host_key="SHA256:x"))]
    s.default_destination = "abc"

    def clean(text):
        assert PASSWORD not in text and "KEY-SEGRETA" not in text
        assert "FRASE-SEGRETA" not in text

    r = await c.get("/api/settings")
    text = await r.text()
    clean(text)
    dests = json.loads(text)["destinations"]
    assert [d["id"] for d in dests] == ["locale", "abc"] and dests[1]["has_key"]
    ws = await c.ws_connect("/ws")
    async with asyncio.timeout(3):
        while (msg := await ws.receive_str()) and json.loads(msg)["type"] != "hello":
            pass
    clean(msg)
    r = await c.put("/api/settings", json={"default_destination": "locale"})
    assert r.status == 200
    clean(await r.text())
    async with asyncio.timeout(3):
        while (msg := await ws.receive_str()) and \
                json.loads(msg)["type"] != "settings_changed":
            pass
    clean(msg)
    await ws.close()


# --- local ----------------------------------------------------------------------------

async def test_local_copy_names_and_subfolder(tmp_path):
    src = _file(tmp_path / "dl" / "a.bin", 300_000)
    dest = Destination(id="locale", name="Questo computer", kind="local",
                       path=str(tmp_path / "out"))
    calls = Calls()
    first = await upload(src, dest, "Film", calls)
    assert first == str(tmp_path / "out" / "Film" / "a.bin")
    assert Path(first).read_bytes() == src.read_bytes() and src.exists()
    assert calls.calls[-1] == (300_000, 300_000)
    second = await upload(src, dest, "Film")
    assert Path(second).name == "a (1).bin"
    third = await upload(src, dest, "Film")
    assert Path(third).name == "a (2).bin"
    assert not list((tmp_path / "out").rglob("*.parte-xdccmule"))
    # already where it belongs: nothing to copy
    here = Destination(id="locale", name="Questo computer", kind="local",
                       path=str(tmp_path / "dl"))
    assert await upload(src, here, "") == str(src)
    assert sorted(p.name for p in (tmp_path / "dl").iterdir()) == ["a.bin"]


async def test_local_concurrent_same_name_and_long_names(tmp_path):
    a = _file(tmp_path / "dl1" / "a.bin", 2_000_000)
    b = _file(tmp_path / "dl2" / "a.bin", 2_000_000)
    dest = Destination(id="locale", name="Questo computer", kind="local",
                       path=str(tmp_path / "out"))
    first, second = await asyncio.gather(upload(a, dest, ""), upload(b, dest, ""))
    assert sorted(Path(p).name for p in (first, second)) == ["a (1).bin", "a.bin"]
    got = {Path(first).read_bytes(), Path(second).read_bytes()}
    assert got == {a.read_bytes(), b.read_bytes()}
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["a (1).bin", "a.bin"]
    # a 300-character name (and folder) is shortened to fit 255 bytes, temp and " (n)" too
    long_name = "è" * 300 + ".mkv"
    out = Path(await upload(a, dest, "x" * 300, name=long_name))
    assert out.suffix == ".mkv" and out.name.startswith("è")
    assert len(out.parent.name.encode()) <= 255
    assert len((out.name + dmod.TEMP_SUFFIX).encode()) + len(" (999)") <= 255
    again = Path(await upload(a, dest, "x" * 300, name=long_name))
    assert again.name == out.name[:-4] + " (1).mkv"


async def test_local_missing_source_and_readonly_folder(tmp_path):
    dest = Destination(id="locale", name="Questo computer", kind="local",
                       path=str(tmp_path / "out"))
    with pytest.raises(UploadError) as e:
        await upload(tmp_path / "manca.bin", dest, "")
    assert e.value.reason == dmod.SOURCE_GONE and not e.value.temporary
    src = _file(tmp_path / "dl" / "a.bin", 10)
    (tmp_path / "out").mkdir()
    os.chmod(tmp_path / "out", 0o500)
    try:
        with pytest.raises(UploadError) as e:
            await upload(src, dest, "")
        assert e.value.reason == "accesso negato alla cartella" and not e.value.temporary
    finally:
        os.chmod(tmp_path / "out", 0o700)


async def test_local_cancel_removes_the_temp_file(tmp_path, monkeypatch):
    monkeypatch.setattr(dmod, "CHUNK", 1024)
    src = _file(tmp_path / "dl" / "big.bin", 4_000_000)
    dest = Destination(id="locale", name="Questo computer", kind="local",
                       path=str(tmp_path / "out"))
    started = asyncio.Event()
    task = asyncio.create_task(upload(src, dest, "", lambda s, t: started.set()))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert list((tmp_path / "out").iterdir()) == []


# --- FTP ------------------------------------------------------------------------------

class FtpServer:
    """pyftpdlib on 127.0.0.1 in a thread; ``root`` is the FTP home of USER."""

    def __init__(self, root: Path, handler=None, perm="elradfmwMT", tls_cert=None):
        from pyftpdlib.authorizers import DummyAuthorizer
        from pyftpdlib.servers import FTPServer
        if handler is None:
            if tls_cert:
                from pyftpdlib.handlers import TLS_FTPHandler as handler
            else:
                from pyftpdlib.handlers import FTPHandler as handler
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        auth = DummyAuthorizer()
        auth.add_user(USER, PASSWORD, str(root), perm=perm)
        attrs = {"authorizer": auth, "banner": "test", "auth_failed_timeout": 0}
        if tls_cert:
            attrs["certfile"] = str(tls_cert)
        self.handler = type("Handler", (handler,), attrs)
        self.server = FTPServer(("127.0.0.1", 0), self.handler)
        self.port = self.server.address[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.is_set():
            self.server.serve_forever(timeout=0.02, blocking=False)
        self.server.close_all()

    def close(self):
        self._stop.set()
        self._thread.join(5)


@pytest.fixture
def ftp_factory(tmp_path):
    servers = []

    def make(**kw):
        server = FtpServer(tmp_path / f"ftproot{len(servers)}", **kw)
        servers.append(server)
        return server
    yield make
    for s in servers:
        s.close()


def _ftp_dest(server, **kw):
    return _ftp(port=server.port, **kw)


async def test_ftp_upload_names_folders_and_progress(tmp_path, ftp_factory):
    server = ftp_factory()
    src = _file(tmp_path / "dl" / "film.mkv", 1_500_000)
    dest = _ftp_dest(server, path="video")
    calls = Calls()
    remote = await upload(src, dest, "Serie TV", calls)
    assert remote == "video/Serie TV/film.mkv"
    out = server.root / "video" / "Serie TV" / "film.mkv"
    assert out.read_bytes() == src.read_bytes()
    assert calls.calls[-1] == (1_500_000, 1_500_000)
    assert all(a[0] <= b[0] for a, b in zip(calls.calls, calls.calls[1:]))
    # same name again: never overwritten
    remote2 = await upload(src, dest, "Serie TV")
    assert remote2 == "video/Serie TV/film (1).mkv"
    assert out.read_bytes() == src.read_bytes()
    assert not list(server.root.rglob("*.parte-xdccmule"))
    result = await dmod.test(dest)
    assert (result.ok, result.message, result.needs_trust) == (True, "Connessione riuscita",
                                                              False)
    assert sorted(p.name for p in (server.root / "video").iterdir()) == ["Serie TV"]
    # a folder with the file's name (SIZE says 550): the listing shows it is taken
    (server.root / "video" / "Serie TV" / "doc.txt").mkdir()
    small = _file(tmp_path / "dl" / "doc.txt", 10)
    assert await upload(small, dest, "Serie TV") == "video/Serie TV/doc (1).txt"


async def test_ftp_concurrent_same_name(tmp_path, ftp_factory):
    server = ftp_factory()
    a = _file(tmp_path / "dl1" / "a.bin", 1_500_000)
    b = _file(tmp_path / "dl2" / "a.bin", 1_500_000)
    dest = _ftp_dest(server)
    results = await asyncio.gather(upload(a, dest, ""), upload(b, dest, ""))
    assert sorted(results) == ["a (1).bin", "a.bin"]
    got = {(server.root / r).read_bytes() for r in results}
    assert got == {a.read_bytes(), b.read_bytes()}
    assert sorted(p.name for p in server.root.iterdir()) == ["a (1).bin", "a.bin"]


async def test_ftp_wrong_password_is_not_temporary(tmp_path, ftp_factory, caplog):
    server = ftp_factory()
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    dest = _ftp_dest(server, password="sbagliata-XYZ")
    with pytest.raises(UploadError) as e:
        await upload(src, dest, "")
    assert e.value.reason == "credenziali non valide" and not e.value.temporary
    assert src.exists()
    result = await dmod.test(dest)
    assert (result.ok, result.message, result.temporary) == (
        False, "credenziali non valide", False)
    assert "sbagliata-XYZ" not in caplog.text and PASSWORD not in caplog.text


async def test_ftp_readonly_folder_is_not_temporary(tmp_path, ftp_factory):
    server = ftp_factory(perm="elr")
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp_dest(server, path="nuova"), "")
    assert e.value.reason == "accesso negato alla cartella" and not e.value.temporary
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp_dest(server), "")
    assert e.value.reason == "accesso negato alla cartella" and not e.value.temporary
    assert list(server.root.iterdir()) == []


async def test_ftp_server_off_is_temporary(tmp_path):
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp(port=_free_port()), "")
    assert e.value.reason == "server non raggiungibile" and e.value.temporary


def _cutting_handler(limit):
    from pyftpdlib.handlers import DTPHandler, FTPHandler

    class CuttingDTP(DTPHandler):
        def handle_read(self):
            super().handle_read()
            if self.tot_bytes_received > limit:
                self.cmd_channel.close()        # the server goes away mid-transfer

        handle_read_event = handle_read        # pyftpdlib calls this alias

    return type("Cutting", (FTPHandler,), {"dtp_handler": CuttingDTP})


async def test_ftp_server_closing_mid_transfer(tmp_path, ftp_factory):
    server = ftp_factory(handler=_cutting_handler(300_000))
    src = _file(tmp_path / "dl" / "film.mkv", 3_000_000)
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp_dest(server), "")
    assert e.value.temporary
    assert not (server.root / "film.mkv").exists()
    assert src.exists()


async def test_ftp_cancel_cleans_up(tmp_path, ftp_factory):
    from pyftpdlib.handlers import FTPHandler, ThrottledDTPHandler
    dtp = type("Slow", (ThrottledDTPHandler,), {"read_limit": 300_000})
    server = ftp_factory(handler=type("H", (FTPHandler,), {"dtp_handler": dtp}))
    src = _file(tmp_path / "dl" / "film.mkv", 4_000_000)
    started = asyncio.Event()
    task = asyncio.create_task(upload(src, _ftp_dest(server), "",
                                      lambda s, t: started.set()))
    await asyncio.wait_for(started.wait(), 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)
    for _ in range(100):
        if not list(server.root.iterdir()):
            break
        await asyncio.sleep(0.05)
    assert list(server.root.iterdir()) == []


def _self_signed(tmp_path: Path) -> Path:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    path = tmp_path / "cert.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return path


async def test_ftps_trust_on_first_use(tmp_path, ftp_factory, monkeypatch):
    pytest.importorskip("OpenSSL")
    from cryptography import x509
    from pyftpdlib.handlers import TLS_FTPHandler
    passwords = []

    class Counting(TLS_FTPHandler):
        def ftp_PASS(self, line):
            passwords.append(line)
            return super().ftp_PASS(line)

    cert = _self_signed(tmp_path)
    der = x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(
        __import__("cryptography.hazmat.primitives.serialization",
                   fromlist=["Encoding"]).Encoding.DER)
    expected = dmod.tls_fingerprint_of(der)
    server = ftp_factory(tls_cert=cert, handler=Counting)
    src = _file(tmp_path / "dl" / "a.bin", 700_000)
    dest = _ftp_dest(server, ftps=True)
    # self-signed: normal checks refuse it, the test shows its fingerprint (no login)
    result = await dmod.test(dest)
    assert (result.ok, result.needs_trust, result.fingerprint) == (False, True, expected)
    assert result.message == dmod.TRUST_NEW_TLS and passwords == []
    with pytest.raises(UploadError) as e:
        await upload(src, dest, "")
    assert e.value.reason == dmod.TLS_UNVERIFIED and not e.value.temporary
    # the user trusts it: pinned, then control and data channels are checked against it
    result = await dmod.test(dest, trust=expected)
    assert (result.ok, result.pinned) == (True, True) and dest.tls_fingerprint == expected
    assert await upload(src, dest, "x") == "x/a.bin"
    assert (server.root / "x" / "a.bin").read_bytes() == src.read_bytes()
    # another certificate: refused before the password is sent
    passwords.clear()
    other = _ftp_dest(server, ftps=True, tls_fingerprint="SHA256:" + ":".join(["00"] * 32))
    with pytest.raises(UploadError) as e:
        await upload(src, other, "")
    assert e.value.reason == dmod.TLS_CHANGED and not e.value.temporary
    result = await dmod.test(other)
    assert (result.needs_trust, result.fingerprint, result.message) == (
        True, expected, dmod.TRUST_CHANGED)
    assert passwords == []
    # with a CA the server is trusted: normal checks, nothing to pin
    monkeypatch.setattr(dmod, "_ftps_context",
                        lambda: ssl.create_default_context(cafile=str(cert)))
    plain = _ftp_dest(server, ftps=True)
    result = await dmod.test(plain)
    assert result.ok and not result.pinned and plain.tls_fingerprint == ""
    assert await upload(src, plain, "x") == "x/a (1).bin"


# --- SFTP -----------------------------------------------------------------------------

class SftpServer:
    def __init__(self, root: Path, host_key, client_key=None, cut_after=None,
                 server_keys=None, rate=None):
        self.root = root
        self.rate = rate            # bytes/s the server writes (a slow link)
        self.server_keys = server_keys or [host_key]
        root.mkdir(parents=True, exist_ok=True)
        self.host_key = host_key
        self.client_key = client_key
        self.cut_after = cut_after
        self.password_attempts = 0
        self.listener = None

    async def start(self):
        outer = self

        class _Server(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, username, password):
                outer.password_attempts += 1
                return username == USER and password == PASSWORD

            def public_key_auth_supported(self):
                return outer.client_key is not None

            def validate_public_key(self, username, key):
                return username == USER and outer.client_key is not None and \
                    key.public_data == outer.client_key.public_data

        class _Sftp(asyncssh.SFTPServer):
            def __init__(self, chan):
                super().__init__(chan, chroot=str(outer.root).encode())
                self.chan = chan

            def write(self, file_obj, offset, data):
                if outer.cut_after is not None and offset >= outer.cut_after:
                    self.chan.get_extra_info("connection").abort()
                    return
                if outer.rate is not None:
                    return self._slow_write(file_obj, offset, data)
                return super().write(file_obj, offset, data)

            async def _slow_write(self, file_obj, offset, data):
                await asyncio.sleep(len(data) / outer.rate)
                return super().write(file_obj, offset, data)

        self.listener = await asyncssh.listen(
            "127.0.0.1", 0, server_host_keys=self.server_keys, server_factory=_Server,
            sftp_factory=_Sftp, allow_scp=False)
        self.port = self.listener.sockets[0].getsockname()[1]
        return self

    async def close(self):
        self.listener.close()
        await self.listener.wait_closed()


@pytest.fixture
async def sftp_factory(tmp_path):
    servers = []

    async def make(**kw):
        kw.setdefault("host_key", asyncssh.generate_private_key("ssh-ed25519"))
        server = await SftpServer(tmp_path / "sftproot", **kw).start()
        servers.append(server)
        return server
    yield make
    for s in servers:
        await s.close()


def _sftp_dest(server, **kw):
    base = dict(id="srv", name="Server", kind="sftp", host="127.0.0.1", port=server.port,
                user=USER, password=PASSWORD, path="/upload",
                host_key=server.host_key.get_fingerprint("sha256"))
    base.update(kw)
    return Destination(**base)


async def test_sftp_password_host_key_and_names(tmp_path, sftp_factory):
    server = await sftp_factory()
    src = _file(tmp_path / "dl" / "film.mkv", 1_200_000)
    dest = _sftp_dest(server, host_key="")
    expected = server.host_key.get_fingerprint("sha256")
    # never trusted silently: the copy refuses, the test shows the key (no password sent)
    with pytest.raises(UploadError) as e:
        await upload(src, dest, "")
    assert e.value.reason == dmod.SFTP_UNCONFIRMED and not e.value.temporary
    result = await dmod.test(dest)
    assert (result.ok, result.needs_trust, result.fingerprint, result.message) == (
        False, True, expected, dmod.TRUST_NEW_SFTP)
    assert dest.host_key == "" and server.password_attempts == 0
    assert not (server.root / "upload").exists()
    result = await dmod.test(dest, trust="SHA256:altra")         # not what it presents
    assert result.needs_trust and dest.host_key == ""
    result = await dmod.test(dest, trust=expected)
    assert (result.ok, result.pinned, result.message) == (True, True, "Connessione riuscita")
    assert dest.host_key == expected and expected.startswith("SHA256:")
    assert (await dmod.test(dest)).pinned is False
    calls = Calls()
    assert await upload(src, dest, "Film", calls) == "/upload/Film/film.mkv"
    assert (server.root / "upload" / "Film" / "film.mkv").read_bytes() == src.read_bytes()
    assert calls.calls[-1] == (1_200_000, 1_200_000)
    assert await upload(src, dest, "Film") == "/upload/Film/film (1).mkv"
    assert not list(server.root.rglob("*.parte-xdccmule"))
    assert dest.host_key == expected


async def test_sftp_changed_host_key_is_refused_before_login(tmp_path, sftp_factory):
    server = await sftp_factory()
    dest = _sftp_dest(server, host_key="SHA256:" + "A" * 43)
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    with pytest.raises(UploadError) as e:
        await upload(src, dest, "")
    assert e.value.reason == "l'impronta del server è cambiata" and not e.value.temporary
    result = await dmod.test(dest)
    assert (result.ok, result.needs_trust, result.message) == (False, True, dmod.TRUST_CHANGED)
    assert result.fingerprint == server.host_key.get_fingerprint("sha256")
    assert server.password_attempts == 0          # the password was never sent
    assert dest.host_key == "SHA256:" + "A" * 43
    assert not (server.root / "upload").exists()


async def test_sftp_private_key(tmp_path, sftp_factory):
    client_key = asyncssh.generate_private_key("ssh-ed25519")
    server = await sftp_factory(client_key=client_key)
    text = client_key.export_private_key("pkcs8-pem", passphrase="frase").decode()
    dest = _sftp_dest(server, password="", key=text, passphrase="frase", path="dati")
    src = _file(tmp_path / "dl" / "a.bin", 50_000)
    assert await upload(src, dest, "") == "dati/a.bin"
    assert (server.root / "dati" / "a.bin").read_bytes() == src.read_bytes()
    other = asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode()
    result = await dmod.test(_sftp_dest(server, password="", key=other))
    assert (result.ok, result.message, result.temporary) == (
        False, "credenziali non valide", False)
    result = await dmod.test(_sftp_dest(server, password="", key=text, passphrase="no"))
    assert result.message == "Passphrase della chiave privata errata"
    # encrypted OpenSSH keys (bcrypt)
    pytest.importorskip("bcrypt")
    openssh = client_key.export_private_key("openssh", passphrase="frase").decode()
    dest = _sftp_dest(server, password="", key=openssh, passphrase="frase", path="dati")
    assert await upload(src, dest, "") == "dati/a (1).bin"


async def test_sftp_errors(tmp_path, sftp_factory):
    server = await sftp_factory()
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    with pytest.raises(UploadError) as e:
        await upload(src, _sftp_dest(server, password="no"), "")
    assert e.value.reason == "credenziali non valide" and not e.value.temporary
    (server.root / "chiusa").mkdir()
    os.chmod(server.root / "chiusa", 0o500)
    try:
        with pytest.raises(UploadError) as e:
            await upload(src, _sftp_dest(server, path="/chiusa"), "")
        assert e.value.reason == "accesso negato alla cartella" and not e.value.temporary
    finally:
        os.chmod(server.root / "chiusa", 0o700)
    result = await dmod.test(_sftp_dest(server, port=_free_port()))
    assert (result.message, result.temporary) == ("server non raggiungibile", True)


async def test_sftp_server_closing_mid_transfer(tmp_path, sftp_factory):
    server = await sftp_factory(cut_after=500_000)
    src = _file(tmp_path / "dl" / "film.mkv", 2_000_000)
    with pytest.raises(UploadError) as e:
        await upload(src, _sftp_dest(server), "")
    assert e.value.temporary
    assert not (server.root / "upload" / "film.mkv").exists()


# --- SMB (smbclient replaced by a fake over a local folder) ----------------------------

class FakeSmb:
    """The few smbclient functions used, over ``root`` (\\\\host\\share\\a → root/a)."""

    def __init__(self, root: Path):
        from smbprotocol.exceptions import SMBOSError
        from smbprotocol.header import NtStatus
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.SMBOSError, self.NtStatus = SMBOSError, NtStatus
        self.sessions = []
        self.fail = {}             # function name → exception
        self.cut_after = None      # bytes written before the "network" goes away
        self.hang_after = None     # bytes written before the NAS stops answering
        self.released = threading.Event()   # set when the connection is reset (abort)
        self.threads = set()
        self.closed = 0
        self.rate = None           # bytes/s: a slow link (each write waits its share)
        self.slow_from = 0         # the rate applies from this offset on (a speed drop)
        self.stuck_send = False    # writes block like a send under smbprotocol's _sock_lock
        self.sock_down = threading.Event()      # the raw socket was shut down
        self.write_returned = threading.Event()  # the blocked write came back

    def _local(self, path):
        parts = path.lstrip("\\").split("\\")
        assert parts[:2] == ["nas.local", "Video"], path
        return self.root.joinpath(*parts[2:])

    def _maybe_fail(self, name, path=""):
        if name in self.fail:
            raise self.fail[name]

    def register_session(self, server, **kw):
        self._maybe_fail("register_session")
        self.threads.add(threading.current_thread().name)
        self.sessions.append((server, kw["username"], kw["port"]))
        if self.stuck_send:            # like smbclient: Connection → Tcp transport → socket
            fake = self

            class _Sock:
                def shutdown(self, how):
                    assert how == socket.SHUT_RDWR
                    fake.sock_down.set()

            conn = type("Connection", (), {})()
            conn.transport = type("Tcp", (), {})()
            conn.transport._sock = _Sock()
            kw["connection_cache"][f"{server}:{kw['port']}"] = conn

    def reset_connection_cache(self, fail_on_error=True, connection_cache=None):
        if self.stuck_send:            # disconnect() needs _sock_lock, held by the send
            self.sock_down.wait(10)
            if connection_cache is not None:
                connection_cache.clear()
        self.closed += 1
        self.released.set()

    def stat(self, path, **kw):
        self._maybe_fail("stat")
        p = self._local(path)
        if not p.exists():
            raise self.SMBOSError(self.NtStatus.STATUS_OBJECT_NAME_NOT_FOUND, path)
        return os.stat(p)

    def makedirs(self, path, exist_ok=False, **kw):
        self._maybe_fail("makedirs")
        self._local(path).mkdir(parents=True, exist_ok=exist_ok)

    def open_file(self, path, mode="r", **kw):
        self._maybe_fail("open_file")
        fh = open(self._local(path), mode)
        fake = self

        class _File:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                fh.close()

            def write(self, data):
                if fake.stuck_send:
                    fake.sock_down.wait(10)       # only a socket shutdown ends the send
                    fake.write_returned.set()
                    from smbprotocol.exceptions import SMBConnectionClosed
                    raise SMBConnectionClosed("SMB socket was closed")
                if fake.rate is not None and fh.tell() >= fake.slow_from:
                    import time as _time
                    _time.sleep(len(data) / fake.rate)
                if fake.hang_after is not None and fh.tell() >= fake.hang_after:
                    fake.released.wait(10)          # a dead NAS: no answer until reset
                    from smbprotocol.exceptions import SMBConnectionClosed
                    raise SMBConnectionClosed("SMB socket was closed")
                if fake.cut_after is not None and fh.tell() >= fake.cut_after:
                    from smbprotocol.exceptions import SMBConnectionClosed
                    raise SMBConnectionClosed("SMB socket was closed")
                return fh.write(data)
        return _File()

    def rename(self, src, dst, **kw):
        if self._local(dst).exists():
            raise self.SMBOSError(self.NtStatus.STATUS_OBJECT_NAME_COLLISION, dst)
        os.rename(self._local(src), self._local(dst))

    def remove(self, path, **kw):
        self._local(path).unlink()


@pytest.fixture
def fake_smb(tmp_path, monkeypatch):
    pytest.importorskip("smbprotocol")
    fake = FakeSmb(tmp_path / "share")
    monkeypatch.setattr(dmod, "_smbclient", lambda: fake)
    return fake


def _smb_dest(**kw):
    base = dict(id="nas", name="NAS", kind="smb", host="nas.local", share="Video",
                path="Download", user=USER, password=PASSWORD, domain="CASA")
    base.update(kw)
    return Destination(**base)


async def test_smb_upload_and_names(tmp_path, fake_smb):
    src = _file(tmp_path / "dl" / "film.mkv", 900_000)
    calls = Calls()
    remote = await upload(src, _smb_dest(), "Film", calls)
    assert remote == r"\\nas.local\Video\Download\Film\film.mkv"
    assert (fake_smb.root / "Download" / "Film" / "film.mkv").read_bytes() == src.read_bytes()
    assert calls.calls[-1] == (900_000, 900_000)
    assert fake_smb.sessions[0] == ("nas.local", "CASA\\mario", 445)
    remote = await upload(src, _smb_dest(port=4450), "Film")
    assert remote.endswith(r"\Film\film (1).mkv") and fake_smb.sessions[-1][2] == 4450
    assert (await dmod.test(_smb_dest())).ok
    assert not list(fake_smb.root.rglob("*.parte-xdccmule"))
    assert not list(fake_smb.root.rglob(".xdccmule-prova-*"))
    assert fake_smb.closed == 3


async def test_smb_errors(tmp_path, fake_smb):
    from smbprotocol.exceptions import SMBAuthenticationError, SMBOSError
    from smbprotocol.header import NtStatus
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    cases = [
        ("register_session", SMBAuthenticationError("Failed to authenticate"),
         "credenziali non valide", False),
        ("open_file", SMBOSError(NtStatus.STATUS_ACCESS_DENIED, r"\\nas.local\Video\x"),
         "accesso negato alla cartella", False),
        ("stat", SMBOSError(NtStatus.STATUS_BAD_NETWORK_NAME, r"\\nas.local\Video"),
         "condivisione SMB non trovata", False),
        ("register_session", ValueError("Failed to connect to 'nas.local:445': [Errno 61]"),
         "server non raggiungibile", True),
    ]
    for where, exc, reason, temporary in cases:
        fake_smb.fail = {where: exc}
        with pytest.raises(UploadError) as e:
            await upload(src, _smb_dest(), "")
        assert (e.value.reason, e.value.temporary) == (reason, temporary), where
    assert not list(fake_smb.root.rglob("a.bin"))


async def test_smb_network_lost_mid_copy(tmp_path, fake_smb):
    fake_smb.cut_after = 300_000
    src = _file(tmp_path / "dl" / "film.mkv", 1_000_000)
    with pytest.raises(UploadError) as e:
        await upload(src, _smb_dest(), "")
    assert e.value.reason == "connessione interrotta" and e.value.temporary
    assert not (fake_smb.root / "Download" / "film.mkv").exists()
    assert not list(fake_smb.root.rglob("*.parte-xdccmule"))      # cleaned up
    assert src.exists()


def test_errno_mapping():
    err = dmod._common_error(OSError(errno.ENOSPC, "full"), "write")
    assert err.reason == "spazio esaurito sulla destinazione" and not err.temporary
    assert dmod._common_error(ConnectionResetError(), "write").temporary


async def test_cancel_while_connecting_aborts_the_thread(tmp_path, monkeypatch):
    """A server that accepts but never answers: cancelling does not wait for the 30 s
    timeout, the connecting thread is broken from outside and finishes."""
    import time as _time
    monkeypatch.setattr(dmod, "CLEANUP_TIMEOUT", 0.3)
    mute = socket.socket()
    mute.bind(("127.0.0.1", 0))
    mute.listen(5)
    try:
        src = _file(tmp_path / "dl" / "a.bin", 10)
        dest = _ftp(port=mute.getsockname()[1])
        ops = dmod._FtpOps(dest)
        task = asyncio.create_task(ops.open())
        await asyncio.sleep(0.3)
        start = _time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await ops.close()
        assert _time.monotonic() - start < 3
        assert ops._pending.done()                # the thread is not left behind
        up = asyncio.create_task(upload(src, dest, ""))
        await asyncio.sleep(0.3)
        up.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(up, 5)
    finally:
        mute.close()


def test_fit_survives_lone_surrogates():
    name = "film\udc80" * 80 + ".mkv"
    out = dmod._fit(name)
    assert len(out.encode("utf-8", "surrogatepass")) <= dmod.NAME_BYTES and out.endswith(".mkv")
    assert dmod._fit("a\udcff.txt") == "a\udcff.txt"


def test_ftps_data_channel_is_checked_against_the_pin(monkeypatch):
    """Unit test (a pyftpdlib data channel with another certificate is not practical):
    ntransfercmd refuses a data connection whose certificate is not the pinned one."""
    import ftplib

    class Conn:
        closed = False

        def __init__(self, der):
            self.der = der

        def getpeercert(self, binary_form=False):
            return self.der

        def close(self):
            self.closed = True

    class Ctx:
        def __init__(self, der):
            self.der = der

        def wrap_socket(self, conn, **kw):
            return Conn(self.der)

    raw = Conn(b"")
    monkeypatch.setattr(ftplib.FTP, "ntransfercmd", lambda self, cmd, rest=None: (raw, 10))
    ftp = dmod._FTP_TLS.__new__(dmod._FTP_TLS)
    ftp._prot_p, ftp.host, ftp.sock = True, "h", object()
    ftp.pin = dmod.tls_fingerprint_of(b"good")
    ftp.context = Ctx(b"good")
    conn, size = ftp.ntransfercmd("STOR x")
    assert size == 10 and conn.der == b"good"
    ftp.context = Ctx(b"evil")
    with pytest.raises(UploadError) as e:
        ftp.ntransfercmd("STOR x")
    assert e.value.reason == dmod.TLS_CHANGED and not e.value.temporary


# --- a server that stops answering, thread pool, SMB timeout ---------------------------

async def test_copy_threads_are_not_the_default_executor(tmp_path, fake_smb):
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    await upload(src, _smb_dest(), "")
    assert fake_smb.threads and all(n.startswith("xdcc-copy") for n in fake_smb.threads)
    assert dmod._EXECUTOR._max_workers == 4


async def test_smb_receive_timeout_is_set(tmp_path, fake_smb, monkeypatch):
    monkeypatch.setenv("SMB_EXPERIMENTAL_TRANSPORT_RECEIVE_TIMEOUT", "x")
    monkeypatch.delenv("SMB_EXPERIMENTAL_TRANSPORT_RECEIVE_TIMEOUT")
    await upload(_file(tmp_path / "dl" / "a.bin", 10), _smb_dest(), "")
    assert os.environ["SMB_EXPERIMENTAL_TRANSPORT_RECEIVE_TIMEOUT"] == "30"
    monkeypatch.setenv("SMB_EXPERIMENTAL_TRANSPORT_RECEIVE_TIMEOUT", "90")
    dmod._smb_env()                              # a value chosen by the user stays
    assert os.environ["SMB_EXPERIMENTAL_TRANSPORT_RECEIVE_TIMEOUT"] == "90"


async def test_smb_stalled_transfer_is_aborted(tmp_path, fake_smb, monkeypatch):
    import time as _time
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.5)
    monkeypatch.setattr(dmod, "CLEANUP_TIMEOUT", 0.3)
    fake_smb.hang_after = 300_000
    src = _file(tmp_path / "dl" / "film.mkv", 1_000_000)
    start = _time.monotonic()
    with pytest.raises(UploadError) as e:
        await upload(src, _smb_dest(), "")
    assert e.value.reason.startswith("connessione interrotta (nessun dato da ")
    assert e.value.temporary and _time.monotonic() - start < 5
    assert fake_smb.released.is_set()                   # the hung call was broken
    assert not list(fake_smb.root.rglob("*.parte-xdccmule"))
    assert not (fake_smb.root / "Download" / "film.mkv").exists() and src.exists()
    assert dmod.stalled_message() == "connessione interrotta (nessun dato da 1 s)"
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", dmod.TIMEOUT * 2)
    assert dmod.stalled_message() == "connessione interrotta (nessun dato da 60 s)"


async def test_smb_send_stuck_in_the_socket_is_released(tmp_path, fake_smb, monkeypatch):
    """A send blocked under smbprotocol's _sock_lock is not freed by
    reset_connection_cache: the raw socket is shut down first."""
    import time as _time
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.5)
    monkeypatch.setattr(dmod, "CLEANUP_TIMEOUT", 0.3)
    fake_smb.stuck_send = True
    src = _file(tmp_path / "dl" / "film.mkv", 100_000)
    start = _time.monotonic()
    with pytest.raises(UploadError) as e:
        await upload(src, _smb_dest(), "")
    assert e.value.reason.startswith("connessione interrotta (nessun dato") and e.value.temporary
    assert fake_smb.write_returned.wait(2)           # unstick freed the copy thread
    assert _time.monotonic() - start < 2 + 0.5 + 0.3
    assert fake_smb.sock_down.is_set()
    assert src.exists() and not (fake_smb.root / "Download" / "film.mkv").exists()


async def test_smb_stuck_send_cancelled_like_engine_stop(tmp_path, fake_smb, monkeypatch):
    """Engine.stop cancels the copies (Uploader.shutdown): a stuck SMB send ends too."""
    import time as _time
    monkeypatch.setattr(dmod, "CLEANUP_TIMEOUT", 0.3)
    fake_smb.stuck_send = True
    src = _file(tmp_path / "dl" / "film.mkv", 100_000)
    task = asyncio.ensure_future(upload(src, _smb_dest(), ""))
    for _ in range(200):
        if fake_smb.sessions:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)
    start = _time.monotonic()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert fake_smb.write_returned.wait(2) and _time.monotonic() - start < 3
    assert fake_smb.sock_down.is_set()
    assert src.exists() and not (fake_smb.root / "Download" / "film.mkv").exists()


def test_smb_abort_without_the_socket_attribute(monkeypatch):
    """A changed smbprotocol (no transport._sock): today's reset, no crash."""
    ops = dmod._SmbOps(_smb_dest())
    resets = []
    ops.smb = type("S", (), {"reset_connection_cache": staticmethod(
        lambda **kw: resets.append(kw))})()
    ops.cache["nas.local:445"] = object()
    conn = type("C", (), {})()
    conn.transport = type("T", (), {"_sock": None})()
    ops.cache["other:445"] = conn
    ops._abort()
    assert len(resets) == 1


async def test_smb_slow_copy_is_not_aborted(tmp_path, fake_smb, monkeypatch):
    """1 KiB/s for 3x STALL_TIMEOUT (scaled down: writes of SLOW_CHUNK) completes."""
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.5)
    monkeypatch.setattr(dmod, "SLOW_CHUNK", 256)
    fake_smb.rate = 1024
    src = _file(tmp_path / "dl" / "film.mkv", 1536)
    remote = await upload(src, _smb_dest(), "")
    assert remote.endswith(r"\film.mkv")
    assert (fake_smb.root / "Download" / "film.mkv").read_bytes() == src.read_bytes()


async def test_smb_speed_drop_mid_copy_is_not_aborted(tmp_path, fake_smb, monkeypatch):
    """A fast link (writes grown to the largest size) that drops to 200 KB/s: the
    largest write still moves within STALL_TIMEOUT, the copy completes."""
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.6)
    fake_smb.rate, fake_smb.slow_from = 200 * 1024, 2_000_000
    src = _file(tmp_path / "dl" / "film.mkv", 2_300_000)
    await upload(src, _smb_dest(), "")
    assert (fake_smb.root / "Download" / "film.mkv").read_bytes() == src.read_bytes()


def test_pace_stays_small_enough():
    """Largest write 64 KiB, sized to ~STALL_TIMEOUT/60 of transfer: a write grown on
    a fast link is aborted only by a drop of more than ~60x."""
    assert dmod.CHUNK <= 64 * 1024
    pace = dmod._Pace()
    for _ in range(20):
        pace.done(pace.size, 0.0001)
    assert pace.size == dmod.CHUNK
    pace.done(pace.size, dmod.CHUNK / 1024)          # 1 KiB/s now
    assert pace.size == dmod.SLOW_CHUNK
    assert dmod._Pace.target() == pytest.approx(dmod.STALL_TIMEOUT / 60)


def test_sftp_pace_grows_to_256_kib_and_still_shrinks():
    assert dmod.SFTP_CHUNK == 256 * 1024 and dmod.CHUNK == 64 * 1024
    pace = dmod._Pace(dmod.SFTP_CHUNK)
    for _ in range(20):
        pace.done(pace.size, 0.0001)
    assert pace.size == dmod.SFTP_CHUNK
    pace.done(pace.size, dmod.SFTP_CHUNK / 1024)     # 1 KiB/s now
    assert pace.size == dmod.SLOW_CHUNK


async def test_sftp_writes_grow_past_the_smb_ceiling(tmp_path, sftp_factory, monkeypatch):
    sizes = []
    real_done = dmod._Pace.done

    def done(self, n, elapsed):
        sizes.append((self.ceiling, n))
        real_done(self, n, 0.0001)                    # a fast link, whatever the machine
    monkeypatch.setattr(dmod._Pace, "done", done)
    server = await sftp_factory()
    src = _file(tmp_path / "dl" / "film.mkv", 3_000_000)
    await upload(src, _sftp_dest(server), "")
    assert (server.root / "upload" / "film.mkv").read_bytes() == src.read_bytes()
    assert {c for c, _ in sizes} == {dmod.SFTP_CHUNK}
    assert max(n for _, n in sizes) == dmod.SFTP_CHUNK


async def test_sftp_slow_copy_is_not_aborted(tmp_path, sftp_factory, monkeypatch):
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.5)
    monkeypatch.setattr(dmod, "SLOW_CHUNK", 256)
    server = await sftp_factory(rate=1024)
    src = _file(tmp_path / "dl" / "film.mkv", 1536)
    await upload(src, _sftp_dest(server), "")
    assert (server.root / "upload" / "film.mkv").read_bytes() == src.read_bytes()


async def test_sftp_no_byte_for_stall_timeout_is_aborted(tmp_path, sftp_factory, monkeypatch):
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.5)
    monkeypatch.setattr(dmod, "SLOW_CHUNK", 256)
    server = await sftp_factory(rate=100)                # 256 B take 2.5 s: no progress
    src = _file(tmp_path / "dl" / "film.mkv", 1536)
    with pytest.raises(UploadError) as e:
        await upload(src, _sftp_dest(server), "")
    assert e.value.reason.startswith("connessione interrotta (nessun dato") and e.value.temporary


def test_ftp_sends_small_blocks(monkeypatch):
    """FTP: storbinary blocks of at most 16 KiB, progress after each one."""
    ops = dmod._FtpOps(_ftp())
    seen = {}

    class _Ftp:
        def storbinary(self, cmd, fp, blocksize, callback):
            seen["blocksize"] = blocksize
            while block := fp.read(blocksize):
                callback(block)
            return "226 ok"

    ops.ftp = _Ftp()
    sent = []
    ops._put(b"x" * 100_000, [], "a.bin", sent.append)
    assert seen["blocksize"] <= 16 * 1024 and dmod.SLOW_CHUNK <= 16 * 1024
    assert sent[-1] == 100_000 and len(sent) >= 100_000 // (16 * 1024)


def test_copy_chunks_adapts_to_the_link(monkeypatch):
    """Writes start at SLOW_CHUNK, grow on a fast link (up to CHUNK), every partial
    write is reported."""
    import io as _io
    writes, sent = [], []

    def write(view):
        writes.append(len(view))
        return min(len(view), 100_000)           # a raw SMB write may take less
    dmod._copy_chunks(_io.BytesIO(b"y" * 3_000_000), write, sent.append)
    assert writes[0] == dmod.SLOW_CHUNK and max(writes) <= dmod.CHUNK
    assert max(writes) > dmod.SLOW_CHUNK and sent[-1] == 3_000_000
    assert sent == sorted(sent) and len(sent) == len(writes)


async def test_sftp_missing_asyncssh(tmp_path, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "asyncssh", None)
    dest = Destination(id="srv", name="Server", kind="sftp", host="127.0.0.1", user=USER,
                       password=PASSWORD, path="/upload", host_key="SHA256:abc")
    result = await dmod.test(dest)
    assert not result.ok and result.message == "SFTP non disponibile su questo sistema"
    assert not result.temporary
    with pytest.raises(UploadError) as e:
        await upload(_file(tmp_path / "dl" / "a.bin", 10), dest, "")
    assert e.value.reason == "SFTP non disponibile su questo sistema"
    assert not e.value.temporary


async def test_ftp_stalled_transfer_is_aborted(tmp_path, ftp_factory, monkeypatch):
    import time as _time
    from pyftpdlib.handlers import FTPHandler, ThrottledDTPHandler
    monkeypatch.setattr(dmod, "STALL_TIMEOUT", 0.5)
    monkeypatch.setattr(dmod, "CLEANUP_TIMEOUT", 0.3)
    dtp = type("Stuck", (ThrottledDTPHandler,), {"read_limit": 1_000})
    server = ftp_factory(handler=type("H", (FTPHandler,), {"dtp_handler": dtp}))
    src = _file(tmp_path / "dl" / "film.mkv", 30_000_000)
    start = _time.monotonic()
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp_dest(server), "")
    assert e.value.reason.startswith("connessione interrotta (nessun dato") and e.value.temporary
    assert _time.monotonic() - start < 10
    for _ in range(100):
        if not list(server.root.iterdir()):
            break
        await asyncio.sleep(0.05)
    assert list(server.root.iterdir()) == []              # the temp file was removed


# --- FTP servers that do not tell the size ---------------------------------------------

def _no_size_handler(drop=("SIZE",), stor_reply=None):
    from pyftpdlib.handlers import FTPHandler

    def respond(self, resp, logfun=None):
        if stor_reply and resp.startswith("226"):
            resp = stor_reply + resp[3:]
        return FTPHandler.respond(self, resp) if logfun is None else \
            FTPHandler.respond(self, resp, logfun)

    cmds = {k: v for k, v in FTPHandler.proto_cmds.items() if k not in drop}
    return type("NoSize", (FTPHandler,), {"proto_cmds": cmds, "respond": respond})


@pytest.mark.parametrize("drop, stor_reply", [
    (("SIZE",), "250"),                       # MLST tells the size
    (("SIZE", "MLST"), "250"),                # the listing tells it
    (("SIZE", "MLST", "LIST"), None),         # nothing: complete transfer (226) and bytes
])
async def test_ftp_without_size(tmp_path, ftp_factory, drop, stor_reply):
    server = ftp_factory(handler=_no_size_handler(drop, stor_reply))
    src = _file(tmp_path / "dl" / "film.mkv", 700_000)
    assert await upload(src, _ftp_dest(server, path="video"), "") == "video/film.mkv"
    assert (server.root / "video" / "film.mkv").read_bytes() == src.read_bytes()
    assert await upload(src, _ftp_dest(server, path="video"), "") == "video/film (1).mkv"


async def test_ftp_size_cannot_be_checked(tmp_path, ftp_factory):
    server = ftp_factory(handler=_no_size_handler(("SIZE", "MLST", "LIST"), "250"))
    src = _file(tmp_path / "dl" / "film.mkv", 70_000)
    with pytest.raises(UploadError) as e:
        await upload(src, _ftp_dest(server), "")
    assert e.value.reason == "il server FTP non permette di verificare la dimensione"
    assert not e.value.temporary
    assert list(server.root.iterdir()) == []


def test_ftp_list_sizes():
    ops = dmod._FtpOps(_ftp())

    class Listing:
        def retrlines(self, cmd, cb):
            for line in ("drwxr-xr-x 1 u g 0 Nov 22 10:00 film.mkv dir",
                         "-rw-r--r--   1 owner group   1234 Nov 22 10:00 film con spazi.mkv",
                         "11-22-26  10:00AM               99 vecchio.txt"):
                cb(line)
    ops.ftp = Listing()
    assert ops._list_size([], "film con spazi.mkv") == 1234
    assert ops._list_size([], "vecchio.txt") == 99
    assert ops._list_size([], "altro") is None


# --- SFTP host certificates, bcrypt ----------------------------------------------------

async def test_sftp_host_certificates(tmp_path, sftp_factory):
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    ca = asyncssh.generate_private_key("ssh-ed25519")
    cert = ca.generate_host_certificate(host_key, "127.0.0.1", principals=["127.0.0.1"])
    keypair = (host_key, cert)
    src = _file(tmp_path / "dl" / "a.bin", 1000)
    # certificate and plain key: the plain key is used (and its fingerprint pinned)
    both = await sftp_factory(host_key=host_key, server_keys=[keypair])
    probe = await dmod.test(_sftp_dest(both, host_key=""))
    assert probe.needs_trust and probe.fingerprint == host_key.get_fingerprint("sha256")
    assert await upload(src, _sftp_dest(both), "") == "/upload/a.bin"
    # certificate only: a clear message, not "fingerprint not confirmed"
    cert_only = asyncssh.load_keypairs([keypair])[0]
    assert cert_only.host_key_algorithms == (b"ssh-ed25519-cert-v01@openssh.com",)
    only = await sftp_factory(host_key=host_key, server_keys=[cert_only])
    with pytest.raises(UploadError) as e:
        await upload(src, _sftp_dest(only), "")
    assert e.value.reason == dmod.SFTP_CERT_ONLY and not e.value.temporary
    probe = await dmod.test(_sftp_dest(only, host_key=""))
    assert (probe.ok, probe.message, probe.needs_trust) == (False, dmod.SFTP_CERT_ONLY, False)


def test_encrypted_openssh_key_without_bcrypt_says_how(monkeypatch):
    pytest.importorskip("bcrypt")
    import asyncssh.public_key as pk
    key = asyncssh.generate_private_key("ssh-ed25519")
    text = key.export_private_key("openssh", passphrase="frase").decode()
    monkeypatch.setattr(pk, "_bcrypt_available", False)
    with pytest.raises(UploadError) as e:
        dmod._import_key(text, "frase")
    assert "pip install 'xdccmule[sshkeys]'" in e.value.reason and not e.value.temporary


def test_certificates_only_seen_by_the_client():
    assert dmod._certificates_only(
        "No matching host key algorithm found, sent ssh-ed25519,rsa-sha2-256 and received "
        "ssh-ed25519-cert-v01@openssh.com")
    assert not dmod._certificates_only(
        "No matching host key algorithm found, sent ssh-ed25519-cert-v01@openssh.com and "
        "received ssh-dss")
