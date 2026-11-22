"""File kind from the file name, for the icons of results and queue."""
from __future__ import annotations

import re

_EXT = {
    "video": "mkv avi mp4 m4v mov wmv mpg mpeg ts",
    "audio": "mp3 flac aac ogg m4a wav",
    "archive": "rar zip 7z tar gz tgz bz2 xz",
    "document": "pdf epub mobi azw3 cbr cbz doc docx txt srt",
    "program": "exe dmg apk iso pkg msi",
}
_KIND = {ext: kind for kind, exts in _EXT.items() for ext in exts.split()}
_VOLUME = re.compile(r"\.(r\d{2,3}|part\d+\.rar)$", re.IGNORECASE)


def file_kind(filename: str) -> str:
    """video | audio | archive | document | program | other."""
    name = filename.strip().lower()
    if _VOLUME.search(name):
        return "archive"
    _, dot, ext = name.rpartition(".")
    return _KIND.get(ext, "other") if dot else "other"
