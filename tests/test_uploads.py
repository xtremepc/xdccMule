"""Copy of finished downloads to a network destination (state UPLOADING)."""
import asyncio
import dataclasses
import json
from pathlib import Path

import pytest

from fakes import FakeXdccBot
from test_downloads import Env, pack_for, payload_of
from xdccmule.core import destinations, formatting
from xdccmule.core.destinations import Destination, UploadError, to_stored
from xdccmule.core.downloads import DownloadItem, State

NAS = "nas00001"


class FakeUpload:
    """Stands in for destinations.upload: records calls, follows a plan, can be held."""

    def __init__(self):
        self.calls: list[tuple[Path, str, str]] = []
        self.plan: list = []                    # "ok" or an exception, one per call
        self.gate: asyncio.Event | None = None  # set: the copies wait for it
        self.running = 0
        self.max_running = 0
        self.cancelled = 0
        self.started = asyncio.Event()
        self.names: list[str | None] = []

    async def __call__(self, local, dest, subdir="", progress=None, *, name=None):
        local = Path(local)
        self.calls.append((local, dest.id, subdir))
        if not local.is_file():
            raise UploadError(destinations.SOURCE_GONE, False)
        size = local.stat().st_size
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            if progress:
                progress(size // 2, size)
            self.started.set()
            if self.gate is not None:
                await self.gate.wait()
            action = self.plan.pop(0) if self.plan else "ok"
            if isinstance(action, Exception):
                raise action
            if progress:
                progress(size, size)
            self.names.append(name)
            return "ftp://nas/" + (f"{subdir}/" if subdir else "") + (name or local.name)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.running -= 1


def nas(**kw) -> dict:
    values = dict(id=NAS, name="NAS", kind="ftp", host="nas.lan", path="film", user="u",
                  password="segreta")
    values.update(kw)
    return to_stored(Destination(**values))


@pytest.fixture
async def env(fake_server, tmp_path):
    e = Env(fake_server, tmp_path)
    e.settings.destinations = [nas()]
    e.settings.default_destination = NAS
    yield e
    await e.close()


@pytest.fixture
def fake(monkeypatch):
    f = FakeUpload()
    monkeypatch.setattr(destinations, "upload", f)
    return f


async def poll(pred, timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not pred():
            await asyncio.sleep(0.01)


def sends(env) -> int:
    return sum("xdcc send" in line for line in env.server.received)


async def test_copy_after_download_then_done(env, fake):
    data = payload_of(50_000)
    FakeXdccBot(env.server, "Bot", payload=data, filename="film.mkv")
    done: list = []
    m = await env.manager(on_done=lambda it: done.append((it.state, it.remote_path)))
    fake.gate = asyncio.Event()
    item = m.add(pack_for("Bot", data, filename="film.mkv"))
    assert item.destination == NAS and item.destination_name == "NAS"
    await env.wait_state(item, State.UPLOADING)
    await asyncio.wait_for(fake.started.wait(), 3)
    assert formatting.state_text(item) == "copia su NAS 50%"
    assert item.state in formatting.ACTIVE
    assert (env.dl / "film.mkv").read_bytes() == data      # whole local file during the copy
    assert done == []                                       # on_done only after the copy
    fake.gate.set()
    await env.wait_state(item, State.DONE)
    assert done == [(State.DONE, "ftp://nas/film.mkv")]
    assert fake.calls == [(env.dl / "film.mkv", NAS, "")]
    assert not (env.dl / "film.mkv").exists()               # copied and verified: deleted
    assert item.final_file == "" and item.remote_path == "ftp://nas/film.mkv"
    assert item.upload_sent == item.upload_total == len(data)
    assert env.history[item.id][-3:] == [State.DOWNLOADING, State.UPLOADING, State.DONE]
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))["items"][0]
    assert saved["state"] == "completato" and saved["remote_path"] == "ftp://nas/film.mkv"


async def test_local_destination_does_not_copy(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_for("Bot", data), destination="locale")
    await env.wait_state(item, State.DONE)
    assert fake.calls == [] and State.UPLOADING not in env.history[item.id]
    assert (env.dl / "file.bin").read_bytes() == data


async def test_add_unknown_destination_is_refused(env, fake):
    m = await env.manager(start=False)
    with pytest.raises(ValueError, match="Destinazione sconosciuta"):
        m.add(pack_for("Bot", payload_of(10)), destination="nessuna")
    assert m.items() == []
    env.settings.default_destination = "sparita"           # default deleted meanwhile
    item = m.add(pack_for("Bot", payload_of(10)))
    assert item.destination == "locale"


