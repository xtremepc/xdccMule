# xdccMule — download da più fonti: piano

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ogni download, se trova lo stesso file su altri bot, lo scarica a pezzi da fino a 3 fonti insieme, con controllo delle sovrapposizioni, ribilanciamento, ripresa dopo il riavvio e dettagli nell'interfaccia.

**Architecture:** tre moduli nuovi in `core/` (puri, testabili): `segments.py` (pezzi, divisione, unione, confronto), `sources.py` (ricerca e ordinamento delle fonti), `multisource.py` (orchestrazione dei pezzi per un elemento). `DownloadManager` resta il proprietario della coda e delega a `multisource` quando ci sono ≥ 2 fonti; con una sola fonte il percorso attuale non cambia.

**Tech Stack:** come v1.1.

**Spec:** `docs/superpowers/specs/2026-11-21-xdccmule-multifonte-design.md`

## Global Constraints
- Ramo `feature/multifonte` (da `feature/v1.1`, 22d0300). Le 299 prove esistenti restano verdi; `set -o pipefail; .venv/bin/pytest -q -W error; echo rc=$?` → rc=0.
- `core/` non importa PySide6; testi all'utente in italiano; pathlib; nessuna prova usa le cartelle reali dell'utente (in `~/Library/Application Support/xdccMule` e `~/Downloads/xdccMule` ci sono download veri in corso: mai toccarli, mai avviare l'app impacchettata).
- Valori: `OVERLAP = 64 * 1024`; `MIN_SPLIT = 8 * 1024 * 1024` (non si divide un tratto rimasto più piccolo); fonti per download 1–5, predefinito 3; impostazioni nuove `multi_source: bool = True`, `max_sources: int = 3` con validazione come le altre (v1.1 `settings.json` si carica).
- Fonte valida: `norm_name(a.filename) == norm_name(b.filename)` e `a.size_text == b.size_text` e `(a.network, a.bot) != (b.network, b.bot)`.
- Gruppo di una fonte: `(pack.network.casefold(), pack.bot.split("|")[0].casefold())`.
- File dei pezzi: pezzo 0 = l'attuale `<nome>.part`; pezzo n ≥ 1 = `<nome>.part.<n>` nella stessa cartella.
- Con `multi_source` spento, o senza altre fonti, il comportamento è identico alla v1.1.
- Testi: errore fonte "contenuto diverso dalla fonte principale"; colonna "Fonti" `"{n} ({a} attive)"` (al singolare "attiva" quando a = 1); menu riga "Dettagli fonti…".

## Review Focus
1. Pezzi che si sovrappongono male o lasciano buchi dopo divisioni ripetute → il file finale deve avere esattamente `total` byte e contenuto identico all'originale (Task 1, Task 3).
2. Una fonte che manda contenuto diverso → scartata, pezzo riscaricato, file finale corretto; la fonte scelta dall'utente mai scartata (Task 3).
3. Riavvio a metà con 3 pezzi in corso → ogni pezzo riprende dal suo punto, file finale corretto (Task 3).
4. Fonte che fallisce o bot senza ripresa → tolta, il pezzo passa ad altri; nessun elemento resta bloccato (Task 3).
5. Stop/rimuovi/elimina parziale con più pezzi → tutte le connessioni chiuse e, se richiesto, tutti i `.part.<n>` cancellati (Task 3).

---

### Task 1: Pezzi e ricezione fino a un punto

**Files:** Create `src/xdccmule/core/segments.py`; Modify `core/dcc.py`; Tests `tests/test_segments.py`, `tests/test_dcc.py`.

**Interfaces (Produces):**
- `dcc.receive_active/receive_passive(..., stop_at: int | None = None)`: quando `stop_at` è dato la ricezione termina con successo appena il file ha `stop_at` byte assoluti (scrive al massimo fino a `stop_at`, chiude la connessione senza errore); `None` = comportamento attuale.
- `segments.py`:
  - `@dataclass Segment: index: int; start: int; end: int; received: int = 0; source: str = ""  # chiave fonte "network/bot/#n"; state: str = "pending"  # pending|active|done|verified|failed`. `end` esclusivo. `received` = byte del pezzo scritti nel suo file (sovrapposizione inclusa).
  - `segment_path(part0: Path, index: int) -> Path` (0 → part0, n → `part0.with_name(part0.name + f".{n}")`).
  - `split_for_new_source(segments: list[Segment], min_split: int = MIN_SPLIT) -> Segment | None`: sceglie il pezzo non finito con più byte mancanti (`end - (start + received)`); se il mancante ≥ `2 * min_split` lo accorcia alla metà del mancante e ritorna il nuovo pezzo `[mid, old_end)` con `index = max(index)+1`; altrimenti `None`.
  - `stop_point(seg: Segment, total: int) -> int` = `min(seg.end + OVERLAP, total)`.
  - `overlap_matches(prev_file: Path, prev: Segment, next_file: Path, next_: Segment) -> bool`: confronta i byte `[next_.start, min(prev.start+prev.received, next_.start+OVERLAP, total))` presenti in entrambi; True se coincidono (o se non c'è sovrapposizione disponibile perché `prev.end == total`).
  - `assemble(part0: Path, segments: list[Segment], dest: Path, total: int) -> None`: scrive `dest` concatenando per ogni pezzo in ordine di `start` i byte `[start, end)`; verifica che i pezzi coprano `[0,total)` senza buchi né doppioni e che `dest` sia lungo `total`, altrimenti `ValueError`; poi cancella i `.part.<n>` (non il `.part` 0, che il chiamante gestisce con `finalize`).
- [ ] Step 1 test che falliscono: `test_receive_stops_at_point` (payload 300 KB, stop_at 100 KB+64 KB, file lungo esattamente stop_at, nessun errore, contenuto giusto), `test_receive_stop_at_from_offset` (offset 100 KB, stop 200 KB); in `test_segments.py`: split ripetuti fino a non poter più dividere su un file da 100 MB con `min_split` piccolo → copertura senza buchi; `test_assemble_identical_to_original` (3 pezzi scritti da un payload casuale con le sovrapposizioni); `test_assemble_rejects_gap`; `test_overlap_matches_true_false`; `test_segment_path`.
- [ ] Step 2 FAIL · Step 3 implementa · Step 4 test + suite rc=0 · Step 5 commit `feat: pezzi di file e ricezione fino a un punto`.

### Task 2: Ricerca delle altre fonti

**Files:** Create `src/xdccmule/core/sources.py`; Tests `tests/test_sources.py`.

**Interfaces (Produces):**
- `query_for(filename: str) -> str`: dal nome del file (senza estensione) prende le parole alfanumeriche di almeno 3 caratteri separate da `.`, `_`, `-`, spazio; tiene al massimo le 4 più lunghe, nell'ordine in cui compaiono; join con spazio. Es. `Nord.Sud.Ovest.Est.La.Leggendaria.Storia.Degli.883.1x02.Episodio.2.NOWTVIT.WEB-DL.DDP5.1.H.264-C0P.mkv` → `"Leggendaria Storia Episodio NOWTVIT"` (le 4 più lunghe, nell'ordine in cui compaiono; a parità di lunghezza vince la prima).
- `matching_sources(pack: Pack, candidates: list[Pack]) -> list[Pack]`: filtro della regola "fonte valida" (Global Constraints), senza doppioni (rete, bot).
- `rank_sources(pack: Pack, sources: list[Pack], used_groups: set[tuple[str, str]]) -> list[Pack]`: prima i gruppi non in `used_groups` (e diversi da quello di `pack`), poi rete/canale diversi da `pack`, poi il resto; a parità, ordine originale.
- `async def find_sources(pack: Pack, targets, search_fn=search_all, timeout: float = 5.0) -> list[Pack]`: esegue `search_fn(targets, query_for(pack.filename), timeout, on_packs, on_outcome)` raccogliendo i pacchetti, ritorna `matching_sources` (non ordinate).
- [ ] Step 1 test: `test_query_for_example` (testo esatto sopra), `test_query_for_short_name`, `test_matching_requires_same_name_and_size`, `test_matching_excludes_same_bot`, `test_rank_prefers_new_groups_then_other_networks`, `test_find_sources_uses_search_fn` (search finta).
- [ ] Step 2 FAIL · Step 3 implementa · Step 4 test + suite rc=0 · Step 5 commit `feat: ricerca delle altre fonti di un file`.

### Task 3: Download da più fonti nel gestore

**Files:** Create `src/xdccmule/core/multisource.py`; Modify `core/downloads.py`, `core/settings.py`; Tests `tests/test_multisource.py`, `tests/test_settings.py`; extend `tests/fakes.py` only if needed (bot che chiude su richiesta, bot con contenuto diverso).

**Interfaces:**
- Consumes: Task 1 (`Segment`, `split_for_new_source`, `stop_point`, `overlap_matches`, `assemble`, `segment_path`, `stop_at`), Task 2 (`find_sources`, `rank_sources`, gruppi), esistenti `NetworkPool`, flusso richiesta/offerta/RESUME di `downloads.py` (riusalo estraendo in funzioni condivise, non copiarlo).
- Produces:
  - `Settings.multi_source: bool = True`, `Settings.max_sources: int = 3` (1–5).
  - `DownloadItem.segments: list[Segment] = []`, `DownloadItem.sources: list[Pack] = []` (fonti note, inclusa la principale), `DownloadItem.failed_sources: list[str] = []`; salvati in `queue.json` e ricaricati (vecchi file → liste vuote).
  - Comportamento come la spec: la principale parte come oggi; con `multi_source` attivo una ricerca delle fonti parte in parallelo (una volta per elemento per avvio; ripetuta a ogni "Riprova"); quando la dimensione vera è nota e c'è una fonte libera si crea un pezzo con `split_for_new_source`; ogni fonte aggiuntiva usa la stessa sequenza connetti/entra/`xdcc send`/offerta/RESUME/ricevi con `stop_at=stop_point(...)`; le fonti rispettano "un trasferimento per bot" e la coda del bot (BOT_QUEUE di una fonte aggiuntiva non blocca l'elemento); al termine di un pezzo `overlap_matches` col successivo; ribilanciamento; fonte fallita → `failed_sources`, pezzo `pending` ripreso da un'altra fonte o dalla principale quando finisce il suo; unione finale con `assemble` poi `finalize` del risultato e regole esistenti (categoria, `on_done`).
  - `DownloadItem.received` = somma dei byte utili dei pezzi; `speed` = somma; `total` = dimensione vera.
  - stop/remove/delete_partial agiscono su tutti i pezzi; ripresa dopo riavvio per ogni pezzo.
