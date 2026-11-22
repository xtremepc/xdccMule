"""Exclusive, non-blocking lock on a data folder (``engine.lock``).

Two engines on the same folder (the Mac app and the web service, or two services) would
overwrite each other's queue, archive and settings. The lock is held by the open file:
the operating system drops it when the process ends, even after a crash.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import IO

LOCK_NAME = "engine.lock"


class DataDirLocked(RuntimeError):
    """Another xdccMule holds the folder; the message is ready for the user."""

    def __init__(self, data_dir: Path) -> None:
        super().__init__(
            f"Un altro xdccMule sta usando questa cartella dati: {data_dir}. "
            "Chiudilo prima di avviarne un altro, oppure usa un'altra cartella dati.")
        self.data_dir = data_dir


def _try_lock(fh: IO) -> bool:
    if os.name == "nt":
        import msvcrt
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fh: IO) -> None:
    if os.name == "nt":
        import msvcrt
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class DataDirLock:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / LOCK_NAME
        self._fh: IO | None = None

    @property
    def held(self) -> bool:
        return self._fh is not None

    def acquire(self) -> None:
        """Take the lock or raise DataDirLocked; taking it twice is harmless."""
        if self._fh is not None:
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+")
        if not _try_lock(fh):
            fh.close()
            raise DataDirLocked(self.data_dir)
        self._fh = fh

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            _unlock(fh)
        except OSError:
            pass
        finally:
            fh.close()
