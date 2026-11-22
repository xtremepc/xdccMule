# xdccMule — installazione su Raspberry e Debian (progetto 3 di 4)

Data: 22/11/2026 · Approvato dall'utente ("ok va bene, procedi": pacchetto unico copiato a mano,
script unico per 32 e 64 bit) · Base: `main` (0375f56, 1.5.0)

## Perché
L'utente vuole xdccMule sempre acceso su un Raspberry (o un PC Debian) di casa, usato dal browser
sulla porta 9999, con i file sul disco o sul NAS. Installare deve essere un comando; dopo, il
programma riparte da solo a ogni accensione. Il progetto non è su GitHub: tutto viaggia in un file.

## Cosa
- **Pacchetto** `dist/xdccmule-<versione>-linux.tar.gz`, creato sul Mac da
  `bash packaging/build_linux.sh`: contiene il programma (wheel), `install.sh`, `LEGGIMI.txt`.
  L'utente lo copia (chiavetta o `scp`), lo estrae e lancia `sudo bash install.sh`.
- **Sistemi**: Raspberry Pi OS e Debian 12 o più recenti (Python ≥ 3.11, systemd), 64 bit
  (aarch64, x86_64) e 32 bit (armv7l/armv6l). Sistema troppo vecchio, senza systemd o non Debian
  → messaggio italiano chiaro e uscita prima di toccare qualcosa.
- **Cosa fa `install.sh`** (idempotente; rilanciarlo con un pacchetto nuovo = aggiornamento):
  1. pacchetti di sistema necessari via apt (python3-venv ecc.);
  2. utente di sistema `xdccmule` senza login; dati in `/var/lib/xdccmule` (0700), download in
     `/srv/xdccmule` (cartella scelta con `--cartella`, oppure chiesta in modo interattivo con quella
     come predefinita);
  3. ambiente Python in `/opt/xdccmule` con `xdccmule[web]` (+ `sshkeys` se si installa);
  4. servizio systemd `xdccmule.service` (avvio all'accensione, riavvio se cade, arresto pulito,
     registro nel journal), porta 9999 (`--porta` per cambiarla);
  5. avvia il servizio, aspetta che risponda e stampa: indirizzo da aprire
     (`http://<ip>:9999`), il **codice di configurazione** se la password non c'è ancora, i comandi utili.
- **32 bit / parti compilate mancanti**: si provano le parti già pronte (su Raspberry Pi OS
  pip usa piwheels); se manca `cryptography` si ripiega su quella del sistema
  (`python3-cryptography` di apt, ambiente con `--system-site-packages`); se ancora non basta per
  SFTP/SMB si installa il resto e si dice esattamente cosa non funzionerà ("SFTP non disponibile
  su questo sistema"): mai un'installazione lasciata a metà. Le destinazioni non disponibili
  rispondono con quel messaggio alla prova connessione e alla copia.
- **Comando di servizio** `xdccmule-servizio` (in `/usr/local/bin`): `stato`, `codice` (ultimo
  codice di configurazione dal journal, o "password già creata"), `registro` (segue il journal),
  `riavvia`, `ferma`, `avvia`, `indirizzo`.
- **Disinstallazione**: `sudo bash install.sh --disinstalla` toglie servizio, programma e utente,
  lascia dati e download; `--elimina-dati` toglie anche `/var/lib/xdccmule` (mai i download).
- **Nomi** (`--allowed-host`): IP, localhost e nome del computer sono già accettati; lo script
  aggiunge `<nome>.local` e accetta `--nome` ripetibile per altri (es. `raspberry.fritz.box`).
- **Configurazione** in `/etc/xdccmule.conf` (porta, cartella, nomi), letta dal servizio; un
  aggiornamento la conserva.
- **Dettagli rimasti dal progetto 2** (servono sul Raspberry acceso sempre):
  - una copia SMB bloccata dentro l'invio deve chiudersi subito all'arresto o all'interruzione
    (chiudere il socket sotto smbprotocol), non aspettare l'uccisione di systemd a 90 s;
  - "Copia su → Questo computer" con il file locale mancante non deve lasciare campi vecchi
    sulla riga (errore chiaro e stato coerente);
  - una copia lenta ma che avanza (anche 1 KB/s) non deve essere interrotta dal controllo
    "nessun dato da 60 s": conta il flusso dei byte, non i blocchi completati;
  - **limite di sessioni per indirizzo** (`session limit exceeded`, "too many connections"):
    riconosciuto, stato in italiano "il server accetta poche connessioni dal tuo indirizzo:
    forse xdccMule è aperto anche su un altro dispositivo" e attesa più lunga (5 minuti) prima
    di riprovare. Sul Raspberry è il caso tipico: app Mac e servizio aperti insieme in casa.
- **Documenti**: README sezione "Raspberry e Debian", `GUIDA.md` aggiornata, versione 1.6.0.

## Non obiettivi
Pacchetto .deb/apt, immagine SD pronta, Docker per l'utente, HTTPS, accesso da fuori casa,
montaggio automatico dei NAS nel sistema, sistemi non Debian (Fedora, Arch).

## Approcci
- **Pacchetto tar con wheel + script bash (scelto)**: niente GitHub né internet per il nostro codice
  (solo per le dipendenze da PyPI/piwheels/apt), aggiornamento = stesso comando, funziona su tutte
  le architetture perché il codice è Python puro.
- Pacchetto .deb: più "pulito" ma le dipendenze Python non sono in Debian alle versioni richieste.
- Scaricare da GitHub: il progetto non è pubblicato; pubblicarlo è una scelta dell'utente.

## Decisioni sul come
- Servizio con protezioni che non impediscono di scegliere un'altra cartella dalle Impostazioni:
  `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=full` (non `strict`); una cartella diversa deve
  essere scrivibile dall'utente `xdccmule` (lo script la prepara se data con `--cartella`, il README
  spiega il caso di una cartella scelta dopo).
