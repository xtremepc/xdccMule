# xdccMule Web — piano

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** xdccMule usabile da browser su `:9999` con password disattivabile, interfaccia responsive (desktop stile eMule, telefono verticale), stesso motore dell'app.
**Architecture:** `core/engine.py` (motore senza Qt con ascoltatori) usato sia dal bridge Qt sia dal nuovo pacchetto `web/` (aiohttp: REST + WebSocket + file statici).
**Spec:** `docs/superpowers/specs/2026-11-22-xdccmule-web-design.md`

## Global Constraints
- Ramo `feature/web` da `main` (1e41b83). Le 474 prove restano verdi; suite `set -o pipefail; .venv/bin/pytest -q -W error; echo rc=$?` → rc=0.
- `core/` senza PySide6; `web/` senza PySide6; testi italiani; niente rete vera nei test (fixture esistenti), niente cartelle reali dell'utente, mai avviare l'app impacchettata.
- Porta predefinita 9999, host predefinito `0.0.0.0`. Nessuna risorsa da CDN: tutto servito dal server.
- Password: scrypt (`hashlib.scrypt`, n=2**14, r=8, p=1, sale 16 byte) salvato come `scrypt$<sale_hex>$<hash_hex>`; confronto a tempo costante; `web_require_password` predefinito True; sessione firmata HMAC-SHA256 con segreto casuale salvato in `data_dir/web_secret` (permessi 600), durata 30 giorni; 5 tentativi errati/minuto per IP → 429.
- Le richieste che modificano (POST/PUT/DELETE e WebSocket) rifiutano un `Origin` diverso dall'host servito (protezione CSRF).
- Responsive: punto di rottura 900 px; sotto, barra a schede in basso e card.
- Dipendenze: `aiohttp` in `[project.optional-dependencies].web`; `PySide6`, `qasync` in `.desktop`; base: `httpx`, `certifi`. Script `xdccmule-web = "xdccmule.web.__main__:main"`. `.venv` di sviluppo installa `.[dev,desktop,web]`; il .dmg continua a funzionare.

## Review Focus
1. Accesso senza sessione a qualsiasi API/WebSocket quando la password è richiesta → 401, anche via WebSocket (Task 2).
2. Disattivare la password da una pagina aperta da un altro sito (CSRF) → rifiutato (Task 2).
3. Due schede del browser aperte → entrambe ricevono gli aggiornamenti, nessuna perde eventi o rompe il motore (Task 2).
4. Telefono verticale: tutto usabile senza scorrimento orizzontale, pulsanti ≥ 44 px (Task 3).
5. Spegnimento del servizio (Ctrl+C / SIGTERM) con download e ricerche in corso → coda salvata, uscita pulita (Task 2).

---

### Task 1: Motore senza Qt (`core/engine.py`) e bridge Qt che lo usa
**Files:** Create `src/xdccmule/core/engine.py`; Modify `ui/bridge.py`, `pyproject.toml` (gruppi `desktop`/`web`), `tests/conftest.py` se serve; Tests `tests/test_engine.py`.
**Produces:** `class Engine(data_dir: Path, default_download_dir: Path, *, search_fn=None, news_fn=None)` con: `settings`, `archive`, `pool`, `manager`, `async start()`, `async stop()` (aspetta ricerche/novità come il bridge oggi), `start_search(query) -> int`, `cancel_search()`, `refresh_news()`, `async verify_lists(timeout) -> tuple[int,int]` (stessa logica della finestra Archivio, spostata qui se oggi è nel dialogo; il dialogo la usa), `save_settings()`, `list_count()`, `connected_networks()`, `last_lists() -> tuple[int,int] | None`, `add_listener(cb: Callable[[str, dict], None]) -> Callable[[], None]` (ritorna la funzione per staccarsi). Eventi (nome → dati): `packs_found {sid, packs}`, `list_outcome {sid, outcome}`, `search_finished {sid}`, `networks_changed {count}`, `item_changed {item}`, `item_done {item}`, `log {line}`, `news_ready {news}`, `news_failed {reason}`, `lists_verified {ok, total}`. Il backlog del registro (oggi nel bridge) passa all'Engine (`log_backlog()`).
`EngineBridge` diventa un adattatore sottile: crea/usa un `Engine` e trasforma gli eventi in segnali Qt con le stesse firme di oggi.
- [ ] Test: Engine con search/news finte (ricerca con id, ricerca superata scartata, eventi a due ascoltatori, ascoltatore che solleva non blocca gli altri, stop aspetta ricerche e novità, backlog del registro). Tutte le prove esistenti verdi senza modificarne le asserzioni. Commit `refactor: motore senza Qt riusabile (Engine)`.

