from xdccmule.core.archive import (
    BUNDLED_DB,
    ArchiveStore,
    parse_database_db,
    read_text_tolerant,
)

SAMPLE = """[Irc-Files]
0=Irc-Files*irc.irc-files.org*http://xdccmule.org
1=#Serie-TV*http://www.serie-tv.cartaplayfan.org/scripts.php*1 Serie Tv*public
2=#Film*http://www.irc-files.cartaplayfan.org/listafilm/scripts.php*1 Mix*public
[OpenJoke]
0=OpenJoke*irc.OpenJoke.biz*http://OpenJoke.org/
1=#INTERSECT*http://www.giocopazzo.it/lista/*1 Mix*restricted
"""


def test_parse_networks_and_channels():
    nets = parse_database_db(SAMPLE)
    assert [n.name for n in nets] == ["Irc-Files", "OpenJoke"]
    assert nets[0].server == "irc.irc-files.org" and nets[0].port == 6667 and nets[0].ssl is False
    ch = nets[0].channels[0]
    assert (ch.name, ch.category, ch.restricted) == ("#Serie-TV", "Serie Tv", False)
    assert nets[1].channels[0].restricted is True


def test_parse_skips_malformed_lines():
    nets = parse_database_db("[X]\n0=X*irc.x.org*\nrubbish\n1=#a\n2=#b*http://b/s.php*1 Mix*public\n")
    assert [c.name for c in nets[0].channels] == ["#b"]


def test_bundled_database_parses():
    nets = parse_database_db(read_text_tolerant(BUNDLED_DB.read_bytes()))
    assert len(nets) == 12 and sum(len(n.channels) for n in nets) == 53


def test_store_roundtrip_and_first_load(tmp_path):
    store = ArchiveStore(tmp_path / "archive.json")
    nets = store.load()
    assert (tmp_path / "archive.json").exists() and nets
    nets[0].channels[0].enabled = False
    store.save(nets)
    assert ArchiveStore(tmp_path / "archive.json").load()[0].channels[0].enabled is False


def test_import_db_merges_without_duplicates(tmp_path):
    store = ArchiveStore(tmp_path / "a.json")
    store.save(parse_database_db(SAMPLE))
    added = store.import_db(SAMPLE + "3=#Nuovo*http://n/s.php*1 Mix*public\n")
    assert added == 1
    assert sum(len(n.channels) for n in store.load()) == 4