- Prove: test pytest per le parti Python; `shellcheck` sugli script se disponibile; prova vera in
  Docker (Debian 12 arm64 come un Raspberry a 64 bit; armv7 emulato) quando Docker è acceso,
  saltata altrimenti con un messaggio. Lo script ha un'opzione nascosta per le prove senza systemd.
- Lasciato al costruttore: come rilevare il sistema, testo esatto dei messaggi, struttura interna
  degli script.

## Scelte fatte dopo la lettura del revisore (mie, correggibili)
- **armv6l** (Pi Zero/1): non garantito; lo script avvisa e prova con le stesse regole.
- **Modalità ridotta**: dopo pip, lo script prova `import asyncssh` e `import smbclient` con il Python
  dell'ambiente; quello che fallisce è segnalato a fine installazione. Nel motore gli import sono già
  pigri: SMB risponde già "SMB non disponibile: manca il componente smbprotocol"; SFTP va reso
  uguale ("SFTP non disponibile su questo sistema") sia in prova connessione sia in copia.
  bcrypt (`sshkeys`) è tentato a parte: se manca, si perde solo l'uso di chiavi OpenSSH cifrate.
- **`/etc/xdccmule.conf`**: file di variabili shell (`PORTA`, `CARTELLA`, `NOMI`, separati da spazio);
  il servizio lancia uno script `/opt/xdccmule/avvia` che lo legge e fa `exec xdccmule-web --host 0.0.0.0
  --port … --data-dir /var/lib/xdccmule --download-dir … --allowed-host …` (una per nome). Nessuna
  modifica a `__main__.py` per la configurazione.
- **Cartella**: `--download-dir` è solo il valore predefinito; quella scelta in Impostazioni resta
  prioritaria (come oggi). Rilanciare senza `--cartella` mantiene il valore del file di configurazione.
  Per un NAS montato nel sistema il README suggerisce `RequiresMountsFor=` con un override; lo
  script non lo aggiunge da solo.
- **Codice di configurazione**: il server lo stampa già (`Codice di configurazione: NNNNNN`) e ne
  genera uno nuovo a ogni avvio finché la password non c'è; `xdccmule-servizio codice` prende
  l'ultima riga del journal dall'avvio corrente. "Risponde" = `GET http://127.0.0.1:<porta>/api/auth/state`
  con 200 entro 60 s.
- **Costruzione**: `build_linux.sh` usa il `.venv` di sviluppo (`pip wheel . --no-deps`), niente rete.
- I quattro dettagli rimasti dal progetto 2 sono compiti del piano con le loro prove.
