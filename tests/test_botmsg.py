import pytest

from xdccmule.core.irc.botmsg import classify_bot_message


@pytest.mark.parametrize("text,kind,pos", [
    ("** All Slots Full, Added you to the main queue in position 3", "queued", 3),
    ("Sei in coda alla posizione 2", "queued", 2),
    ("** Invalid Pack Number, Try Again", "invalid_pack", None),
    ("Pacchetto non valido", "invalid_pack", None),
    ("** You already requested that pack", "already_queued", None),
    ("Hai già richiesto questo pack", "already_queued", None),
    ("** XDCC SEND denied, you must be on a known channel to request a pack", "denied", None),
    ("Accesso negato", "denied", None),
    ("\x0304** Sending you pack #29\x03", "info", None),
    ("\x02\x0304,01Added you to the queue in position 7\x0f", "queued", 7),
    ("hello", "info", None),
    # full queues: a refusal, not a place in the queue
    ("** All Slots Full, Main queue of size 20 is Full, Try Again Later", "denied", None),
    ("** Queue is full, try again later", "denied", None),
    ("Coda piena, riprova più tardi", "denied", None),
    # the bot dropped us from its queue
    ("** Removed you from the queue for pack 3 (\"film.mkv\")", "removed", None),
    ("** You have been queued for 60 minutes, giving up", "removed", None),
    ("Sei stato rimosso dalla coda", "removed", None),
    # real positions only
    ("** You are in queue position 4", "queued", 4),
    ("** Queued 2h3m for pack 5 (\"x.mkv\"), in position 2 of 9", "queued", 2),
    ("** Added you to the main queue for pack 1 (\"a.mkv\")", "queued", None),
    ("** Queue for pack 1 is long", "info", None),
    ("Total offered: 2GB, queued: 3", "info", None)])
def test_classify(text, kind, pos):
    e = classify_bot_message(text)
    assert (e.kind, e.position) == (kind, pos)
