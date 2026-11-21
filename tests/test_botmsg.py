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
    ("hello", "info", None)])
def test_classify(text, kind, pos):
    e = classify_bot_message(text)
    assert (e.kind, e.position) == (kind, pos)
