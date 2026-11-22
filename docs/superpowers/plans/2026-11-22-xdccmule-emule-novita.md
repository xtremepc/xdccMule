# xdccMule 1.3 — stile eMule e Novità: piano

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** pagine con barra grande stile eMule, schede di ricerca, pannello fonti, barra a pezzi, icone per tipo di file, barra di stato e pagina Novità da `xdccmule.org/news.php`.

**Architecture:** `core/news.py` (puro) per scaricare e interpretare le novità; nell'interfaccia un `QStackedWidget` con pagine (Cerca, Download, Novità, Registro) dentro `MainWindow`, riusando modelli e logica esistenti.

**Tech Stack:** come 1.2. **Spec:** `docs/superpowers/specs/2026-11-22-xdccmule-emule-novita-design.md`

## Global Constraints
- Ramo `feature/emule-novita` da `main` (da08d9b). Le 362 prove restano verdi (si aggiornano solo le asserzioni legate alla struttura della finestra che cambia: pulsanti/menu/finestre che diventano pagine); `set -o pipefail; .venv/bin/pytest -q -W error; echo rc=$?` → rc=0.
- `core/` non importa PySide6; testi italiani; nessuna immagine esterna né icona di eMule; nessuna prova tocca `~/Library/Application Support/xdccMule` o `~/Downloads/xdccMule`; mai avviare l'app impacchettata; niente rete vera nei test.
- URL novità predefinito `http://xdccmule.org/news.php` (impostazione `news_url`, validata come stringa http/https, altrimenti predefinito).
- Testi esatti: pulsanti "Novità", "Cerca", "Download", "Archivio", "Registro", "Impostazioni"; barra di stato `"↓ {vel} · {n} download attivi · {r} reti collegate · liste {ok}/{tot}"` (singolare "1 download attivo", "1 rete collegata"); Novità: pulsante "Aggiorna", etichetta "Aggiornate alle {HH:MM}", errore "Novità non disponibili: {motivo}".
- Colori barra a pezzi: completato/verificato `#3cb371`, in arrivo `#3d7eff`, mancante = colore `Mid` della palette.

## Review Focus
1. Novità malformate (TAB e Categorie di lunghezza diversa, numeri inesistenti, righe senza titolo, HTML attorno) → nessun crash, categorie con i titoli trovati (Task 1).
2. Risultati di una ricerca fermata che arrivano nella scheda nuova (Task 3).
3. Barra a pezzi con pezzi divisi più volte, pezzi non in ordine nella lista, total 0 → disegno corretto senza eccezioni (Task 2).
4. Pannello fonti che mostra il file sbagliato dopo rimozioni/ordinamenti della coda (Task 2).
5. Chiusura dell'app con una ricerca o un aggiornamento novità in corso → nessun task lasciato appeso, uscita pulita (Task 3, Task 4).

---

