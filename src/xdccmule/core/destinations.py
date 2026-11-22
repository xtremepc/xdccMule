"""Where completed downloads end up: the local folder or a network share (no Qt).

A destination is the local download folder ("Questo computer", id ``locale``, always
present, the only local one) or a server reached with SMB (``smbprotocol.smbclient``),
SFTP (``asyncssh``) or FTP/FTPS (``ftplib``). Network libraries are imported only when
used: the desktop app runs without them.

Copies write ``<name>.parte-xdccmule`` first, check the remote size, then rename to the
first free name (``a.mkv``, ``a (1).mkv`` …): never overwrite, never a half file under
the final name. Two copies of the same name to the same folder run one after the other.
Blocking libraries (ftplib, smbclient, local copy) run in a thread of their own pool
(``xdcc-copy``, never the default executor) that stops between chunks when the asyncio
task is cancelled. A transfer that makes no progress for STALL_TIMEOUT is aborted.

Errors are ``UploadError`` with an Italian ``reason`` (never a secret) and ``temporary``:
a network problem is worth retrying, wrong credentials or a folder that cannot be
written are not.

Server identity (SFTP host key, FTPS certificate that normal checks refuse) is never
trusted silently: ``test(dest)`` reports the fingerprint with ``needs_trust``; the user
confirms and ``test(dest, trust=fingerprint)`` pins it in ``dest.host_key`` /
``dest.tls_fingerprint`` (``ProbeResult.pinned``: the caller saves the destination).
``upload`` refuses an SFTP server whose key was never confirmed, and any server whose
pinned fingerprint changed.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import ftplib
import functools
import hashlib
import io
import logging
import os
import re
import secrets
import socket
import ssl
import string
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

from xdccmule.core.irc.protocol import safe_filename
from xdccmule.core.settings import LOCAL_DESTINATION, Settings

log = logging.getLogger(__name__)

Kind = Literal["local", "smb", "sftp", "ftp"]
KINDS = ("local", "smb", "sftp", "ftp")
KIND_NAMES = {"local": "Cartella locale", "smb": "SMB", "sftp": "SFTP", "ftp": "FTP"}
DEFAULT_PORTS = {"smb": 445, "sftp": 22, "ftp": 21}
LOCAL_NAME = "Questo computer"
SECRETS = ("password", "key", "passphrase")
TEMP_SUFFIX = ".parte-xdccmule"
NAME_MAX = 60
NAME_BYTES = 255               # file name limit (UTF-8 bytes; SMB: 255 UTF-16 units, looser)
TIMEOUT = 30.0                 # seconds: connection and every network operation
STALL_TIMEOUT = TIMEOUT * 2    # a transfer with no progress for this long is aborted
CLEANUP_TIMEOUT = 5.0          # removing the temp file after an error or a cancel
COPY_THREADS = 4               # threads of the copy pool (MAX_UPLOADS copies + tests)
CHUNK = 64 * 1024              # largest write (a fast link): small, see _Pace
SFTP_CHUNK = 256 * 1024        # SFTP's largest write: asyncssh pipelines it, _Pace still shrinks it
SLOW_CHUNK = 16 * 1024         # smallest write: on a slow link progress is still seen
PROGRESS_INTERVAL = 0.25       # at most ~4 progress calls per second (+ the final one)
MAX_NAME_TRIES = 1000          # a (1) … a (999)
OK_MESSAGE = "Connessione riuscita"
SOURCE_GONE = "il file da copiare non è più sul disco locale"
SFTP_UNCONFIRMED = "impronta del server non ancora confermata: usa «Prova connessione»"
SFTP_CHANGED = "l'impronta del server è cambiata"
SFTP_CERT_ONLY = ("il server usa certificati SSH: non supportati, usa una chiave del "
                  "server")
FTP_NO_SIZE = "il server FTP non permette di verificare la dimensione"
SSHKEYS_HINT = "pip install 'xdccmule[sshkeys]'"
TLS_UNVERIFIED = ("certificato del server non verificabile: usa «Prova connessione» "
                  "per fidarti")
TLS_CHANGED = "il certificato del server è cambiato"
TRUST_NEW_SFTP = ("Server mai visto: controlla l'impronta e scegli «Fidati di questo "
                  "server»")
TRUST_NEW_TLS = ("Certificato del server non verificabile (autofirmato?): controlla "
                 "l'impronta e scegli «Fidati di questo server»")
TRUST_CHANGED = ("L'impronta del server è cambiata: se non l'hai cambiato tu, qualcuno "
                 "potrebbe spacciarsi per lui")

ProgressCallback = Callable[[int, int], None]

# blocking destination work never runs in the default executor (web password hashing,
# multi-source joins): a dead NAS must not starve them
_EXECUTOR = ThreadPoolExecutor(max_workers=COPY_THREADS, thread_name_prefix="xdcc-copy")


async def _to_thread(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(
        _EXECUTOR, functools.partial(fn, *args))


def _side_thread(fn) -> asyncio.Future:
    """Run ``fn`` in a new daemon thread (aborting a stuck copy must not queue behind
    the stuck threads of the pool)."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def settle(result, exc) -> None:
        if fut.done():
            return
        if exc is not None:
            fut.set_exception(exc)
        else:
            fut.set_result(result)

    def run() -> None:
        try:
            result, exc = fn(), None
        except BaseException as e:      # handed to the future
            result, exc = None, e
        with contextlib.suppress(RuntimeError):     # the loop is gone
            loop.call_soon_threadsafe(settle, result, exc)

    threading.Thread(target=run, name="xdcc-copy-abort", daemon=True).start()
    return fut


def stalled_message() -> str:
    return f"connessione interrotta (nessun dato da {max(1, round(STALL_TIMEOUT))} s)"

_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_SHARE_BAD = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
_HOST_BAD = re.compile(r"[\s/\\@\x00-\x1f\x7f]")
_ID_CHARS = string.ascii_lowercase + string.digits
_NAME_RESERVE = len(f" ({MAX_NAME_TRIES - 1})") + len(TEMP_SUFFIX)


@dataclass
class Destination:
    id: str
    name: str
    kind: Kind
    host: str = ""
    port: int = 0              # 0 = the default port of the kind
    share: str = ""            # SMB share
    path: str = ""             # folder (SMB: inside the share; local: absolute)
    user: str = ""
    password: str = field(default="", repr=False)
    domain: str = ""           # SMB, optional
    key: str = field(default="", repr=False)          # SFTP private key (pasted text)
    passphrase: str = field(default="", repr=False)   # of the private key, optional
    ftps: bool = False
    keep_local: bool = False   # also keep the file in the local folder
    host_key: str = ""         # SFTP server key "SHA256:…" confirmed by the user
    tls_fingerprint: str = ""  # FTPS certificate "SHA256:AB:…" confirmed by the user


