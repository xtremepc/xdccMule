# xdccMule — destinazioni di rete: piano

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** copiare i download completati su SMB, SFTP o FTP/FTPS, con prova connessione, destinazione predefinita o scelta, stato e ripresa della copia.
**Architecture:** `core/destinations.py` (modelli, validazione, backend di copia) + stato `UPLOADING` nel gestore; API e pagina web per configurare e scegliere.
**Spec:** `docs/superpowers/specs/2026-11-22-xdccmule-destinazioni-design.md`

## Global Constraints
- Ramo `feature/destinazioni` da `main` (c162deb). Suite `set -o pipefail; .venv/bin/pytest -q -W error; echo rc=$?` → rc=0; Python ≥ 3.11 (verifica anche nel venv 3.11 di prova `scratchpad/venv311` se presente).
- `core/` senza PySide6; testi italiani; niente rete esterna nei test (server finti locali o librerie finte); mai cartelle reali dell'utente; mai avviare l'app impacchettata.
- Dipendenze aggiunte al gruppo `web`: `smbprotocol>=1.13`, `asyncssh>=2.14` (niente estensioni che non abbiano wheel aarch64). `pyftpdlib` solo in `dev` per i test.
- Segreti (password, chiave, passphrase) mai nelle risposte API, mai nel registro (mascherati), salvati in `settings.json` 0600.
- File temporaneo remoto: `<nome>.parte-xdccmule`, rinominato alla fine; mai sovrascrivere (" (1)", " (2)"…).
- Testi: stato `"copia su {nome} {pct}%"`; errore `"copia non riuscita su {nome}: {motivo}"`; prova `"Connessione riuscita"`.

## Review Focus
1. Credenziali sbagliate o cartella non scrivibile → errore chiaro, nessun tentativo automatico, file locale intatto (Task 1, 2).
2. Server spento a metà copia → errore temporaneo, nuovo tentativo, nessun file remoto mezzo con il nome finale (Task 1, 2).
3. Nome già presente sulla destinazione → " (1)" senza sovrascrivere (Task 1).
4. Segreti mai esposti da API, registro o pagina (Task 3).
5. Riavvio durante la copia → riparte la copia, non il download (Task 2).

---

### Task 1: Destinazioni nel motore (modello, validazione, backend)
**Files:** Create `src/xdccmule/core/destinations.py`; Modify `core/settings.py` (`destinations: list[dict]`, `default_destination: str = "locale"`); Tests `tests/test_destinations.py`.
**Produces:** `@dataclass Destination(id: str, name: str, kind: Literal["local","smb","sftp","ftp"], host: str = "", port: int = 0, share: str = "", path: str = "", user: str = "", password: str = "", domain: str = "", key: str = "", passphrase: str = "", ftps: bool = False, keep_local: bool = False, host_key: str = "")`; `validate(dest) -> list[str]` (messaggi italiani); `public(dest) -> dict` (senza segreti, con `has_password`/`has_key`); `async test(dest) -> str`; `async upload(local: Path, dest, subdir: str, progress: Callable[[int,int],None]) -> str` (percorso remoto finale; temp + rename; nomi senza sovrascrivere; crea cartelle); `class UploadError(Exception)` con `.reason` e `.temporary`. SFTP: prima connessione salva `host_key` (impronta) se vuota; poi la verifica (diversa → errore non temporaneo "l'impronta del server è cambiata"). FTP in thread con `ftplib.FTP`/`FTP_TLS` passivo; SMB con `smbprotocol.smbclient` in thread.
- [ ] Test: validazione per tipo; `public` senza segreti; locale (copia, nomi " (1)", sottocartella); FTP con `pyftpdlib` locale (riuscita, credenziali errate non temporanee, server che chiude a metà → temporaneo e nessun file finale, nome esistente → " (1)", FTPS se fattibile); SFTP con un server `asyncssh` locale in test (password e chiave, impronta salvata poi verificata, cambiata → errore); SMB con `smbclient` sostituito da un finto che simula file system ed errori (accesso negato, rete). · FAIL · implementa · suite rc=0 · commit `feat: destinazioni di rete (SMB, SFTP, FTP) nel motore`.

### Task 2: Copia dopo il download nel gestore
**Files:** Modify `core/downloads.py` (o nuovo `core/uploads.py` chiamato dal gestore), `core/engine.py`, `core/formatting.py`; Tests `tests/test_uploads.py`.
**Produces:** `State.UPLOADING = "copia"`; `DownloadItem.destination: str = ""` (id), `upload_received: int = 0`, `upload_total: int = 0`, `remote_path: str = ""`; `add(pack, dest_dir=None, destination=None)` (default `settings.default_destination`); dopo finalize+categoria, se la destinazione non è locale → `UPLOADING` con avanzamento/velocità, poi DONE (cancella il locale salvo `keep_local`), errori → ERROR con `upload_failed=True` e retry automatico solo se temporaneo; `resume(id)` su un elemento con copia fallita rifà solo la copia; riavvio con elemento in UPLOADING → riparte la copia; limite: al massimo 2 copie contemporanee; `state_text` "copia su {nome} {pct}%"; `on_done` solo a copia riuscita.
- [ ] Test: Review Focus 1, 2, 5 con un backend finto iniettabile; keep_local; categoria ricreata come sottocartella remota; destinazione eliminata dalle impostazioni mentre un elemento la usa → errore chiaro. · FAIL · implementa · suite rc=0 · commit `feat: copia dei download completati sulle destinazioni`.

### Task 3: API e pagina web
**Files:** Modify `web/server.py`, `web/serialize.py`, `web/static/*`; Tests `tests/test_web_destinations.py`, `tests/test_web_static.py`.
**Produces:** `GET /api/destinations` (pubbliche), `POST /api/destinations`, `PUT/DELETE /api/destinations/{id}` (campi segreti vuoti = mantieni), `POST /api/destinations/{id}/test` (anche per una destinazione non ancora salvata: `POST /api/destinations/test` con il corpo), `PUT /api/settings` con `default_destination`; `POST /downloads` accetta `destination`; `hello`/state includono destinazioni pubbliche e lo stato copia. Pagina: Impostazioni → scheda **Destinazioni** (elenco, aggiungi/modifica con modulo per tipo, AFP spiegato, prova connessione con esito, predefinita, elimina con conferma, avviso che password e chiavi sono salvate sul dispositivo); scelta destinazione nel download con "Chiedi…"; coda/card mostrano "copia su …" con barra e "Riprova copia". Responsive come il resto.
- [ ] Test: Review Focus 4 (nessun segreto in GET, hello, log, HTML); CRUD con validazione italiana; test endpoint con backend finto; download con destinazione; schermate desktop+telefono della scheda Destinazioni e di un elemento in copia (demo con destinazioni finte). · FAIL · implementa · suite rc=0 · commit `feat: destinazioni nella pagina web`.

### Task 4: README e versione
README: sezione "Destinazioni di rete" (tipi, campi, prova, come scegliere, cosa succede ai file, sicurezza delle password, perché niente AFP); versione 1.5.0 (pyproject, spec, build, Leggimi); suite rc=0 (anche 3.11 se disponibile); `bash packaging/build_mac.sh` funziona. Commit `docs: destinazioni di rete, 1.5.0`.
