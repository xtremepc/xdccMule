# xdccMule — Raspberry e Debian: piano

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** installare xdccMule web come servizio su Raspberry Pi OS / Debian con un comando, da un pacchetto tar costruito sul Mac; chiudere i quattro dettagli rimasti dal progetto 2.
**Architecture:** correzioni nel motore (`core/`) con test pytest; cartella `packaging/linux/` con `install.sh`, `avvia`, `xdccmule-servizio`, unità systemd, `LEGGIMI.txt`; `packaging/build_linux.sh` produce `dist/xdccmule-<versione>-linux.tar.gz`.
**Tech Stack:** Python ≥ 3.11 (asyncio, aiohttp), bash, systemd, apt, pip/venv.
**Spec:** `docs/superpowers/specs/2026-11-22-xdccmule-raspberry-design.md`

## Global Constraints
- Ramo `feature/raspberry` da `main` (0375f56). Suite `set -o pipefail; .venv/bin/pytest -q -W error; echo rc=$?` → rc=0; anche nel venv 3.11 `scratchpad/venv311` se presente.
- `core/` senza PySide6; testi italiani; niente rete esterna nei test; mai cartelle reali dell'utente (`~/Library/Application Support/xdccMule`, `~/.local/share/xdccmule`, `~/Downloads/xdccMule`); mai avviare l'app impacchettata; mai scaricare file veri da bot veri.
- Percorsi sul sistema di destinazione: programma `/opt/xdccmule` (venv), dati `/var/lib/xdccmule` (0700, utente `xdccmule`), download predefiniti `/srv/xdccmule`, configurazione `/etc/xdccmule.conf` (variabili shell `PORTA`, `CARTELLA`, `NOMI`), unità `/etc/systemd/system/xdccmule.service`, comando `/usr/local/bin/xdccmule-servizio`, porta predefinita 9999.
- Sistemi: Debian/Raspberry Pi OS con Python ≥ 3.11 e systemd; aarch64, x86_64, armv7l (armv6l: avviso, si prova). Altrimenti messaggio italiano e uscita prima di modificare il sistema.
- Unità: `User=xdccmule`, `Restart=on-failure`, `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=full` (mai `strict`), `ExecStart=/opt/xdccmule/avvia`.
- Testi: stato limite sessioni `"il server accetta poche connessioni dal tuo indirizzo: forse xdccMule è aperto anche su un altro dispositivo"`; SFTP mancante `"SFTP non disponibile su questo sistema"`; attesa dopo limite sessioni 300 s.
- Versione 1.6.0 (pyproject, spec PyInstaller, build_mac.sh, Leggimi, build_linux.sh legge la versione da pyproject).

## Review Focus
1. Rilanciare `install.sh` su un sistema già installato (aggiornamento) → coda, impostazioni, password e `/etc/xdccmule.conf` conservati; servizio riavviato (Task 3).
2. Sistema a 32 bit senza `cryptography` pronta → installazione completa con il resto, messaggio che dice cosa manca; il servizio parte (Task 3).
3. Due istanze sulla stessa rete IRC dallo stesso indirizzo (Mac + Raspberry) → stato chiaro sul limite sessioni, nessun martellamento del server (Task 1).
4. Arresto del servizio con una copia SMB bloccata → uscita in pochi secondi, file locale intatto (Task 2).
5. Una cartella di download non scrivibile dall'utente `xdccmule` → messaggio chiaro, non un servizio che si riavvia all'infinito (Task 3).

---

### Task 1: Limite di sessioni IRC riconosciuto
**Files:** Modify `src/xdccmule/core/downloads.py` (eventi `server_text`/`disconnected`, attese), eventualmente `core/irc/connection.py`; Tests `tests/test_downloads.py` o nuovo `tests/test_session_limit.py`.
**Produces:** testo del server o motivo di disconnessione che contiene (senza distinzione di maiuscole) `session limit`, `too many connections`, `too many sessions`, `too many clones` o `clone limit` → gli elementi di quella rete che falliscono per la perdita della connessione hanno come motivo il testo di limite sessioni della Global Constraints, attesa 300 s prima di ogni nuovo tentativo (al posto di 30/60/120), registro con il testo originale del server.
- [ ] Test (con le reti finte di `tests/fakes.py`): ERROR `Closing Link: … (Session limit exceeded)` durante la richiesta → stato con il testo italiano e attesa 300 s; un'altra rete non toccata; disconnessione normale → attese di sempre; il riconoscimento non scatta su testi dei bot. · FAIL · implementa · suite rc=0 · commit `feat: riconosce il limite di sessioni del server IRC`.