@dataclass
class ProbeResult:
    """What ``test`` found; ``message`` is Italian and has no secret."""
    ok: bool
    message: str
    temporary: bool = False
    fingerprint: str = ""      # what the server presented (SFTP key / FTPS certificate)
    needs_trust: bool = False  # not trusted (new or changed): ask, then test(trust=…)
    pinned: bool = False       # dest.host_key / tls_fingerprint was just set: save dest


class UploadError(Exception):
    """A copy (or a connection test) that failed: ``reason`` in Italian, no secrets."""

    def __init__(self, reason: str, temporary: bool) -> None:
        super().__init__(reason)
        self.reason = reason
        self.temporary = temporary


class _Cancelled(Exception):
    """Raised inside a copy thread when the asyncio task was cancelled."""


# --- model ----------------------------------------------------------------------------

def new_id(existing: set[str] | frozenset[str] = frozenset()) -> str:
    while True:
        slug = "".join(secrets.choice(_ID_CHARS) for _ in range(8))
        if slug != LOCAL_DESTINATION and slug not in existing:
            return slug


def local_destination(settings: Settings) -> Destination:
    return Destination(id=LOCAL_DESTINATION, name=LOCAL_NAME, kind="local",
                       path=settings.download_dir)


_TYPES = {f.name: (bool if f.type == "bool" else int if f.type == "int" else str)
          for f in fields(Destination)}
_NOT_FROM_CLIENT = ("id", "host_key", "tls_fingerprint")


def _typed_ok(value: Any, kind: type) -> bool:
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, kind)


def from_stored(data: dict) -> Destination | None:
    """A network Destination from its ``settings.destinations`` dict; None when unusable."""
    if not isinstance(data, dict) or data.get("kind") not in KINDS or \
            data.get("kind") == "local":
        return None
    values = {k: data[k] for k, kind in _TYPES.items() if _typed_ok(data.get(k), kind)}
    if not values.get("id") or values["id"] == LOCAL_DESTINATION:
        return None
    values.setdefault("name", values["id"])
    return Destination(**values)


def to_stored(dest: Destination) -> dict:
    """What goes in ``settings.destinations`` (secrets included: the file is 0600)."""
    return asdict(dest)


def list_destinations(settings: Settings) -> list[Destination]:
    """The local folder first, then the stored network destinations."""
    out = [local_destination(settings)]
    out += [d for d in map(from_stored, settings.destinations) if d is not None]
    return out


def get_destination(settings: Settings, dest_id: str) -> Destination | None:
    return next((d for d in list_destinations(settings) if d.id == dest_id), None)


def merged(previous: Destination | None, data: dict,
           existing_ids: set[str] | frozenset[str] = frozenset()) -> Destination:
    """A destination built from a form/API ``data`` dict over ``previous``.

    An empty (or missing) secret keeps the previous one; ``id``, ``host_key`` and
    ``tls_fingerprint`` never come from ``data`` (a new id is generated; a trusted
    fingerprint is forgotten when the kind, server, port or FTPS change). Unknown keys
    and wrong types are ignored: call ``validate``.
    """
    base = previous or Destination(id=new_id(set(existing_ids)), name="", kind="ftp")
    values = asdict(base)
    for key, kind in _TYPES.items():
        if key in _NOT_FROM_CLIENT or key not in data:
            continue
        value = data[key]
        if kind is int and isinstance(value, str):
            value = int(value.strip()) if value.strip().isdigit() else \
                0 if not value.strip() else value
        if not _typed_ok(value, kind) or (key in SECRETS and value == ""):
            continue
        values[key] = value.strip() if kind is str and key not in SECRETS else value
    dest = Destination(**values)
    if previous is not None:
        if (dest.kind, dest.host, dest.port) != (previous.kind, previous.host, previous.port):
            dest.host_key = ""
        if (dest.kind, dest.host, dest.port, dest.ftps) != (
                previous.kind, previous.host, previous.port, previous.ftps):
            dest.tls_fingerprint = ""
    return dest


def public(dest: Destination) -> dict:
    """The destination without secrets, for the API and the page."""
    out = asdict(dest)
    for key in SECRETS:
        del out[key]
    out["has_password"] = bool(dest.password)
    out["has_key"] = bool(dest.key)
    out["has_passphrase"] = bool(dest.passphrase)
    return out


def port_of(dest: Destination) -> int:
    return dest.port or DEFAULT_PORTS.get(dest.kind, 0)


def label(dest: Destination) -> str:
    """Server and folder, for logs and messages (no user, no secret)."""
    if dest.kind == "local":
        return dest.path
    where = f"{dest.host}:{port_of(dest)}"
    if dest.kind == "smb":
        where += f"/{dest.share}"
    return f"{dest.kind}://{where}/{dest.path.strip('/')}".rstrip("/")


# --- validation -----------------------------------------------------------------------

def _path_parts(path: str) -> list[str] | None:
    """The folders of ``path`` ('.' and empty dropped); None when it goes up (..)."""
    parts = [p for p in re.split(r"[/\\]", path) if p not in ("", ".")]
    return None if any(p == ".." for p in parts) else parts


def _key_shape_ok(key: str) -> bool:
    text = key.strip()
    return (text.startswith("-----BEGIN ") and "PRIVATE KEY-----" in text
            and "-----END " in text) or text.startswith("PuTTY-User-Key-File-")


def validate(dest: Destination) -> list[str]:
    """Italian messages, empty when the destination can be used (cheap: no key parsing,
    see ``key_problem``)."""
    if dest.kind not in KINDS or (dest.kind == "local" and dest.id != LOCAL_DESTINATION):
        return ["Tipo di destinazione non valido"]
    errors = []
    name = dest.name.strip() if isinstance(dest.name, str) else ""
    if not name:
        errors.append("Il nome è obbligatorio")
    elif len(name) > NAME_MAX or _CTRL.search(name):
        errors.append(f"Nome non valido (al massimo {NAME_MAX} caratteri)")
    if dest.kind == "local":
        if not dest.path.strip():
            errors.append("La cartella è obbligatoria")
        return errors
    host = dest.host.strip()
    if not host:
        errors.append("Il server è obbligatorio")
    elif _HOST_BAD.search(host):
        errors.append("Server non valido")
    if isinstance(dest.port, bool) or not isinstance(dest.port, int) or \
            not 0 <= dest.port <= 65535:
        errors.append("Porta non valida (1-65535)")
    if _CTRL.search(dest.path) or _path_parts(dest.path) is None:
        errors.append("Cartella non valida")
    if dest.kind == "smb":
        if not dest.share.strip():
            errors.append("La condivisione SMB è obbligatoria")
        elif _SHARE_BAD.search(dest.share.strip()):
            errors.append("Condivisione SMB non valida")
    if dest.kind in ("smb", "sftp") and not dest.user.strip():
        errors.append("L'utente è obbligatorio")
    if _CTRL.search(dest.user) or _CTRL.search(dest.domain):
        errors.append("Utente non valido")
    if any(c in dest.password for c in "\r\n\x00"):
        errors.append("La password non può andare a capo")
    if dest.kind == "sftp":
        if not dest.password and not dest.key.strip():
            errors.append("Serve la password o la chiave privata")
        elif dest.key.strip() and not _key_shape_ok(dest.key):
            errors.append("Chiave privata non valida")
    return errors