### Task 1: Novità nel motore
**Files:** Create `src/xdccmule/core/news.py`; Modify `core/settings.py`; Tests `tests/test_news.py`, `tests/test_settings.py`.
**Produces:** `@dataclass NewsItem: number: int; title: str; category: str`; `@dataclass News: categories: list[tuple[str, list[NewsItem]]]`; `parse_news(text: str) -> News` (regole della spec; tollerante); `query_from_title(title: str, category: str = "") -> str` (regole ed esempi della spec, testati alla lettera); `async def fetch_news(url: str, client: httpx.AsyncClient | None = None, timeout: float = 10.0) -> News` (User-Agent dell'app, decodifica tollerante, `NewsError(reason)` su HTTP/timeout); `Settings.news_url`.
- [ ] Test: parse del campione reale (salva in `tests/data/news_sample.txt` un estratto del formato della spec con 3 categorie), categorie e titoli nell'ordine giusto; malformati (Review Focus 1); i tre esempi di `query_from_title`; anno/episodio `S01E02`; titolo senza segni → prime 5 parole; `fetch_news` con `httpx.MockTransport` (200, 404, timeout). · FAIL · implementa · suite rc=0 · commit `feat: novità da xdccmule.org`.

### Task 2: Pagina Download stile eMule (barra a pezzi, pannello fonti, icone tipo file)
**Files:** Create `src/xdccmule/ui/filetypes.py`, `ui/pieces_delegate.py`, `ui/sources_panel.py`; Modify `ui/queue_model.py`, `ui/results_model.py`, `ui/icons.py`, `ui/main_window.py` (solo per montare il pannello sotto la coda; le pagine arrivano nel Task 3); remove `ui/sources_dialog.py` (sostituito); Tests `tests/test_ui_pieces.py`, `tests/test_ui_queue.py`, `tests/test_ui_results.py`.
**Produces:** `file_kind(filename: str) -> str` in `video|audio|archive|document|program|other` (estensioni della spec, `.partNN.rar`/`.rNN` = archive); `icon_for_kind(kind) -> QIcon` (disegnate, tinta del tema); DecorationRole nella colonna File di risultati e coda; `piece_spans(item) -> list[tuple[float, float, str]]` (frazioni 0–1 e stato `done|incoming|missing`, ordinate per inizio, unite le adiacenti con lo stesso stato) usata da `PiecesDelegate` (colori dei Global Constraints, percentuale sopra con contrasto come il delegate attuale); `SourcesPanel(QWidget)` con `show_item(item | None)` e aggiornamento su `item_changed` dello stesso id, stesse colonne e "Fonti scartate" della vecchia finestra; segue la selezione della coda; "Dettagli fonti…" seleziona la riga e mette il fuoco sul pannello.
- [ ] Test: `file_kind` per ogni gruppo; `piece_spans` con pezzi fuori ordine, divisi, total 0, fonte singola (una barra); il pannello segue la selezione e si svuota se l'elemento viene rimosso (Review Focus 4); delegate disegna senza eccezioni su un'immagine. · FAIL · implementa · suite rc=0 · commit `feat: barra a pezzi, pannello fonti e icone per tipo di file`.

### Task 3: Pagine, barra grande, schede di ricerca e barra di stato
**Files:** Create `ui/search_page.py`, `ui/download_page.py`, `ui/log_page.py`; Modify `ui/main_window.py`, `ui/bridge.py`, `ui/log_window.py` (diventa widget di pagina o viene sostituito), `ui/icons.py`; Tests `tests/test_ui_pages.py` + aggiornamento dei test esistenti che usano la vecchia struttura.
**Produces:** `MainWindow.pages: QStackedWidget` con pagine `"cerca"`, `"download"`, `"novita"` (segnaposto fino al Task 4), `"registro"`; `show_page(name)`; barra non spostabile, icone 32 px, testo sotto, azioni con stato "selezionato" per la pagina attiva; Archivio/Impostazioni aprono i dialoghi esistenti. `SearchPage` con `QTabWidget` (schede chiudibili) e `start_search(query)` che apre una scheda; bridge: `start_search(query) -> int` (id) e segnali `packs_found(int, list)`, `list_outcome(int, object)`, `search_finished(int)`; i dati con id diverso dalla scheda non vengono mostrati in essa (Review Focus 2). Barra di stato con i testi esatti, aggiornata da item_changed e dagli esiti delle liste. Il registro è la pagina "registro" (riceve tutte le righe dall'avvio come prima). Chiusura dell'app: ricerca in corso annullata (Review Focus 5).
- [ ] Test: barra e pagine; nuova ricerca = nuova scheda; ricerca fermata non sporca la scheda nuova; stati vuoti per scheda; barra di stato (plurali/singolari); registro con le righe di avvio; uscita pulita con ricerca in corso (estendi `test_ui_shutdown`/`test_app_exit` se serve). · FAIL · implementa · suite rc=0 (3 volte) · commit `feat: pagine stile eMule, schede di ricerca e barra di stato`.

### Task 4: Pagina Novità
**Files:** Create `ui/news_page.py`; Modify `ui/main_window.py`, `ui/bridge.py`, `ui/settings_dialog.py` (campo URL novità nella scheda Rete); Tests `tests/test_ui_news.py`.
**Produces:** `NewsPage` (lista categorie con conteggio a sinistra, titoli a destra, "Aggiorna", "Aggiornate alle HH:MM", messaggio d'errore); `EngineBridge.refresh_news()` (asincrono, una sola richiesta alla volta, segnali `news_ready(object)` / `news_failed(str)`), chiamato all'avvio; doppio click/Invio/"Cerca" su un titolo → `show_page("cerca")` + `SearchPage.start_search(query_from_title(titolo, categoria))`. Chiusura app con aggiornamento in corso → annullato (Review Focus 5).
- [ ] Test con fetch finta: popolamento, conteggi, doppio click apre la scheda con la query giusta, errore mostrato, "Aggiorna" non parte due volte. · FAIL · implementa · suite rc=0 · commit `feat: pagina Novità`.

### Task 5: README e pacchetto 1.3.0
- README (italiano): sezioni "Novità", "Pagine" (Cerca con schede, Download con pannello fonti e barra a pezzi, Registro), aggiorna "Prove eseguite"; versione 1.3.0 in pyproject/spec/build/Leggimi; `bash packaging/build_mac.sh` → `dist/xdccMule-1.3.0-arm64.dmg`; verifica con find i file nel bundle; screenshot offscreen (chiaro e scuro) di ogni pagina in una cartella temporanea. Suite rc=0. Commit `build: pacchetto 1.3.0`.