### Task 2: Copie più robuste (dettagli rimasti dal progetto 2)
**Files:** Modify `src/xdccmule/core/destinations.py`, `core/downloads.py` (`set_destination`), `core/uploads.py` se serve; Tests `tests/test_destinations.py`, `tests/test_uploads.py`.
**Produces:**
- SMB: `unstick()` e l'annullamento chiudono il socket sottostante (`shutdown` del socket grezzo della connessione smbprotocol) prima di `reset_connection_cache`, così un invio bloccato in `_sock_lock` esce subito; `Engine.stop()` con una copia SMB bloccata termina entro pochi secondi.
- Controllo "nessun dato": `put` riporta l'avanzamento a blocchi piccoli (≤ 16 KiB o a ogni scrittura riuscita) per tutti i backend, così una copia a 1 KB/s non viene interrotta; resta l'interruzione se per `STALL_TIMEOUT` non passa nessun byte.
- `set_destination(id, "locale")` con file locale mancante → `ValueError` italiano ("il file scaricato non c'è più sul disco: riscaricalo") e nessun campo cambiato; con file presente ripulisce tutti i campi della copia (`upload_failed`, `upload_temporary`, `upload_sent`, `upload_speed`, `remote_path`, `found_local` coerente, `error`).
- SFTP senza `asyncssh` importabile → `UploadError("SFTP non disponibile su questo sistema", temporary=False)` in prova e in copia (come già SMB senza smbprotocol).
- [ ] Test: SMB finto con invio che resta bloccato finché il socket non è chiuso → `unstick` lo sblocca entro 2 s; copia lenta finta (1 KiB/s per 3× `STALL_TIMEOUT` ridotto nel test) completata; nessun byte per `STALL_TIMEOUT` → errore temporaneo come oggi; `set_destination` nei due casi; import di asyncssh simulato mancante (`monkeypatch` di `sys.modules`) → messaggio. · FAIL · implementa · suite rc=0 · commit `fix: copie più robuste (SMB bloccato, copie lente, Copia su locale, SFTP mancante)`.

### Task 3: Pacchetto e installazione Linux
**Files:** Create `packaging/build_linux.sh`, `packaging/linux/install.sh`, `packaging/linux/avvia`, `packaging/linux/xdccmule-servizio`, `packaging/linux/xdccmule.service`, `packaging/linux/LEGGIMI.txt`, `packaging/linux/prova_docker.sh`; Tests `tests/test_linux_packaging.py`.
**Produces:**
- `bash packaging/build_linux.sh` → `dist/xdccmule-<versione>-linux.tar.gz` con cartella `xdccmule-<versione>/` contenente `install.sh`, `avvia`, `xdccmule-servizio`, `xdccmule.service`, `LEGGIMI.txt`, `xdccmule-<versione>-py3-none-any.whl` (da `.venv/bin/pip wheel . --no-deps`, niente rete).
- `sudo bash install.sh [--cartella DIR] [--porta N] [--nome NOME]... [--disinstalla [--elimina-dati]]`, idempotente; non root → messaggio; flusso come la spec (controlli sistema, apt `python3-venv python3-pip`, utente, cartelle con permessi, venv, `pip install <whl>[web]`, poi `sshkeys` tentato a parte; se `cryptography` non si installa: venv ricreato con `--system-site-packages` dopo `apt install python3-cryptography` e nuovo tentativo; poi prova `import asyncssh`, `import smbclient`, `import aiohttp` e riassunto di cosa manca; `aiohttp` mancante = errore bloccante); conf scritta solo se mancante o con le opzioni date (le altre chiavi conservate); `<hostname>.local` sempre fra i nomi; unità installata, `daemon-reload`, `enable --now` (o `restart` in aggiornamento); attende `GET http://127.0.0.1:<porta>/api/auth/state` 200 entro 60 s; stampa indirizzo LAN, codice di configurazione (se presente), comandi. Variabile nascosta `XDCCMULE_SENZA_SYSTEMD=1` per le prove in container: salta systemd e lancia `avvia` in background come utente `xdccmule`.
- Cartella non scrivibile o non creabile per `xdccmule` → errore chiaro dall'installatore; `avvia` controlla la cartella dei dati e esce con messaggio (l'unità ha `RestartSec=10`, `StartLimitBurst=5`).
- `avvia`: legge `/etc/xdccmule.conf` e fa `exec /opt/xdccmule/venv/bin/xdccmule-web --host 0.0.0.0 --port "$PORTA" --data-dir /var/lib/xdccmule --download-dir "$CARTELLA"` + `--allowed-host` per ogni nome.
- `xdccmule-servizio stato|codice|registro|riavvia|ferma|avvia|indirizzo` (italiano; `codice` = ultima riga `Codice di configurazione:` del journal dall'ultimo avvio, altrimenti "password già creata o non richiesta").
- `prova_docker.sh`: se Docker risponde, costruisce il tar ed esegue in `debian:bookworm` (arm64) e `--platform linux/arm/v7` l'installazione con `XDCCMULE_SENZA_SYSTEMD=1`, verifica 200 da `/api/auth/state`, rilancia per l'aggiornamento e controlla che i dati restino; altrimenti stampa "Docker non attivo: prova saltata" ed esce 0.
- [ ] Test pytest: `bash -n` su tutti gli script; `shellcheck` se presente (saltato altrimenti); `build_linux.sh` in una cartella temporanea produce il tar con i file attesi e la versione di pyproject; `avvia` con una conf finta e `xdccmule-web` sostituito da uno script che stampa gli argomenti → argomenti attesi (nomi ripetuti); unità con le direttive della Global Constraints; `install.sh` senza root → codice ≠ 0 e messaggio. · FAIL · implementa · suite rc=0 · `bash packaging/linux/prova_docker.sh` eseguita (o saltata con il messaggio) · commit `feat: installazione su Raspberry e Debian`.

### Task 4: Documenti e versione
README sezione "Raspberry e Debian" (requisiti, copia del pacchetto con `scp`, installazione, codice di configurazione, comandi, aggiornamento, disinstallazione, 32 bit e cosa può mancare, cartella su NAS montato con `RequiresMountsFor=` via `systemctl edit`, non tenere aperti insieme Mac e Raspberry sulla stessa rete IRC); `GUIDA.md` aggiornata; versione 1.6.0 ovunque; suite rc=0 (anche 3.11); `bash packaging/build_mac.sh` e `bash packaging/build_linux.sh` funzionano. Commit `docs: Raspberry e Debian, 1.6.0`.
