"""Human-readable sizes, shared by the results table and the download queue."""
from __future__ import annotations

_UNITS = ("KB", "MB", "GB", "TB")


def format_size(n: int | float) -> str:
    """Base 1024, decimal comma; one decimal below 10, none from 10 up."""
    if n < 1024:
        return f"{int(max(n, 0))} B"
    value = float(n)
    unit = 0
    value /= 1024
    while (round(value, 1) >= 1000 or round(value) >= 1000) and unit < len(_UNITS) - 1:
        value /= 1024
        unit += 1
    if round(value, 1) < 10:
        return f"{value:.1f}".replace(".", ",") + f" {_UNITS[unit]}"
    return f"{round(value)} {_UNITS[unit]}"