def _key_message(exc: Exception) -> str:
    """Italian text for an asyncssh key import error (its message has no secret)."""
    text = str(exc).lower()
    if "bcrypt" in text:       # encrypted OpenSSH keys need the bcrypt package
        return ("Chiave privata cifrata in formato OpenSSH: serve il componente bcrypt "
                f"({SSHKEYS_HINT}), oppure togli la passphrase o usa il formato PEM")
    if "passphrase must be specified" in text:
        return "La chiave privata richiede la passphrase"
    if type(exc).__name__ == "KeyEncryptionError" or "decrypt" in text or \
            "incorrect passphrase" in text:
        return "Passphrase della chiave privata errata"
    return "Chiave privata non valida"


def _import_key(key: str, passphrase: str):
    asyncssh = _asyncssh()
    try:
        return asyncssh.import_private_key(key.strip(), passphrase or None)
    except (ValueError, TypeError) as e:
        raise UploadError(_key_message(e), False) from None


async def key_problem(dest: Destination) -> str:
    """The full private key check (slow for encrypted keys: run in a thread); "" = ok."""
    if not dest.key.strip():
        return ""
    try:
        await _to_thread(_import_key, dest.key, dest.passphrase)
    except UploadError as e:
        return e.reason
    return ""


def _check(dest: Destination) -> None:
    errors = validate(dest)
    if errors:
        raise UploadError(errors[0], temporary=False)


def _fit(name: str, reserve: int = 0) -> str:
    """``name`` shortened (the stem, keeping a short extension) so that it fits
    NAME_BYTES - ``reserve`` UTF-8 bytes."""
    limit = NAME_BYTES - reserve

    def size(text: str) -> int:           # lone surrogates must not raise
        return len(text.encode("utf-8", "surrogatepass"))

    if size(name) <= limit:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    if size(suffix) > 16:
        stem, suffix = name, ""
    while stem and size(stem + suffix) > limit:
        stem = stem[:-1]
    return (stem.rstrip(" .") or "file") + suffix


# --- shared copy logic ----------------------------------------------------------------

class _Progress:
    def __init__(self, total: int, callback: ProgressCallback | None) -> None:
        self.total = total
        self.callback = callback
        self.last = float("-inf")
        self.active = True

    def update(self, sent: int) -> None:
        now = time.monotonic()
        if self.active and self.callback and now - self.last >= PROGRESS_INTERVAL:
            self.last = now
            self.callback(sent, self.total)

    def finish(self) -> None:
        if self.active and self.callback:
            self.callback(self.total, self.total)
        self.active = False


def _candidates(name: str):
    yield name
    stem, suffix = Path(name).stem, Path(name).suffix
    for n in range(1, MAX_NAME_TRIES):
        yield f"{stem} ({n}){suffix}"


# (dest id, folder, name) → [lock, users]: same-name copies to one folder take turns
_name_locks: dict[tuple, list] = {}


@contextlib.asynccontextmanager
async def _name_lock(key: tuple):
    entry = _name_locks.setdefault(key, [asyncio.Lock(), 0])
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1
        if not entry[1]:
            _name_locks.pop(key, None)


class _Ops:
    """One connection to a destination; paths are lists of folder names + a name."""

    def __init__(self, dest: Destination) -> None:
        self.dest = dest
        self.phase = "connect"   # connect | tls | login | folder | write | rename
        self.trust = ""          # fingerprint the user just confirmed (test(trust=…))
        self.discover = False    # test(): find the fingerprint of an unverifiable server
        self.seen = ""           # fingerprint presented by the server
        self.untrusted = False   # refused because of its identity (new or changed)
        self.pinned = False
        self.alive = 0.0         # monotonic time of the last byte written (any thread)

    async def open(self) -> None: ...
    async def close(self) -> None: ...
    async def unstick(self) -> None:
        """After a stalled transfer was cancelled: break what still hangs, so that the
        cleanup can run."""
    async def makedirs(self, parts: list[str]) -> None: ...
    async def exists(self, parts: list[str], name: str) -> bool: ...
    async def put(self, src: Path | bytes, parts: list[str], name: str,
                  report: Callable[[int], None]) -> None: ...
    async def size(self, parts: list[str], name: str) -> int: ...
    async def rename(self, parts: list[str], old: str, new: str) -> None: ...
    async def remove(self, parts: list[str], name: str) -> None: ...

    def pin(self) -> None:
        """After a successful open: store the fingerprint the user confirmed."""

    def trust_message(self) -> str:
        return TRUST_CHANGED

    def display(self, parts: list[str], name: str) -> str:
        return "/".join([*parts, name])

    def error(self, exc: BaseException) -> UploadError:
        return _common_error(exc, self.phase)


def _common_error(exc: BaseException, phase: str) -> UploadError:
    if isinstance(exc, UploadError):
        return exc
    if isinstance(exc, ssl.SSLCertVerificationError):
        return UploadError(TLS_UNVERIFIED, False)
    if isinstance(exc, ssl.SSLError):
        return UploadError("errore nella connessione cifrata", False)
    if isinstance(exc, socket.gaierror):
        return UploadError("server non trovato", True)
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return UploadError("server non raggiungibile" if phase == "connect"
                           else "il server non risponde", True)
    if isinstance(exc, ConnectionRefusedError):
        return UploadError("server non raggiungibile", True)
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                        EOFError)):
        return UploadError("connessione interrotta", True)
    if isinstance(exc, PermissionError):
        return UploadError("accesso negato alla cartella", False)
    if isinstance(exc, OSError):
        if exc.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.ENETDOWN,
                         errno.EHOSTDOWN):
            return UploadError("server non raggiungibile", True)
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            return UploadError("spazio esaurito sulla destinazione", False)
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            return UploadError("accesso negato alla cartella", False)
        if exc.errno in (errno.ENOTDIR, errno.EISDIR, errno.ENAMETOOLONG, errno.ENOENT):
            return UploadError("percorso non valido sulla destinazione", False)
        return UploadError("errore di rete", True)
    return UploadError(f"errore imprevisto ({type(exc).__name__})", False)


async def _quietly(coro, timeout: float = CLEANUP_TIMEOUT * 2) -> None:
    try:
        async with asyncio.timeout(timeout):
            await coro
    except Exception as e:        # best effort: the real error is already on its way
        log.debug("pulizia non riuscita: %s", type(e).__name__)


