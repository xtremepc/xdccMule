from xdccmule.__main__ import acquire_single_instance


def test_second_instance_is_refused_until_unlock(qtbot, tmp_path):
    first = acquire_single_instance(tmp_path / "data")
    assert first is not None
    assert acquire_single_instance(tmp_path / "data") is None
    first.unlock()
    again = acquire_single_instance(tmp_path / "data")
    assert again is not None
    again.unlock()