- [ ] Step 1 test che falliscono (bot finti, tempi brevi): `test_two_sources_split_and_assemble` (file identico all'originale, entrambe le fonti hanno mandato byte, `.part.1` cancellato), `test_three_sources_prefers_other_groups`, `test_rebalance_when_source_finishes` (una fonte lenta, l'altra prende metà del rimasto), `test_source_with_different_content_is_dropped` (contenuto diverso → scartata, file finale corretto, errore registrato), `test_primary_never_dropped_on_mismatch`, `test_source_without_resume_is_dropped_or_used_for_zero`, `test_restart_resumes_all_segments`, `test_stop_closes_all_and_delete_partial_removes_all_parts`, `test_multi_source_off_behaves_like_single`, `test_no_other_sources_behaves_like_single`, `test_settings_multi_source_defaults_and_clamp`.
- [ ] Step 2 FAIL · Step 3 implementa · Step 4 test + suite rc=0 (3 volte, niente instabilità) · Step 5 commit `feat: download da più fonti con pezzi, controllo e ribilanciamento`.

### Task 4: Interfaccia, impostazioni e pacchetto

**Files:** Modify `ui/queue_model.py`, `ui/main_window.py`, `ui/settings_dialog.py`, `README.md`, `packaging/*` (versione 1.2.0), `pyproject.toml`; Create `ui/sources_dialog.py`; Tests `tests/test_ui_queue.py`, `tests/test_ui_dialogs.py`.