def _dir_parts(dest: Destination, subdir: str) -> list[str]:
    # the local folder is a Path of its own; remote folders are made of their parts
    parts = [] if dest.kind == "local" else _path_parts(dest.path) or []
    parts += [_fit(safe_filename(p)) for p in _path_parts(subdir or "") or []]
    return parts


async def _rename_free(ops: _Ops, parts: list[str], temp: str, name: str) -> str:
    """Rename ``temp`` to the first free candidate (never over an existing file)."""
    for candidate in _candidates(name):
        if await ops.exists(parts, candidate):
            continue
        try:
            await ops.rename(parts, temp, candidate)
        except Exception:
            if await ops.exists(parts, candidate):     # taken in the meantime
                continue
            raise
        return candidate
    raise UploadError("troppi file con lo stesso nome sulla destinazione", False)


async def upload(local: Path, dest: Destination, subdir: str = "",
                 progress: ProgressCallback | None = None, *, name: str | None = None
                 ) -> str:
    """Copy ``local`` to ``dest`` (in ``path``/``subdir``) and return the final path.

    The local file is never touched. ``progress(sent, total)`` is called on the event
    loop at most ~4 times a second plus once at the end. Raises UploadError; cancelling
    the task stops the copy and removes the temporary remote file (best effort).
    """
    _check(dest)
    if dest.kind == "sftp" and not dest.host_key:
        raise UploadError(SFTP_UNCONFIRMED, False)
    local = Path(local)
    try:
        total = local.stat().st_size
    except OSError:
        raise UploadError(SOURCE_GONE, False) from None
    final_name = _fit(safe_filename(name or local.name), _NAME_RESERVE)
    parts = _dir_parts(dest, subdir)
    if dest.kind == "local":
        try:
            same = Path(dest.path).joinpath(*parts).resolve() == local.parent.resolve()
        except OSError:
            same = False
        if same and local.name == final_name:
            if progress:
                progress(total, total)
            return str(local)
    ops = _ops_for(dest)
    temp = final_name + TEMP_SUFFIX
    rep = _Progress(total, progress)
    written = renamed = False
    try:
        async with _name_lock((dest.id, tuple(parts), final_name.casefold())):
            try:
                await ops.open()
                ops.phase = "folder"
                await ops.makedirs(parts)
                ops.phase = "write"
                written = True
                await _put_watched(ops, local, parts, temp, rep)
                if await ops.size(parts, temp) != total:
                    raise UploadError("la copia sulla destinazione è incompleta", True)
                ops.phase = "rename"
                final = await _rename_free(ops, parts, temp, final_name)
                renamed = True
            except (Exception, asyncio.CancelledError) as e:
                rep.active = False
                # classified first: the cleanup may reconnect and change the phase
                err = None if isinstance(e, asyncio.CancelledError) else ops.error(e)
                if written and not renamed:
                    await _quietly(ops.remove(parts, temp))
                if err is None:
                    raise
                log.info("copia su %s non riuscita: %s (%s)", label(dest), err.reason,
                         type(e).__name__)
                raise err from None
    finally:
        await _quietly(ops.close())
    rep.finish()
    return ops.display(parts, final)


async def _put_watched(ops: _Ops, local: Path, parts: list[str], temp: str,
                       rep: _Progress) -> None:
    """``ops.put`` aborted (temporary UploadError) when no byte goes through for
    STALL_TIMEOUT: a server that stops answering mid-transfer."""
    last = [time.monotonic()]

    def report(sent: int) -> None:
        last[0] = time.monotonic()
        rep.update(sent)

    ops.alive = time.monotonic()
    task = asyncio.ensure_future(ops.put(local, parts, temp, report))
    try:
        while True:
            left = STALL_TIMEOUT - (time.monotonic() - max(last[0], ops.alive))
            if left <= 0:
                break
            done, _ = await asyncio.wait({task}, timeout=left)
            if done:
                return task.result()
    except asyncio.CancelledError:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        raise
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task
    log.info("copia su %s ferma da %.0f s: interrotta", label(ops.dest), STALL_TIMEOUT)
    await ops.unstick()
    raise UploadError(stalled_message(), True)


async def test(dest: Destination, trust: str = "") -> ProbeResult:
    """Connect, create the folder when missing, write and delete a small file.

    Never raises UploadError: the outcome is a ProbeResult. ``trust`` is a fingerprint
    the user confirmed after a ``needs_trust`` result; when the server presents it, it
    is pinned in ``dest`` (``pinned=True``: save the destination).
    """
    errors = validate(dest)
    if errors:
        return ProbeResult(False, errors[0])
    ops = _ops_for(dest)
    ops.trust = trust.strip()
    ops.discover = True
    parts = _dir_parts(dest, "")
    probe = f".xdccmule-prova-{secrets.token_hex(4)}"
    written = False
    try:
        try:
            await ops.open()
            ops.pin()
            ops.phase = "folder"
            await ops.makedirs(parts)
            ops.phase = "write"
            written = True
            await ops.put(b"xdccMule: prova di connessione\n", parts, probe, lambda n: None)
            await ops.remove(parts, probe)
            written = False
        except (Exception, asyncio.CancelledError) as e:
            err = None if isinstance(e, asyncio.CancelledError) else ops.error(e)
            if written:
                await _quietly(ops.remove(parts, probe))
            if err is None:
                raise
            log.info("prova di %s non riuscita: %s (%s)", label(dest), err.reason,
                     type(e).__name__)
            if ops.untrusted:
                return ProbeResult(False, ops.trust_message(), False, ops.seen, True,
                                   ops.pinned)
            return ProbeResult(False, err.reason, err.temporary, ops.seen, False,
                               ops.pinned)
    finally:
        await _quietly(ops.close())
    return ProbeResult(True, OK_MESSAGE, fingerprint=ops.seen, pinned=ops.pinned)


test.__test__ = False             # not a pytest test when imported by name


def _ops_for(dest: Destination) -> _Ops:
    return {"local": _LocalOps, "ftp": _FtpOps, "sftp": _SftpOps, "smb": _SmbOps}[
        dest.kind](dest)


# --- blocking backends in a thread ----------------------------------------------------

def _consume(task: asyncio.Future) -> None:
    if not task.cancelled():
        task.exception()


