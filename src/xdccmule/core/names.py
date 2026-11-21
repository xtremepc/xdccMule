"""File name comparison shared by the download queue and the source search (no Qt)."""
from __future__ import annotations

import re

from xdccmule.core.irc.protocol import safe_filename

SEPARATORS = re.compile(r"[\s._\-]+")


def norm_name(name: str) -> str:
    """Compare file names loosely: lists truncate and swap spaces, dots, _ and -."""
    return SEPARATORS.sub(" ", safe_filename(name).casefold()).strip()
