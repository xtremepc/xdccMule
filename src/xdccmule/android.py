"""Python side of the Android app: engine + web server on a thread of their own.

The app's foreground service (Kotlin, through Chaquopy) creates a ``Servizio``, calls
``avvia()`` from a thread that is not the main one, gives the WebView the returned port and
key (as the session cookie), reads ``stato()`` for the notification and calls ``ferma()``
on Esci or when Android stops the service. No Qt here.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Callable

from xdccmule.core import formatting as fmt
from xdccmule.core.downloads import State
from xdccmule.core.engine import Engine
from xdccmule.web.serialize import status_to_dict
from xdccmule.web.server import serve

log = logging.getLogger(__name__)

HOST = "127.0.0.1"                  # never reachable from other devices
_IDLE = {"attivi": 0, "in_coda": 0, "velocita": status_to_dict(0, 0, 0, 0, None)["speed_text"]}


def _scrivibile(cartella: Path) -> bool:
    """Create the folder and try a file in it."""
    try:
        cartella.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=cartella, prefix=".xdccmule-prova-"):
            pass
    except OSError as e:
        log.warning("cartella dei download non scrivibile: %s (%s)", cartella, e)
        return False
    return True


def _stato_di(engine: Engine) -> dict:
    items = engine.manager.items()
    speed = sum(i.speed for i in items if i.state == State.DOWNLOADING)
    return {"attivi": sum(i.state in fmt.ACTIVE for i in items),
            "in_coda": sum(i.state == State.WAITING for i in items),
            "velocita": status_to_dict(speed, 0, 0, 0, None)["speed_text"]}


class Servizio:
    def __init__(self, data_dir: str, download_dir: str,
                 on_file_done: Callable[[str], None] | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.download_dir = Path(download_dir)
        self.on_file_done = on_file_done
        self.motore: Engine | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._fermare = threading.Event()
        self._chiave: str | None = None
        self._porta: int | None = None
        self._errore: str | None = None              # the engine stopped by itself after starting

    # ------------------------------------------------------------------ start
    def avvia(self, timeout: float = 30) -> dict:
        """Start engine and server; ``{"porta", "chiave"}`` or ``{"errore"}`` (Italian)."""
        if self._thread is not None and self._thread.is_alive():
            if self._porta is not None and self._chiave is not None:
                return {"porta": self._porta, "chiave": self._chiave}
            return {"errore": "xdccMule si sta ancora avviando o fermando: riprova fra poco."}
        problema = self._controlla_download()
        if problema is not None:
            return {"errore": problema}
        self._fermare.clear()
        self._loop = self._stop = None
        self._porta = None
        self._errore = None
        self._chiave = secrets.token_urlsafe(32)         # new at every start
        ready = threading.Event()
        result: dict = {}

        def on_ready(port: int) -> None:
            self._porta = port
            result.setdefault("porta", port)
            ready.set()

        def on_error(msg: str) -> None:
            if ready.is_set() and "porta" in result:    # it was running: tell stato()
                if not self._fermare.is_set():
                    self._errore = self._errore or msg
                return
            result.setdefault("errore", msg)
            ready.set()

        def run() -> None:
            try:
                asyncio.run(self._main(on_ready, on_error))
            except BaseException as e:               # never let the thread die silently
                log.exception("motore Android fermato da un errore")
                on_error(f"Avvio di xdccMule non riuscito: {e}")
            finally:
                if "porta" in result and not self._fermare.is_set() and self._errore is None:
                    self._errore = "xdccMule si è fermato da solo: riapri l'app per riavviarlo."
                self._porta = None
                ready.set()

        self._thread = threading.Thread(target=run, name="xdccmule-motore", daemon=True)
        self._thread.start()
        if not ready.wait(timeout):
            self.ferma(timeout=5)                       # do not hold the caller much longer
            return {"errore": f"xdccMule non si è avviato entro {timeout:g} secondi."}
        if "porta" in result and "errore" not in result:
            return {"porta": result["porta"], "chiave": self._chiave}
        self._thread.join(5)
        return {"errore": result.get("errore") or "Avvio di xdccMule non riuscito."}

    def _controlla_download(self) -> str | None:
        """Create the default downloads folder and try a file in it: Italian text when it fails."""
        if _scrivibile(self.download_dir):
            return None
        return (f"xdccMule non può scrivere nella cartella dei download "
                f"({self.download_dir}): i file scaricati non avrebbero dove andare. "
                "Controlla che la cartella Download del telefono sia accessibile e riprova.")

    @staticmethod
    def _controlla_scelta(engine: Engine, default: Path) -> None:
        """The folder chosen in Impostazioni, when it is not the default one.

        Not a reason to refuse the start: the engine has to run for the user to change it
        back, so the problem goes to the Log page of the app instead.
        """
        scelta = Path(engine.settings.download_dir)
        if scelta == default or _scrivibile(scelta):
            return
        engine.emit_log(f"Attenzione: xdccMule non può scrivere nella cartella dei download "
                        f"scelta ({scelta}): i download non andranno a buon fine. Cambiala in "
                        f"Impostazioni → Download (quella del telefono è {default}).")

    async def _main(self, on_ready, on_error) -> None:
        self._stop = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        if self._fermare.is_set():                     # ferma() came before the loop
            self._stop.set()
        try:
            engine = Engine(self.data_dir, self.download_dir)
        except Exception as e:
            log.exception("impossibile preparare il motore")
            on_error(f"Avvio di xdccMule non riuscito: {e}")
            return
        # only the app's key opens the page: the password is off for this instance (in
        # memory: the settings file is not rewritten for this)
        engine.settings.web_require_password = False
        self._controlla_scelta(engine, self.download_dir)
        engine.add_listener(self._on_event)
        self.motore = engine
        code = await serve(engine, HOST, 0, on_ready=on_ready, stop=self._stop,
                           app_key=self._chiave, on_error=on_error)
        if code != 0:
            on_error("Avvio di xdccMule non riuscito.")

    def _on_event(self, name: str, data: dict) -> None:
        if name != "item_done" or self.on_file_done is None:
            return
        path = data["item"].final_file
        if not path or not Path(path).is_file():       # copied to a network destination
            return
        try:
            self.on_file_done(path)
        except Exception:
            log.exception("avviso del file completato non riuscito: %s", path)

    # ------------------------------------------------------------------ stop
    def ferma(self, timeout: float = 60) -> bool:
        """Stop and wait: the queue is saved, the data folder unlocked.

        True when the engine is no longer running (stopped cleanly or never started), False
        when it is still stopping after ``timeout`` seconds or this is the engine's own thread.
        """
        self._fermare.set()
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None:
            try:
                loop.call_soon_threadsafe(stop.set)
            except RuntimeError:                        # the loop has already closed
                pass
        thread = self._thread
        if thread is None or not thread.is_alive():
            return True
        if thread is threading.current_thread():
            return False
        thread.join(timeout)
        if thread.is_alive():
            log.warning("il motore non si è fermato entro %g secondi", timeout)
            return False
        return True

    # ------------------------------------------------------------------ status
    def stato(self) -> dict:
        """``{"attivi", "in_coda", "velocita"}`` for the notification (any thread).

        With ``"errore"`` (Italian) too when the engine stopped by itself after starting.
        """
        if self._errore is not None:
            return {**_IDLE, "errore": self._errore}
        loop, engine = self._loop, self.motore
        if loop is None or engine is None or self._porta is None or loop.is_closed():
            return dict(_IDLE)
        if self._thread is threading.current_thread():
            return _stato_di(engine)

        async def read() -> dict:
            return _stato_di(engine)
        try:
            return asyncio.run_coroutine_threadsafe(read(), loop).result(5)
        except Exception:                               # stopping meanwhile
            return dict(_IDLE)