class _ThreadOps(_Ops):
    """Runs the blocking ``_x`` methods in a thread, one at a time (one connection).

    A cancelled operation is waited for (it stops at the next chunk); one that does not
    stop in CLEANUP_TIMEOUT marks the connection stuck: ``close`` then aborts it from
    outside the thread.
    """

    def __init__(self, dest: Destination) -> None:
        super().__init__(dest)
        self._stuck = False
        self._pending: asyncio.Future | None = None
        self._closed = False      # read by the threads: give up instead of connecting

    async def _run(self, fn, *args, cancel: threading.Event | None = None):
        if self._stuck:
            raise UploadError("connessione interrotta", True)
        task = asyncio.ensure_future(_to_thread(fn, *args))
        self._pending = task
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if cancel is not None:
                cancel.set()
            self._stuck = True                   # until the thread is really done
            done, _ = await asyncio.wait({task}, timeout=CLEANUP_TIMEOUT)
            if done:
                self._stuck = False
                _consume(task)
            else:
                task.add_done_callback(_consume)
            raise

    async def open(self) -> None:
        await self._run(self._open)

    async def close(self) -> None:
        self._closed = True
        if not self._stuck:
            await self._run(self._close)
            return
        await self._break()

    async def _break(self) -> None:
        aborting = _side_thread(self._abort)
        aborting.add_done_callback(_consume)
        waiting = {aborting} | ({self._pending} if self._pending else set())
        await asyncio.wait(waiting, timeout=CLEANUP_TIMEOUT)

    async def unstick(self) -> None:
        if not self._stuck:
            return
        await self._break()
        if self._pending is None or self._pending.done():
            self._stuck = False                  # the thread is free: cleanup can run

    async def makedirs(self, parts):
        await self._run(self._makedirs, parts)

    async def exists(self, parts, name):
        return await self._run(self._exists, parts, name)

    async def size(self, parts, name):
        return await self._run(self._size, parts, name)

    async def rename(self, parts, old, new):
        await self._run(self._rename, parts, old, new)

    async def remove(self, parts, name):
        await self._run(self._remove, parts, name)

    async def put(self, src, parts, name, report):
        loop = asyncio.get_running_loop()
        cancel = threading.Event()
        last = [float("-inf")]

        def chunk_done(sent: int) -> None:      # in the thread
            if cancel.is_set():
                raise _Cancelled()
            now = time.monotonic()
            self.alive = now                    # the stall watchdog: every write counts
            if now - last[0] >= PROGRESS_INTERVAL:
                last[0] = now
                loop.call_soon_threadsafe(report, sent)

        await self._run(self._put, src, parts, name, chunk_done, cancel=cancel)

    # the blocking side, implemented by each backend
    def _open(self) -> None: ...
    def _close(self) -> None: ...
    def _abort(self) -> None:
        """Break the connection from outside a stuck thread (must not block long)."""
    def _makedirs(self, parts: list[str]) -> None: ...
    def _exists(self, parts: list[str], name: str) -> bool: ...
    def _put(self, src, parts, name, chunk_done: Callable[[int], None]) -> None: ...
    def _size(self, parts: list[str], name: str) -> int: ...
    def _rename(self, parts: list[str], old: str, new: str) -> None: ...
    def _remove(self, parts: list[str], name: str) -> None: ...


def _source(src: Path | bytes):
    if isinstance(src, bytes):
        return io.BytesIO(src)
    try:
        return open(src, "rb")
    except FileNotFoundError:
        raise UploadError(SOURCE_GONE, False) from None


class _Pace:
    """Write size that keeps each write short: it starts at SLOW_CHUNK, doubles on a
    fast link (up to CHUNK) and drops to what the link moves in ``target`` seconds
    (STALL_TIMEOUT/60), so a slow link still shows progress well within STALL_TIMEOUT
    (and SMB's answer timeout) while a fast one is not slowed by tiny writes. A write
    grown on a fast link outlasts STALL_TIMEOUT only after a drop of more than ~60x
    (64 KiB at 64 KiB/s → under ~1 KiB/s) during that single write."""

    def __init__(self, ceiling: int | None = None) -> None:
        self.size = SLOW_CHUNK
        self.ceiling = ceiling        # None: CHUNK (SMB, local copies)

    @staticmethod
    def target() -> float:
        return STALL_TIMEOUT / 60

    def done(self, n: int, elapsed: float) -> None:
        top = self.ceiling or CHUNK
        fit = n * self.target() / elapsed if elapsed > 0 else top
        self.size = int(max(SLOW_CHUNK, min(top, self.size * 2, fit)))


def _copy_chunks(fin, write: Callable[[memoryview], Any], chunk_done) -> None:
    """Copy ``fin`` with ``write`` (it may write less than given: a raw SMB write),
    calling ``chunk_done(sent)`` after every write."""
    pace = _Pace()
    sent = 0
    while True:
        block = fin.read(pace.size)
        if not block:
            break
        view = memoryview(block)
        while view:
            start = time.monotonic()
            n = write(view)
            n = len(view) if n is None else n
            if n <= 0:
                raise OSError(errno.EIO, "scrittura non riuscita")
            view = view[n:]
            sent += n
            pace.done(n, time.monotonic() - start)
            chunk_done(sent)


_NO_HARD_LINKS = {errno.EPERM, errno.EXDEV, errno.EMLINK, errno.ENOSYS,
                  getattr(errno, "ENOTSUP", -1), getattr(errno, "EOPNOTSUPP", -1)}


class _LocalOps(_ThreadOps):
    def _dir(self, parts):
        return Path(self.dest.path).joinpath(*parts)

    def _makedirs(self, parts):
        self._dir(parts).mkdir(parents=True, exist_ok=True)

    def _exists(self, parts, name):
        return os.path.lexists(self._dir(parts) / name)

    def _put(self, src, parts, name, chunk_done):
        with _source(src) as fin, open(self._dir(parts) / name, "wb") as fout:
            _copy_chunks(fin, fout.write, chunk_done)

    def _size(self, parts, name):
        return (self._dir(parts) / name).stat().st_size

    def _rename(self, parts, old, new):
        src, dst = self._dir(parts) / old, self._dir(parts) / new
        try:
            os.link(src, dst)            # fails when dst exists: never overwrites
        except FileExistsError:
            raise
        except OSError as e:
            if e.errno not in _NO_HARD_LINKS:
                raise
            if os.path.lexists(dst):     # no hard links here: the name lock protects us
                raise FileExistsError(errno.EEXIST, "exists") from None
            os.rename(src, dst)
            return
        os.unlink(src)

    def _remove(self, parts, name):
        (self._dir(parts) / name).unlink(missing_ok=True)

    def display(self, parts, name):
        return str(self._dir(parts) / name)


def _ftps_context() -> ssl.SSLContext:
    """Normal certificate checks (a separate function so tests can trust their CA)."""
    return ssl.create_default_context()


