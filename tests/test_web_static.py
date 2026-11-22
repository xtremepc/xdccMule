"""Web page: files served with the right types, CSP-safe markup, no external resources,
no HTML parsing of data in the scripts, the app's Italian texts; the hidden demo mode."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from xdccmule.core.downloads import State
from xdccmule.web import demo
from xdccmule.web.__main__ import default_data_dir, parse_args

STATIC = Path(__file__).resolve().parent.parent / "src" / "xdccmule" / "web" / "static"
ICONS = Path(__file__).resolve().parent.parent / "src" / "xdccmule" / "resources" / "icons"
JS = sorted(STATIC.glob("*.js"))
ALL = sorted(p for p in STATIC.iterdir() if p.suffix in (".html", ".js", ".css"))


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def all_text() -> str:
    return "\n".join(text(p) for p in ALL)


def test_static_files_exist():
    names = {p.name for p in ALL}
    assert {"index.html", "app.css", "app.js"} <= names
    assert len(JS) >= 2


async def test_page_and_assets_are_served_with_their_types(web):
    client = await web(require=False)
    r = await client.get("/")
    assert r.status == 200
    assert r.content_type == "text/html"
    page = await r.text()
    assert '<script type="module" src="/static/app.js"></script>' in page
    assert "Content-Security-Policy" in r.headers
    for path in JS:
        r = await client.get(f"/static/{path.name}")
        assert r.status == 200, path.name
        assert r.content_type in ("text/javascript", "application/javascript"), path.name
    r = await client.get("/static/app.css")
    assert r.status == 200 and r.content_type == "text/css"
    assert r.headers["Cache-Control"] == "no-cache"      # a new version is used at once
    r = await client.get("/icons/download.png")
    assert r.status == 200 and r.content_type == "image/png"
    assert (await client.get("/")).headers["Cache-Control"] == "no-cache"


async def test_log_lines_keep_their_time(web):
    client = await web(require=False)
    client.engine.emit_log("una riga")
    st = await (await client.get("/api/state")).json()
    assert st["log"][-1] == "una riga"
    assert re.fullmatch(r"\d\d:\d\d:\d\d", st["log_times"][-1])
    assert len(st["log_times"]) == len(st["log"])


async def test_page_is_public_but_api_is_not(web):
    client = await web(require=True, password="segreta1")
    assert (await client.get("/")).status == 200
    assert (await client.get("/static/app.js")).status == 200
    assert (await client.get("/api/state")).status == 401


def test_no_external_resources():
    for path in ALL:
        found = re.findall(r"""(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}""", text(path), re.IGNORECASE)
        assert not found, f"{path.name}: {found}"


def test_scripts_never_parse_html():
    banned = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\s*\(|new Function"
                        r"|createContextualFragment|DOMParser|srcdoc")
    for path in JS:
        assert not banned.search(text(path)), path.name


def test_markup_is_csp_compatible():
    page = text(STATIC / "index.html")
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", page, re.DOTALL | re.IGNORECASE):
        assert "src=" in m.group(1) and not m.group(2).strip(), "inline script"
    assert not re.search(r"<style\b", page, re.IGNORECASE)
    assert not re.search(r"""\sstyle\s*=""", page, re.IGNORECASE)
    assert not re.search(r"""\son[a-z]+\s*=""", page, re.IGNORECASE)
    assert "javascript:" not in all_text().lower()


def test_each_dialog_is_a_new_element():
    """A late `close` event of one dialog must not close the next (Rimuovi → conferma)."""
    assert "<dialog" not in text(STATIC / "index.html")
    app = text(STATIC / "app.js")
    assert 'const dlg = h("dialog"' in app and "dlg.remove()" in app


def test_on_attributes_are_refused():
    dom = text(STATIC / "dom.js")
    assert "attributo non consentito" in dom


def test_back_button_and_touch():
    app = text(STATIC / "app.js")
    css = text(STATIC / "app.css")
    assert "popstate" in app and "pushState" in app
    assert "overscroll-behavior: contain" in css
    assert "@media (pointer: coarse)" in css
    assert '"pointerdown"' in app


def test_links_from_data_are_checked():
    """site/list_url become links only through the http(s) check, opened without opener."""
    dom = text(STATIC / "dom.js")
    assert 'u.protocol === "http:" || u.protocol === "https:"' in dom
    assert 'rel: "noopener noreferrer"' in dom
    for path in JS:
        if path.name != "dom.js":
            assert "href" not in text(path), path.name


def test_modules_and_icons_exist():
    for path in JS:
        for name in re.findall(r"""from\s+["']\./([\w.-]+)["']""", text(path)):
            assert (STATIC / name).exists(), f"{path.name} imports {name}"
    for name in set(re.findall(r"/icons/([\w]+)(?:@2x)?\.png", all_text())):
        assert (ICONS / f"{name}.png").exists(), name
        assert (ICONS / f"{name}@2x.png").exists(), name


def test_responsive_and_themes():
    page = text(STATIC / "index.html")
    css = text(STATIC / "app.css")
    assert 'name="viewport"' in page and "viewport-fit=cover" in page
    assert "prefers-color-scheme: dark" in css
    assert "max-width: 899.98px" in css
    assert "env(safe-area-inset-bottom)" in css
    assert "min-height: 44px" in css
    assert "#3cb371" in css and "#3d7eff" in css          # the app's pieces colours


@pytest.mark.parametrize("phrase", [
    "Novità", "Cerca", "Download", "Archivio", "Registro", "Impostazioni", "Altro",
    "Riconnessione…", "Download completato: ", "Aggiunto alla coda: ",
    "Scrivi un titolo e premi Invio", "Ricerca in corso…", "Nessun risultato con questi filtri",
    "Ricerca interrotta", "Prova con meno parole o parole diverse.", "Filtra per nome file",
    "Disponibile da ", "gruppi", "Canale riservato: il bot potrebbe rifiutare la richiesta",
    "Seleziona un download per vederne le fonti", "Fonti scartate",
    "Ferma", "Riprendi", "Riprova", "Rimuovi ed elimina file parziale",
    "Caricamento novità…", "Novità non disponibili: ", "Aggiornate alle",
    "Aggiungi rete", "Aggiungi canale", "Importa DataBase.db…", "Verifica liste",
    "Disattiva quelle che non rispondono", "Verificate ", "Seleziona prima una rete.",
    "Copia", "Svuota",
    "Al termine", "Rete", "Aspetto", "Accesso web", "Colonne dei risultati",
    "Richiedi password", "Cambia password", "Esci", "Password attuale",
    "chiunque sia collegato alla rete di casa", "Codice di configurazione",
    "registro del servizio", "Crea password", "Entra",
    "Destinazioni", "Aggiungi destinazione", "Prova connessione", "Fidati di questo server",
    "Imposta come predefinita", "predefinita", "Tieni anche una copia sul disco locale",
    "Password e chiavi sono salvate su questo dispositivo, leggibili solo dall'utente del "
    "servizio, non cifrate.", "AFP non è tra i tipi", "Riprova copia",
    "Rimuovi ed elimina file locale", "Copiato in ", "••• salvata", "copia ",
    "Eliminare la destinazione?", "Dove salvare il file?",
])
def test_italian_texts(phrase):
    assert phrase in all_text()


# ---------------------------------------------------------------------- demo mode
def test_demo_option_is_hidden():
    out = subprocess.run([sys.executable, "-m", "xdccmule.web", "--help"],
                         capture_output=True, text=True, check=True).stdout
    assert "--demo" not in out
    assert parse_args([]).demo is False


def test_demo_never_uses_the_real_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    a = parse_args(["--demo"])
    assert a.demo is True
    assert a.data_dir.parent == tmp_path / "tmp" and a.download_dir.parent == tmp_path / "tmp"
    assert a.data_dir != default_data_dir()
    assert a.host == "127.0.0.1"                        # fake data stays on this computer
    assert parse_args(["--demo", "--host", "0.0.0.0"]).host == "0.0.0.0"
    with pytest.raises(SystemExit):
        parse_args(["--demo", "--data-dir", str(default_data_dir())])
    plain = parse_args([])                              # without --demo nothing changes
    assert (plain.host, plain.data_dir) == ("0.0.0.0", default_data_dir())
    assert plain.download_dir == Path.home() / "Downloads" / "xdccMule"


async def test_demo_search_news_and_lists_without_network(tmp_path):
    packs, outcomes = [], []
    targets = [(n, c) for n in demo.demo_networks() for c in n.channels]
    await demo.fake_search(targets, "Il Grande Viaggio", 5, packs.extend, outcomes.append)
    assert packs and len(outcomes) == len(targets)
    assert any(not o.ok for o in outcomes)               # a list in error, as at home
    names = [p.filename for p in packs]
    assert any(names.count(n) >= 2 for n in names)       # the Fonti column has something to show
    empty = []
    await demo.fake_search(targets, "niente", 5, empty.extend, lambda o: None)
    assert empty == []
    news = await demo.fake_news("http://non-usato")
    assert news.categories and all(items for _, items in news.categories)


async def test_demo_engine_never_starts_a_transfer(tmp_path):
    engine = demo.demo_engine(tmp_path / "dati", tmp_path / "scaricati")
    assert engine.settings.web_require_password is False          # fresh folder: no login
    events = []
    engine.add_listener(lambda name, data: events.append(name))
    await engine.start()
    try:
        items = {i.id: i for i in engine.manager.items()}
        assert items["demo-multi"].segments and len(items["demo-multi"].sources) == 3
        assert items["demo-done"].state == State.DONE
        assert engine.manager._runs == {}                          # nothing really connects
        ok, total = await engine.verify_lists(0.1)
        assert total == 8 and ok == 7
        assert engine.connected_networks() == 2
    finally:
        await engine.stop()
    assert "lists_verified" in events


def test_copy_actions_never_delete_a_complete_file_by_mistake():
    """«elimina file parziale» never for a copy still pending, «elimina file locale» only
    for one, never for a file that was already on the disk."""
    js = text(STATIC / "downloads.js")
    assert "delete: !!it && it.state_key !== \"done\" && !it.copy_pending" in js
    assert "return !!it && !!it.copy_pending && !it.found_local;" in js
    assert "if (item.copy_pending) {" in js and "delete_local: act === \"delete-local\"" in js


def test_destination_secrets_are_never_put_in_the_page():
    """The form never fills a secret field: they stay empty with a placeholder."""
    js = text(STATIC / "pages.js")
    assert "password: secret()" in js and "passphrase: secret()" in js
    assert 'autocomplete: "new-password"' in js
    assert "saved.has_password ? SECRET_SAVED" in js
    for name in ("password", "key", "passphrase"):
        assert f"orig.{name}" not in js and f"d.{name}" not in js


async def test_demo_destinations_and_copies_without_network(tmp_path, monkeypatch):
    from xdccmule.core import destinations as dmod

    async def no_network(*a, **kw):
        raise AssertionError("la demo non deve collegarsi")
    monkeypatch.setattr(dmod, "upload", no_network)
    monkeypatch.setattr(dmod, "test", no_network)
    engine = demo.demo_engine(tmp_path / "dati", tmp_path / "scaricati")
    s = engine.settings
    assert [d["name"] for d in s.destinations] == ["NAS di casa", "Server"]
    assert s.default_destination == demo.NAS_ID
    await engine.start()
    try:
        items = {i.id: i for i in engine.manager.items()}
        assert items["demo-copy"].state == State.UPLOADING
        failed = items["demo-copy-failed"]
        assert failed.upload_failed and Path(failed.final_file).is_file()
        assert items["demo-done"].remote_path
        engine.manager.resume(failed.id)                       # Riprova copia: still fake
        assert failed.state == State.UPLOADING and engine.manager._uploads.running() == 0
        srv = dmod.get_destination(s, demo.SERVER_ID)
        r = await engine.probe_destination(srv)
        assert r.needs_trust and r.fingerprint == demo.FAKE_FINGERPRINT
        r = await engine.probe_destination(srv, trust=r.fingerprint)
        assert r.ok and r.pinned and srv.host_key == demo.FAKE_FINGERPRINT
    finally:
        await engine.stop()


def test_failed_copy_bar_is_red_and_says_so():
    js = text(STATIC / "downloads.js")
    assert 'item.state_key === "uploading" || !!item.upload_failed' in js
    assert "piece copy failed" in js and "copia non riuscita" in js
    assert 'failed ? "f" : waiting ? "w" : ""' in js      # part of the render signature
    assert 'waiting ? "copia in attesa"' in js             # a copy waiting for a slot
    assert ".piece.copy.failed { background: var(--danger); }" in text(STATIC / "app.css")
    assert "--danger" in text(STATIC / "app.css").split("@media")[0]


def test_no_password_warning_mentions_the_connection_test():
    for name in ("index.html", "pages.js"):
        assert "usare «Prova connessione»" in text(STATIC / name), name
    assert 'saved.kind === "ftp" && saved.ftps && !f.ftps.checked' in text(STATIC / "pages.js")


def test_search_page_fetches_the_packs_of_each_tab():
    """hello carries only the tab headers: search.js asks for the packs of the tab it
    shows (also after a reconnect) and joins the live ones by their ``from``."""
    js = text(STATIC / "search.js")
    assert re.search(r"\bget\(`/api/search/\$\{[^}]+\}`\)", js)
    assert "msg.from" in js
    assert "Caricamento dei risultati…" in js


def test_app_mode_hides_the_access_tab():
    """In the app (hello.auth.app) Accesso web is hidden, with its "rete di casa" warning."""
    pages = text(STATIC / "pages.js")
    body = pages[pages.index("function renderAccess()"):]
    body = body[:body.index("\n}\n")]
    assert "ctx.S.auth.app" in body
    assert '[data-tab="accesso"]\').hidden = app' in body
    assert body.index("if (app)") < body.index('$("require-password")')
    app = text(STATIC / "app.js")
    assert "if (!S.auth.app)" in app      # settings_changed cannot turn the flag off


def test_search_tab_reused_only_for_the_same_query():
    """After a service restart sids start again at 1: a tab is kept only for the same search."""
    search = text(STATIC / "search.js")
    body = search[search.index("export function onHello("):]
    body = body[:body.index("\n}\n")]
    assert "tab.query === t.query" in body
    assert body.index("tab.query === t.query") < body.index("tab.header(t)")