### Task 2: Server web, API, WebSocket e accesso
**Files:** Create `src/xdccmule/web/__init__.py`, `web/__main__.py`, `web/server.py`, `web/auth.py`, `web/serialize.py`; Modify `core/settings.py` (`web_require_password: bool = True`, `web_password_hash: str = ""`); Tests `tests/test_web_auth.py`, `tests/test_web_api.py` (pytest-aiohttp o `aiohttp.test_utils`).
**Produces:** `create_app(engine, *, static_dir) -> web.Application`; `main()` con argparse (`--host 0.0.0.0 --port 9999 --data-dir <XDG_DATA_HOME|~/.local/share>/xdccmule --download-dir ~/Downloads/xdccMule`), gestione SIGINT/SIGTERM → `engine.stop()`.
Rotte (JSON, prefisso `/api`): `GET/POST /auth/state|login|logout|setup` (setup solo se password richiesta e non impostata), `GET /state` (impostazioni senza hash, coda, barra di stato, novità se presenti, schede ricerche attive), `POST /search {query}` → `{sid}`, `POST /search/cancel`, `POST /downloads {pack, dest?}`, `POST /downloads/{id}/stop|resume|remove {delete_partial}`, `GET /archive`, `PUT /archive` (intero elenco, validato come la finestra), `POST /archive/import` (file DataBase.db), `POST /archive/verify`, `POST /archive/disable-failing`, `GET/PUT /settings` (stesse validazioni del dialogo; `max_parallel` → `manager.schedule()`), `POST /settings/password {current?, new}`, `POST /news/refresh`; `GET /ws` WebSocket: invia gli eventi dell'Engine serializzati (`{type, ...}`), alla connessione un messaggio `hello` con lo stato completo; `GET /` e `/static/*`, `/icons/*` (PNG esistenti).
Serializzazione: Pack, DownloadItem (con pezzi, fonti, fonti scartate, velocità, tempo mancante calcolato), News, outcome; dimensioni anche già formattate in italiano.
- [ ] Test: Review Focus 1, 2, 3, 5; login/logout/limite tentativi; setup iniziale; disattivare la password e riaccedere senza; cambio password; ogni rotta con engine finto (download aggiunto, stop, rimuovi, impostazioni non valide → 400 con messaggio italiano); WebSocket riceve `hello` e poi `item_changed`; due WebSocket entrambi aggiornati. Commit `feat: server web con API, WebSocket e accesso con password`.

### Task 3: Pagina web responsive
**Files:** Create `src/xdccmule/web/static/index.html`, `app.css`, `app.js` (moduli ES, nessuna libreria); Tests `tests/test_web_static.py` (la pagina è servita, i file esistono, nessun riferimento a http(s):// esterni, testi chiave presenti) + verifica manuale con browser headless se disponibile.
**Produces:** pagine Novità, Cerca (schede, filtri, colonna Fonti con evidenza come l'app, stati vuoti con i testi dell'app), Download (coda con barra a pezzi disegnata in `<canvas>` o div con i colori dell'app, pannello fonti, azioni), Archivio, Registro, Impostazioni (schede come l'app + "Accesso web": Richiedi password, Cambia password, Esci), barra di stato, avviso "Download completato: …". Layout largo ≥ 900 px stile eMule; stretto: barra in basso Novità/Cerca/Download/Altro, card, pulsanti ≥ 44 px, nessuno scorrimento orizzontale. Tema chiaro/scuro con `prefers-color-scheme`. Riconnessione automatica del WebSocket con stato "Riconnessione…".
- [ ] Prova reale: avvia `xdccmule-web --port 9999 --data-dir <tmp> --download-dir <tmp>` con search/news finti (opzione nascosta di test `--demo` che usa dati finti, utile anche per le schermate) e fai schermate a 1280×800 e 390×844 (chiaro/scuro) con un browser headless (Chrome/Chromium se presente, altrimenti spiega); salva in una cartella temporanea. Commit `feat: interfaccia web responsive`.

### Task 4: README e pacchetto
- README: sezione "Versione web" (avvio, porta, password, cosa c'è), versione 1.4.0 in pyproject/spec/build/Leggimi (l'app Mac diventa 1.4.0 anche lei); `bash packaging/build_mac.sh` ancora funzionante (il .dmg esclude `web/` o lo include senza aiohttp senza rompersi). Suite rc=0. Commit `docs: versione web`.
