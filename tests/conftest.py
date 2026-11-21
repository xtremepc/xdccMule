import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from fakes import FakeIrcServer


@pytest.fixture
async def fake_server():
    server = FakeIrcServer()
    await server.start()
    yield server
    await server.wait_stopped()