async def test_keep_local(env, fake):
    env.settings.destinations = [nas(keep_local=True)]
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert (env.dl / "file.bin").read_bytes() == data
    assert item.final_file == str(env.dl / "file.bin") and item.remote_path


async def test_file_already_present_is_copied_and_kept(env, fake):
    data = payload_of(5_000)
    env.dl.mkdir(parents=True)
    (env.dl / "file.bin").write_bytes(data)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert len(fake.calls) == 1
    assert (env.dl / "file.bin").read_bytes() == data      # not ours: never deleted


async def test_category_recreated_as_remote_subfolder(env, fake):
    env.settings.category_subfolders = True
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(dataclasses.replace(pack_for("Bot", data), category="Serie Tv"))
    await env.wait_state(item, State.DONE)
    assert fake.calls == [(env.dl / "Serie Tv" / "file.bin", NAS, "Serie Tv")]
    assert item.remote_path == "ftp://nas/Serie Tv/file.bin"


async def test_permanent_error_no_retry_local_kept(env, fake):
    """Review Focus 1: wrong credentials → clear error, no automatic retry, file intact."""
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    done: list = []
    m = await env.manager(retry_delays=(0.01, 0.01), on_done=done.append)
    fake.plan = [UploadError("utente o password sbagliati", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error == "copia non riuscita su NAS: utente o password sbagliati"
    assert formatting.state_text(item) == "errore: " + item.error
    assert item.upload_failed and not item.upload_temporary
    await asyncio.sleep(0.2)
    assert len(fake.calls) == 1 and item.state == State.ERROR and done == []
    assert (env.dl / "file.bin").read_bytes() == data
    assert item.final_file == str(env.dl / "file.bin")


async def test_temporary_error_is_retried(env, fake):
    """Review Focus 2: server down mid-copy → temporary error, new attempt, then done."""
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager(retry_delays=(0.05, 0.05))
    fake.plan = [UploadError("connessione persa", True)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error.startswith("copia non riuscita su NAS: connessione persa · nuovo tentativo")
    assert (env.dl / "file.bin").read_bytes() == data
    await env.wait_state(item, State.DONE)
    assert len(fake.calls) == 2 and sends(env) == 1         # copied again, not downloaded
    assert not item.upload_failed


async def test_temporary_errors_give_up(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager(retry_delays=(0.01, 0.01))
    fake.plan = [UploadError("rete irraggiungibile", True)] * 3
    item = m.add(pack_for("Bot", data))
    await env.wait_for(lambda: len(fake.calls) == 3 and item.state == State.ERROR)
    await asyncio.sleep(0.1)
    assert len(fake.calls) == 3
    assert item.error == "copia non riuscita su NAS: rete irraggiungibile"
    assert item.upload_failed and item.upload_temporary


async def test_resume_retries_only_the_copy(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.plan = [UploadError("cartella non scrivibile", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    m.resume(item.id)
    assert item.state == State.UPLOADING
    await env.wait_state(item, State.DONE)
    assert sends(env) == 1 and len(fake.calls) == 2
    assert not (env.dl / "file.bin").exists()


async def test_add_again_retries_only_the_copy(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.plan = [UploadError("cartella non scrivibile", False)]
    pack = pack_for("Bot", data)
    item = m.add(pack)
    await env.wait_state(item, State.ERROR)
    assert m.add(pack) is item
    await env.wait_state(item, State.DONE)
    assert sends(env) == 1


async def test_deleted_destination(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager(retry_delays=(0.05,))
    fake.gate = asyncio.Event()
    fake.plan = [UploadError("connessione persa", True)]
    item = m.add(pack_for("Bot", data))
    await asyncio.wait_for(fake.started.wait(), 3)
    env.settings.destinations = []           # deleted while the item uses it
    env.settings.default_destination = "locale"
    fake.gate.set()
    await env.wait_for(lambda: item.state == State.ERROR and "non esiste" in item.error,
                       timeout=5)
    assert item.error == "la destinazione «NAS» non esiste più"
    assert item.upload_failed and not item.upload_temporary
    assert (env.dl / "file.bin").read_bytes() == data
    assert len(fake.calls) == 1


async def test_sftp_unconfirmed_is_a_permanent_error(env):
    env.settings.destinations = [nas(kind="sftp", port=22)]     # no host_key yet
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager(retry_delays=(0.01,))
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.error == f"copia non riuscita su NAS: {destinations.SFTP_UNCONFIRMED}"
    assert not item.upload_temporary
    assert (env.dl / "file.bin").exists()


async def test_stop_during_copy_then_resume(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.gate = asyncio.Event()
    item = m.add(pack_for("Bot", data))
    await asyncio.wait_for(fake.started.wait(), 3)
    m.stop(item.id)
    assert item.state == State.STOPPED
    await poll(lambda: fake.running == 0)
    assert fake.cancelled == 1
    assert (env.dl / "file.bin").read_bytes() == data
    assert formatting.state_text(item) == "fermato"
    fake.gate.set()
    m.resume(item.id)
    await env.wait_state(item, State.DONE)
    assert sends(env) == 1 and len(fake.calls) == 2


async def test_at_most_two_copies_and_downloads_go_on(env, fake):
    fake.gate = asyncio.Event()
    payloads = [payload_of(4_000, seed=i + 1) for i in range(4)]
    for i, bot in enumerate(("Uno", "Due", "Tre", "Quattro")):
        FakeXdccBot(env.server, bot, payload=payloads[i], filename=f"f{i}.bin")
    m = await env.manager()
    items = [m.add(pack_for(bot, payloads[i], filename=f"f{i}.bin"))
             for i, bot in enumerate(("Uno", "Due", "Tre"))]
    await env.wait_for(lambda: all(i.state == State.UPLOADING for i in items))
    await poll(lambda: len(fake.calls) == 2)
    await asyncio.sleep(0.1)
    assert len(fake.calls) == 2 and fake.max_running == 2
    assert formatting.state_text(items[2]) == "copia su NAS: in attesa"   # no free slot
    assert items[2].upload_waiting and not items[0].upload_waiting
    assert formatting.state_text(items[0]) == "copia su NAS 50%"
    fourth = m.add(pack_for("Quattro", payloads[3], filename="f3.bin"))
    await env.wait_state(fourth, State.UPLOADING)    # copies hold no download slot
    fake.gate.set()
    for it in items + [fourth]:
        await env.wait_state(it, State.DONE)
    assert fake.max_running == 2 and len(fake.calls) == 4


async def test_restart_during_copy_copies_again(env, fake):
    """Review Focus 5: restart during the copy → the copy starts again, no download."""
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m1 = await env.manager()
    fake.gate = asyncio.Event()
    item = m1.add(pack_for("Bot", data))
    await asyncio.wait_for(fake.started.wait(), 3)
    await m1.shutdown()
    assert fake.cancelled == 1
    saved = json.loads(env.queue_path.read_text(encoding="utf-8"))["items"][0]
    assert saved["state"] == "copia" and saved["upload_speed"] == 0
    await env.pools[0].close_all()

    fake.gate.set()
    m2 = await env.manager()
    [again] = m2.items()
    assert again.id == item.id and again.upload_sent in (0, len(data) // 2)
    await env.wait_state(again, State.DONE)
    assert sends(env) == 1 and len(fake.calls) == 2
    assert not (env.dl / "file.bin").exists()


async def test_restart_without_autostart_stops_the_copy(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m1 = await env.manager()
    fake.gate = asyncio.Event()
    m1.add(pack_for("Bot", data))
    await asyncio.wait_for(fake.started.wait(), 3)
    await m1.shutdown()
    await env.pools[0].close_all()
    env.settings.autostart_queue = False
    fake.gate.set()
    m2 = await env.manager()
    [item] = m2.items()
    assert item.state == State.STOPPED and item.final_file
    m2.resume(item.id)
    await env.wait_state(item, State.DONE)
    assert sends(env) == 1


@pytest.mark.parametrize("temporary", [True, False])
async def test_restart_after_copy_error(env, fake, temporary):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m1 = await env.manager(retry_delays=())
    fake.plan = [UploadError("rete", temporary)]
    item = m1.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    await m1.shutdown()
    await env.pools[0].close_all()
    m2 = await env.manager()
    [again] = m2.items()
    if temporary:
        await env.wait_state(again, State.DONE)
        assert len(fake.calls) == 2
    else:
        await asyncio.sleep(0.1)
        assert again.state == State.ERROR and again.upload_failed
        assert again.error == "copia non riuscita su NAS: rete" and len(fake.calls) == 1
    assert sends(env) == 1


@pytest.mark.parametrize("delete_local", [True, False])
async def test_remove_failed_copy(env, fake, delete_local):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.plan = [UploadError("accesso negato", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    m.remove(item.id, delete_local=delete_local)
    assert m.items() == []
    assert (env.dl / "file.bin").exists() is not delete_local


async def test_delete_partial_never_deletes_a_complete_file(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.plan = [UploadError("accesso negato", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    m.remove(item.id, delete_partial=True)
    await asyncio.sleep(0.05)
    assert (env.dl / "file.bin").read_bytes() == data      # the only complete copy


@pytest.mark.parametrize("flags", [dict(delete_partial=True), dict(delete_local=True),
                                   dict(delete_partial=True, delete_local=True)])
async def test_remove_never_deletes_a_file_found_there(env, fake, flags):
    data = payload_of(5_000)
    env.dl.mkdir(parents=True)
    (env.dl / "file.bin").write_bytes(data)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.plan = [UploadError("accesso negato", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert item.found_local
    m.remove(item.id, **flags)
    await asyncio.sleep(0.05)
    assert (env.dl / "file.bin").read_bytes() == data


async def test_resume_when_local_file_is_gone_downloads_again(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.plan = [UploadError("accesso negato", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    (env.dl / "file.bin").unlink()
    m.resume(item.id)
    assert item.state == State.WAITING and item.final_file == "" and not item.upload_failed
    await env.wait_state(item, State.DONE)
    assert sends(env) == 2 and len(fake.calls) == 2


async def test_stale_retry_note_dropped_on_load(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m1 = await env.manager(retry_delays=(30.0,))
    fake.plan = [UploadError("rete", True)]
    env.settings.autostart_queue = False
    item = m1.add(pack_for("Bot", data))
    await env.wait_state(item, State.ERROR)
    assert "nuovo tentativo" in item.error
    await m1.shutdown()
    await env.pools[0].close_all()
    m2 = await env.manager()
    [again] = m2.items()
    assert again.state == State.ERROR and again.error == "copia non riuscita su NAS: rete"


async def test_remote_gets_the_clean_pack_name(env, fake):
    env.settings.category_subfolders = True
    data = payload_of(5_000)
    (env.dl / "Film").mkdir(parents=True)
    (env.dl / "Film" / "file.bin").write_bytes(b"altro")    # the local move adds " (1)"
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    item = m.add(dataclasses.replace(pack_for("Bot", data), category="Film"))
    await env.wait_state(item, State.DONE)
    assert fake.calls[0][0] == env.dl / "Film" / "file (1).bin"
    assert fake.names == ["file.bin"] and item.remote_path == "ftp://nas/Film/file.bin"


async def test_remote_path_saved_before_local_file_goes(env, fake, monkeypatch):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    seen: list = []
    real = m._unlink

    def unlink(path):
        seen.append(json.loads(env.queue_path.read_text(encoding="utf-8"))["items"][0]["remote_path"])
        real(path)
    monkeypatch.setattr(m, "_unlink", unlink)
    item = m.add(pack_for("Bot", data))
    await env.wait_state(item, State.DONE)
    assert seen == ["ftp://nas/file.bin"]


async def test_remove_during_copy_deletes_after_cancel(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    fake.gate = asyncio.Event()
    item = m.add(pack_for("Bot", data))
    await asyncio.wait_for(fake.started.wait(), 3)
    m.remove(item.id, delete_local=True)
    async with asyncio.timeout(3):
        while (env.dl / "file.bin").exists():
            await asyncio.sleep(0.01)
    assert fake.cancelled == 1


async def test_old_or_damaged_upload_fields_load(env, fake):
    base = {"id": "abc", "state": "completato", "total": 10, "received": 10,
            "pack": dataclasses.asdict(pack_for("Bot", payload_of(10)))}
    env.queue_path.write_text(json.dumps({"version": 1, "items": [
        base,
        {**base, "id": "def", "destination": 5, "upload_sent": "x", "upload_failed": "si",
         "remote_path": None, "upload_speed": "veloce"},
    ]}), encoding="utf-8")
    m = await env.manager()
    old, bad = m.items()
    assert old.destination == "" and old.upload_failed is False
    assert bad.destination == "" and bad.upload_sent == 0 and bad.upload_failed is False
    assert bad.remote_path == "" and bad.upload_speed == 0


def test_formatting_during_copy():
    item = dataclasses.replace(
        DownloadItem(id="x", pack=pack_for("Bot", payload_of(10)), state=State.UPLOADING,
                     total=1000, received=1000),
        destination=NAS, destination_name="NAS", upload_sent=250, upload_total=1000,
        upload_speed=50.0, speed=999.0)
    assert formatting.state_text(item) == "copia su NAS 25%"
    assert formatting.speed_text(item) == formatting.format_speed(50.0)
    assert formatting.eta_seconds(item) == 15.0
    assert formatting.percent(item) == 100
    assert State.UPLOADING.value == "copia"


async def test_file_of_a_pending_copy_is_not_taken_as_already_downloaded(env, fake):
    """Another item's downloaded file, still to be copied (then deleted), is never
    adopted: the second download gets a file of its own."""
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Uno", payload=data, filename="film.mkv")
    FakeXdccBot(env.server, "Due", payload=data, filename="film.mkv")
    m = await env.manager()
    fake.gate = asyncio.Event()
    first = m.add(pack_for("Uno", data, filename="film.mkv"))
    await asyncio.wait_for(fake.started.wait(), 3)
    second = m.add(pack_for("Due", data, filename="film.mkv"), destination="locale")
    await env.wait_state(second, State.DONE)
    assert second.final_file == str(env.dl / "film (1).mkv")
    assert sends(env) == 2
    fake.gate.set()
    await env.wait_state(first, State.DONE)
    assert not (env.dl / "film.mkv").exists()                 # copied, then deleted
    assert (env.dl / "film (1).mkv").read_bytes() == data     # the second one's stays


async def test_deleted_destination_then_copy_elsewhere(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager()
    env.settings.destinations = []                       # deleted before the copy
    item = m.add(pack_for("Bot", data), destination=None)
    item.destination, item.destination_name = NAS, "NAS"
    await env.wait_for(lambda: item.state == State.ERROR and "non esiste" in item.error)
    m.resume(item.id)                                    # Riprova: still gone
    await env.wait_for(lambda: item.state == State.ERROR and "non esiste" in item.error)
    env.settings.destinations = [nas(id="altro001", name="Altro NAS")]
    with pytest.raises(ValueError, match="Destinazione sconosciuta"):
        m.set_destination(item.id, NAS)
    m.set_destination(item.id, "altro001")
    await env.wait_state(item, State.DONE)
    assert item.destination_name == "Altro NAS" and item.remote_path == "ftp://nas/file.bin"
    assert fake.calls[-1][1] == "altro001" and sends(env) == 1
    with pytest.raises(ValueError):
        m.set_destination(item.id, "altro001")           # done: nothing to change


async def _failed_copy(env, fake):
    data = payload_of(5_000)
    FakeXdccBot(env.server, "Bot", payload=data)
    m = await env.manager(retry_delays=(0.01,))
    fake.plan = [UploadError("connessione interrotta", True), UploadError("rifiutata", False)]
    item = m.add(pack_for("Bot", data))
    await env.wait_for(lambda: item.state == State.ERROR and "rifiutata" in item.error)
    return m, item


async def test_copy_to_local_ends_the_item_with_clean_copy_fields(env, fake):
    from xdccmule.core.settings import LOCAL_DESTINATION
    m, item = await _failed_copy(env, fake)
    item.upload_sent, item.upload_speed, item.remote_path = 2_500, 12.0, "ftp://vecchio"
    m.set_destination(item.id, LOCAL_DESTINATION)
    assert item.state == State.DONE and item.destination == LOCAL_DESTINATION
    assert (item.error, item.upload_failed, item.upload_temporary, item.upload_sent,
            item.upload_total, item.upload_speed, item.remote_path, item.upload_waiting) == \
        ("", False, False, 0, 0, 0, "", False)
    assert Path(item.final_file).is_file() and not item.found_local
    assert len(fake.calls) == 2 and sends(env) == 1


async def test_copy_to_local_with_the_file_gone_changes_nothing(env, fake):
    from xdccmule.core.settings import LOCAL_DESTINATION
    m, item = await _failed_copy(env, fake)
    Path(item.final_file).unlink()
    before = dataclasses.asdict(item)
    with pytest.raises(ValueError, match="il file scaricato non c'è più sul disco: riscaricalo"):
        m.set_destination(item.id, LOCAL_DESTINATION)
    assert dataclasses.asdict(item) == before and item.state == State.ERROR
    await asyncio.sleep(0.1)
    assert item.state == State.ERROR and sends(env) == 1 and len(fake.calls) == 2