- Coda: colonna "Fonti" dopo "Stato" con `"{n} ({a} attive)"`, al singolare "attiva" quando a = 1 (n = fonti con almeno un pezzo assegnato o in uso, a = connessioni in ricezione); elementi a fonte singola mostrano "1"; tooltip della riga con una riga per pezzo `"{start}–{end} · {bot} su {canale} ({rete}) · {stato} · {velocità}"` (dimensioni con `format_size`).
- Menu riga: "Dettagli fonti…" apre `SourcesDialog` (tabella pezzi con le stesse informazioni, si aggiorna su `item_changed`, pulsante "Chiudi").
- Impostazioni → Download: casella "Scarica da più fonti" e "Fonti per download" 1–5 (disabilitato se la casella è spenta).
- README: sezione "Download da più fonti" (come funziona, limiti, come spegnerlo). Versione 1.2.0 in pyproject/spec/build/Leggimi; `bash packaging/build_mac.sh` → `dist/xdccMule-1.2.0-arm64.dmg`. Non avviare l'app impacchettata.
- [ ] Step 1 test: `test_sources_column_text`, `test_sources_tooltip_lists_segments`, `test_sources_dialog_updates`, `test_settings_multi_source_controls`.
- [ ] Step 2 FAIL · Step 3 implementa · Step 4 test + suite rc=0 + build · Step 5 commit `feat: fonti nella coda e nelle impostazioni, pacchetto 1.2.0`.