def _pinned_context() -> ssl.SSLContext:
    """No chain check: the certificate is compared with the fingerprint instead."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def tls_fingerprint_of(der: bytes) -> str:
    digest = hashlib.sha256(der).hexdigest().upper()
    return "SHA256:" + ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def _cert_fp(sock: ssl.SSLSocket) -> str:
    der = sock.getpeercert(binary_form=True)
    return tls_fingerprint_of(der) if der else ""


class _FTP(ftplib.FTP):
    """Remembers the data connection: a stuck transfer is broken from outside."""

    data_conn = None

    def ntransfercmd(self, cmd, rest=None):
        conn, size = super().ntransfercmd(cmd, rest)
        self.data_conn = conn
        return conn, size


class _FTP_TLS(ftplib.FTP_TLS):
    """FTP_TLS that reuses the TLS session on data connections (vsftpd's
    require_ssl_reuse) and checks their certificate against the pinned fingerprint."""

    pin = ""
    data_conn = None

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        self.data_conn = conn
        if self._prot_p:
            try:
                conn = self.context.wrap_socket(
                    conn, server_hostname=self.host,
                    session=getattr(self.sock, "session", None))
                if self.pin and _cert_fp(conn) != self.pin:
                    raise UploadError(TLS_CHANGED, False)
            except BaseException:
                conn.close()
                raise
            self.data_conn = conn
        return conn, size


class _FtpOps(_ThreadOps):
    def __init__(self, dest: Destination) -> None:
        super().__init__(dest)
        self.ftp: ftplib.FTP | None = None
        self._connecting: ftplib.FTP | None = None
        self.home = ""
        self._dirty = False       # a transfer broke: the control channel is out of step
        self._stored: tuple[str, str, int] | None = None   # last STOR: path, reply, bytes

    def _pin_value(self) -> str:
        return self.trust or self.dest.tls_fingerprint

    def _probe_fingerprint(self, timeout: float) -> str:
        """The certificate of a server that normal checks refused (no login)."""
        ftp = _FTP_TLS(context=_pinned_context(), timeout=timeout)
        try:
            ftp.connect(self.dest.host.strip(), port_of(self.dest), timeout=timeout)
            ftp.auth()
            return _cert_fp(ftp.sock)
        except Exception:
            return ""
        finally:
            ftp.close()

    def _connect(self, timeout: float) -> ftplib.FTP:
        d = self.dest
        pin = self._pin_value() if d.ftps else ""
        if d.ftps:
            ftp = _FTP_TLS(context=_pinned_context() if pin else _ftps_context(),
                           timeout=timeout)
            ftp.pin = pin
        else:
            ftp = _FTP(timeout=timeout)
        self._connecting = ftp
        try:
            self.phase = "connect"
            ftp.connect(d.host.strip(), port_of(d), timeout=timeout)
            if d.ftps:
                self.phase = "tls"
                try:
                    ftp.auth()
                except ssl.SSLCertVerificationError:
                    self.untrusted = True
                    if self.discover:
                        self.seen = self._probe_fingerprint(timeout)
                    raise
                self.seen = _cert_fp(ftp.sock)
                if pin and self.seen != pin:     # before sending the password
                    self.untrusted = True
                    raise UploadError(TLS_CHANGED, False)
            self.phase = "login"
            ftp.login(d.user or "anonymous", d.password or ("" if d.user else "anonymous@"))
            if d.ftps:
                self.phase = "tls"
                ftp.prot_p()
            self.phase = "folder"
            ftp.set_pasv(True)
            ftp.voidcmd("TYPE I")
            self.home = ftp.pwd()
        except BaseException:
            ftp.close()
            raise
        finally:
            self._connecting = None
        if self._closed:                         # given up while connecting
            ftp.close()
            raise _Cancelled()
        return ftp

    def _open(self):
        self.ftp = self._connect(TIMEOUT)

    def pin(self):
        d = self.dest
        if d.ftps and self.trust and self.seen == self.trust and \
                d.tls_fingerprint != self.trust:
            d.tls_fingerprint = self.trust
            self.pinned = True

    def trust_message(self):
        if self.dest.tls_fingerprint or (self.trust and self.seen != self.trust):
            return TRUST_CHANGED
        return TRUST_NEW_TLS

    def _close(self):
        ftp, self.ftp = self.ftp, None
        if ftp is None:
            return
        try:
            if not self._dirty:
                ftp.quit()
        except Exception:
            pass
        finally:
            ftp.close()

    def _abort(self):
        for ftp in (self.ftp, self._connecting):
            for sock in (getattr(ftp, "data_conn", None), getattr(ftp, "sock", None)):
                if sock is None:
                    continue
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _path(self, parts, name=None):
        absolute = self.dest.path.strip().startswith(("/", "\\"))
        items = [*parts, name] if name is not None else list(parts)
        return ("/" if absolute else "") + "/".join(items)

    def _list_path(self, parts):
        path = self._path(parts)
        if not path:
            return "."
        return path if path.startswith("/") else "./" + path   # never read as an option

    def _is_dir(self, path):
        try:
            self.ftp.cwd(path)
        except ftplib.error_perm:
            return False
        self.ftp.cwd(self.home)
        return True

    def _makedirs(self, parts):
        for i in range(1, len(parts) + 1):
            path = self._path(parts[:i])
            try:
                self.ftp.mkd(path)
            except ftplib.error_perm:
                if not self._is_dir(path):
                    raise

    def _exists(self, parts, name):
        try:
            self.ftp.size(self._path(parts, name))
            return True
        except ftplib.error_perm:
            pass                    # missing, a folder, or no SIZE: ask the listing
        try:
            names = self.ftp.nlst(self._list_path(parts))
        except (ftplib.error_perm, ftplib.error_temp):
            return False
        return name in {n.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] for n in names}

    def _put(self, src, parts, name, chunk_done):
        sent = 0

        def callback(block: bytes) -> None:
            nonlocal sent
            sent += len(block)
            chunk_done(sent)

        path = self._path(parts, name)
        self._stored = None
        with _source(src) as fin:
            self._dirty = True
            # small blocks: a slow link still reports progress (TCP streams them anyway)
            reply = self.ftp.storbinary(f"STOR {path}", fin, SLOW_CHUNK, callback)
            self._dirty = False
        self._stored = (path, reply or "", sent)

    def _size(self, parts, name):
        """SIZE, else MLST, else the listing; a server with none of them: the bytes
        sent, but only when the transfer ended with 226 (complete)."""
        path = self._path(parts, name)
        size = None
        with contextlib.suppress(ftplib.error_perm, ftplib.error_reply, ValueError):
            size = self.ftp.size(path)
        if size is None:
            size = self._mlst_size(path)
        if size is None:
            size = self._list_size(parts, name)
        if size is not None:
            return size
        stored = self._stored
        if stored and stored[0] == path and stored[1].startswith("226"):
            return stored[2]
        raise UploadError(FTP_NO_SIZE, False)

    def _mlst_size(self, path):
        try:
            reply = self.ftp.sendcmd(f"MLST {path}")
        except (ftplib.error_perm, ftplib.error_temp, ftplib.error_reply):
            return None
        found = re.search(r"(?i)(?:^|[\s;])size=(\d+)", reply)
        return int(found.group(1)) if found else None

    def _list_size(self, parts, name):
        lines: list[str] = []
        try:
            self.ftp.retrlines(f"LIST {self._list_path(parts)}", lines.append)
        except (ftplib.error_perm, ftplib.error_temp, ftplib.error_reply):
            return None
        for line in lines:
            unix = line.split(None, 8)            # -rw-r--r-- 1 u g SIZE Mon DD HH:MM name
            if len(unix) == 9 and unix[0][:1] == "-" and unix[4].isdigit() and \
                    unix[8] == name:
                return int(unix[4])
            dos = line.split(None, 3)             # 11-22-26  10:00AM  SIZE name
            if len(dos) == 4 and dos[2].isdigit() and dos[3] == name:
                return int(dos[2])
        return None

    def _rename(self, parts, old, new):
        self.ftp.rename(self._path(parts, old), self._path(parts, new))

    def _remove(self, parts, name):
        if self._dirty:             # the transfer broke: a fresh connection to clean up
            self._close()
            self._dirty = False
            phase = self.phase
            self.ftp = self._connect(CLEANUP_TIMEOUT)
            self.phase = phase
        self.ftp.delete(self._path(parts, name))

    def display(self, parts, name):
        return self._path(parts, name)

    def error(self, exc):
        if isinstance(exc, ftplib.error_perm):
            code = str(exc)[:3]
            if code == "530" or self.phase == "login":
                return UploadError("credenziali non valide", False)
            if self.phase == "tls":
                return UploadError("il server non supporta FTPS", False)
            if code == "552":
                return UploadError("spazio esaurito sulla destinazione", False)
            return UploadError("accesso negato alla cartella", False)
        if isinstance(exc, ftplib.error_temp):
            code = str(exc)[:3]
            if code == "452":
                return UploadError("spazio esaurito sulla destinazione", False)
            if code in ("421", "425", "426"):
                return UploadError("connessione interrotta", True)
            return UploadError("il server è occupato, riprovo più tardi", True)
        if isinstance(exc, (ftplib.error_reply, ftplib.error_proto)):
            return UploadError("risposta inattesa dal server", True)
        return _common_error(exc, self.phase)


def _smb_env() -> None:
    """Every SMB answer within TIMEOUT (smbprotocol waits 600 s by default; read when
    a connection is created)."""
    os.environ.setdefault("SMB_EXPERIMENTAL_TRANSPORT_RECEIVE_TIMEOUT", str(int(TIMEOUT)))


def _smbclient():
    _smb_env()
    try:
        import smbclient
    except ImportError:
        raise UploadError("SMB non disponibile: manca il componente smbprotocol",
                          False) from None
    return smbclient


class _SmbOps(_ThreadOps):
    def __init__(self, dest: Destination) -> None:
        super().__init__(dest)
        self.cache: dict = {}
        self.smb = None

    def _kw(self) -> dict:
        d = self.dest
        user = f"{d.domain.strip()}\\{d.user.strip()}" if d.domain.strip() else d.user.strip()
        return {"username": user, "password": d.password, "port": port_of(d),
                "connection_cache": self.cache}

    def _path(self, parts, name=None):
        items = [*parts, name] if name is not None else list(parts)
        return "\\".join([f"\\\\{self.dest.host.strip()}", self.dest.share.strip(), *items])

    def _open(self):
        _smb_env()
        self.smb = _smbclient()
        self.smb.register_session(self.dest.host.strip(), connection_timeout=TIMEOUT,
                                  **self._kw())
        if self._closed:                          # given up while connecting
            self._close()
            raise _Cancelled()
        self.phase = "folder"
        self.smb.stat(self._path([]), **self._kw())     # the share is there and readable

    def _close(self):
        if self.smb is not None:
            self.smb.reset_connection_cache(fail_on_error=False, connection_cache=self.cache)

    def _abort(self):
        """A send stuck in smbprotocol holds the transport's _sock_lock, which the
        reset (disconnect) needs too: shutting the raw socket down first makes that
        send fail at once. Without the attribute (another smbprotocol): reset only."""
        for conn in list(self.cache.values()):
            sock = getattr(getattr(conn, "transport", None), "_sock", None)
            shutdown = getattr(sock, "shutdown", None)
            if shutdown is None:
                continue
            try:
                shutdown(socket.SHUT_RDWR)
            except Exception:                     # already closed, or not a socket
                pass
        self._close()

    def _makedirs(self, parts):
        if parts:
            self.smb.makedirs(self._path(parts), exist_ok=True, **self._kw())

    def _exists(self, parts, name):
        try:
            self.smb.stat(self._path(parts, name), **self._kw())
        except OSError as e:
            if e.errno == errno.ENOENT:
                return False
            raise
        return True

    def _put(self, src, parts, name, chunk_done):
        # unbuffered: each write is one SMB request (smbclient buffers 64 KiB otherwise)
        with _source(src) as fin, self.smb.open_file(self._path(parts, name), mode="wb",
                                                     buffering=0, **self._kw()) as fout:
            _copy_chunks(fin, fout.write, chunk_done)

    def _size(self, parts, name):
        return self.smb.stat(self._path(parts, name), **self._kw()).st_size

    def _rename(self, parts, old, new):
        self.smb.rename(self._path(parts, old), self._path(parts, new), **self._kw())

    def _remove(self, parts, name):
        self.smb.remove(self._path(parts, name), **self._kw())

    def display(self, parts, name):
        return self._path(parts, name)

    def error(self, exc):
        if isinstance(exc, UploadError):
            return exc
        try:
            from smbprotocol import exceptions as smbx
            from smbprotocol.header import NtStatus
        except ImportError:                       # pragma: no cover
            return _common_error(exc, self.phase)

        def codes(*names: str) -> set:
            return {getattr(NtStatus, n) for n in names if hasattr(NtStatus, n)}

        status = getattr(exc, "ntstatus", None)
        if status is None and isinstance(exc, smbx.SMBResponseException):
            try:
                status = exc.status
            except Exception:
                status = None
        if isinstance(exc, smbx.SMBAuthenticationError) or status in codes(
                "STATUS_LOGON_FAILURE", "STATUS_PASSWORD_EXPIRED", "STATUS_WRONG_PASSWORD",
                "STATUS_ACCOUNT_DISABLED", "STATUS_ACCOUNT_LOCKED_OUT") or \
                type(exc).__module__.startswith("spnego"):
            return UploadError("credenziali non valide", False)
        if status in codes("STATUS_BAD_NETWORK_NAME"):
            return UploadError("condivisione SMB non trovata", False)
        if status in codes("STATUS_ACCESS_DENIED", "STATUS_PRIVILEGE_NOT_HELD",
                           "STATUS_MEDIA_WRITE_PROTECTED"):
            return UploadError("accesso negato alla cartella", False)
        if status in codes("STATUS_DISK_FULL"):
            return UploadError("spazio esaurito sulla destinazione", False)
        if status in codes("STATUS_OBJECT_PATH_NOT_FOUND", "STATUS_OBJECT_NAME_INVALID",
                           "STATUS_NOT_A_DIRECTORY"):
            return UploadError("percorso non valido sulla destinazione", False)
        if isinstance(exc, smbx.SMBConnectionClosed):
            return UploadError("connessione interrotta", True)
        if isinstance(exc, ValueError) and "Failed to connect" in str(exc):
            return UploadError("server non raggiungibile", True)
        if isinstance(exc, smbx.SMBOSError) and exc.errno == 0:
            return UploadError("operazione rifiutata dal server", False)
        if isinstance(exc, smbx.SMBException) and not isinstance(exc, OSError):
            return UploadError("errore del server SMB", True)
        return _common_error(exc, self.phase)


# --- SFTP (asyncssh, native asyncio) --------------------------------------------------

def _asyncssh():
    try:
        import asyncssh
    except ImportError:
        raise UploadError("SFTP non disponibile su questo sistema", False) from None
    return asyncssh


def _plain_host_key_algs(asyncssh) -> list[str]:
    """Plain host keys only: a fingerprint can be pinned, an SSH certificate cannot
    (a server with both is reached with its plain key)."""
    from asyncssh.public_key import get_default_public_key_algs
    return [a.decode("ascii") for a in get_default_public_key_algs()]


def _certificates_only(text: str) -> bool:
    """A key exchange that failed because the server offers only SSH certificates as
    host keys (seen by us, or reported by an asyncssh server)."""
    if "compatible server host key" in text:
        return True
    return "host key" in text and "-cert-v01@openssh.com" in text.rsplit("received", 1)[-1]


class _SftpOps(_Ops):
    def __init__(self, dest: Destination) -> None:
        super().__init__(dest)
        self.conn = None
        self.sftp = None

    async def open(self):
        asyncssh = _asyncssh()
        d = self.dest
        keys = [await _to_thread(_import_key, d.key, d.passphrase)] \
            if d.key.strip() else None
        expected = self.trust or d.host_key
        ops = self

        class _Client(asyncssh.SSHClient):
            def validate_host_public_key(self, host, addr, port, key):
                ops.seen = key.get_fingerprint("sha256")
                if expected and ops.seen == expected:
                    return True
                ops.untrusted = True      # refused before any password or key is sent
                return False

        self.phase = "connect"
        async with asyncio.timeout(TIMEOUT):
            self.conn, _ = await asyncssh.create_connection(
                _Client, d.host.strip(), port_of(d), username=d.user.strip(),
                password=d.password or None, client_keys=keys, known_hosts=([], [], []),
                server_host_key_algs=_plain_host_key_algs(asyncssh), config=None, agent_path=None,
                connect_timeout=TIMEOUT, login_timeout=TIMEOUT, keepalive_interval=15)
            self.sftp = await self.conn.start_sftp_client()

    def pin(self):
        d = self.dest
        if self.trust and self.seen == self.trust and d.host_key != self.trust:
            d.host_key = self.trust
            self.pinned = True
            log.info("SFTP %s: impronta del server confermata (%s)", label(d), d.host_key)

    def trust_message(self):
        if self.dest.host_key or self.trust:
            return TRUST_CHANGED
        return TRUST_NEW_SFTP

    async def close(self):
        if self.sftp is not None:
            self.sftp.exit()
        if self.conn is not None:
            self.conn.close()
            await self.conn.wait_closed()

    def _path(self, parts, name=None):
        absolute = self.dest.path.strip().startswith(("/", "\\"))
        items = [*parts, name] if name is not None else list(parts)
        return ("/" if absolute else "") + "/".join(items) or "."

    async def makedirs(self, parts):
        if parts:
            async with asyncio.timeout(TIMEOUT):
                await self.sftp.makedirs(self._path(parts), exist_ok=True)

    async def exists(self, parts, name):
        async with asyncio.timeout(TIMEOUT):
            return await self.sftp.exists(self._path(parts, name))

    async def put(self, src, parts, name, report):
        fin = await _to_thread(_source, src)
        try:
            async with asyncio.timeout(TIMEOUT):
                remote = await self.sftp.open(self._path(parts, name), "wb")
            try:
                pace = _Pace(SFTP_CHUNK)
                sent = 0
                while True:
                    block = await _to_thread(fin.read, pace.size)
                    if not block:
                        break
                    start = time.monotonic()
                    async with asyncio.timeout(TIMEOUT):
                        await remote.write(block, sent)
                    sent += len(block)
                    self.alive = time.monotonic()
                    pace.done(len(block), self.alive - start)
                    report(sent)
            finally:
                await _quietly(remote.close())
        finally:
            fin.close()

    async def size(self, parts, name):
        async with asyncio.timeout(TIMEOUT):
            return (await self.sftp.stat(self._path(parts, name))).size

    async def rename(self, parts, old, new):
        async with asyncio.timeout(TIMEOUT):
            await self.sftp.rename(self._path(parts, old), self._path(parts, new))

    async def remove(self, parts, name):
        async with asyncio.timeout(TIMEOUT):
            await self.sftp.remove(self._path(parts, name))

    def display(self, parts, name):
        return self._path(parts, name)

    def error(self, exc):
        if isinstance(exc, UploadError):
            return exc
        try:
            import asyncssh
        except ImportError:                       # pragma: no cover
            return _common_error(exc, self.phase)
        if isinstance(exc, asyncssh.KeyExchangeFailed) and _certificates_only(str(exc)):
            return UploadError(SFTP_CERT_ONLY, False)
        if self.untrusted or isinstance(exc, asyncssh.HostKeyNotVerifiable):
            changed = self.dest.host_key or self.trust
            return UploadError(SFTP_CHANGED if changed else SFTP_UNCONFIRMED, False)
        if isinstance(exc, asyncssh.PermissionDenied):
            return UploadError("credenziali non valide", False)
        if isinstance(exc, (asyncssh.SFTPPermissionDenied, asyncssh.SFTPWriteProtect)):
            return UploadError("accesso negato alla cartella", False)
        if isinstance(exc, (asyncssh.SFTPNoSpaceOnFilesystem, asyncssh.SFTPQuotaExceeded)):
            return UploadError("spazio esaurito sulla destinazione", False)
        if isinstance(exc, (asyncssh.SFTPNoSuchFile, asyncssh.SFTPNoSuchPath,
                            asyncssh.SFTPNotADirectory, asyncssh.SFTPFileIsADirectory,
                            asyncssh.SFTPInvalidFilename)):
            return UploadError("percorso non valido sulla destinazione", False)
        if isinstance(exc, (asyncssh.ConnectionLost, asyncssh.SFTPConnectionLost,
                            asyncssh.SFTPNoConnection, asyncssh.SFTPEOFError)):
            return UploadError("connessione interrotta", True)
        if isinstance(exc, asyncssh.SFTPFailure):
            return UploadError("operazione rifiutata dal server", False)
        if isinstance(exc, asyncssh.DisconnectError):
            return UploadError("connessione interrotta", True)
        return _common_error(exc, self.phase)
