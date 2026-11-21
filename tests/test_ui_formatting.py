import pytest

from xdccmule.ui.formatting import format_size


@pytest.mark.parametrize("n,text", [
    (0, "0 B"), (512, "512 B"), (1536, "1,5 KB"), (309 * 1024**2, "309 MB"),
    (int(2.3 * 1024**3), "2,3 GB"), (999_999, "977 KB"), (1023, "1023 B"),
    (1024, "1,0 KB"), (1024**2 - 1, "1,0 MB"), (10 * 1024, "10 KB"),
])
def test_format_size(n, text):
    assert format_size(n) == text


def test_format_size_never_shows_1000_units():
    for n in (1000 * 1024 - 1, 1000 * 1024, 1000 * 1024**2 - 1):
        assert not format_size(n).startswith("1000")
