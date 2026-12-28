<p align="center"><img src="docs/icona.png" alt="Icona di xdccMule" width="112"></p>

<h1 align="center">xdccMule</h1>

<p align="center">Client XDCC per cercare e scaricare pacchetti dai bot delle reti IRC, con interfaccia in stile eMule.<br>
Per Mac, da browser (anche dal telefono), su Android e su Raspberry / Debian.</p>

**[English](#english)** · [Documentazione tecnica](docs/SVILUPPO.md) · [Guida rapida](GUIDA.md)

## Download

Versione **1.7.1**. xdccMule non è pubblicato su [xtremepc.it/download](https://xtremepc.it/download): i pacchetti si scaricano da GitHub.

| Piattaforma | File | Note |
|---|---|---|
| Mac (Apple Silicon) | **[xdccMule-1.7.1-arm64.dmg](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1-arm64.dmg)** | App non firmata: vedi [Prima apertura](#prima-apertura) |
| Android 10 o successivo, 64 bit | **[xdccMule-1.7.1.apk](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1.apk)** | Provata solo su emulatore Android 15 |
| Raspberry / Debian | **[xdccmule-1.7.1-linux.tar.gz](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccmule-1.7.1-linux.tar.gz)** | Si installa con `sudo bash install.sh`; non ancora provato su Linux vero |

Tutti i pacchetti: [ultima versione](https://github.com/xtremepc/xdccMule/releases/latest). **Il repository è privato**: i link funzionano solo per chi ha fatto l'accesso a GitHub con un account autorizzato.

![App per Mac: novità, ricerca e download da più fonti](docs/schermate/app-mac.gif)

Schermate registrate in modalità dimostrativa: titoli, reti, bot e download sono inventati.

## Funzionalità

**Ricerca**
- Ricerca su tutte le liste dei bot delle reti IRC in una volta sola; ogni ricerca si apre in una scheda propria (chiudere una scheda in corso annulla la ricerca).
- Filtri per rete, categoria e nome del file; cronologia delle ricerche; colonne mostrabili o nascondibili.
- Colonna "Fonti": quanti bot offrono lo stesso file (stesso nome e dimensione) e in quanti gruppi; i file offerti da più gruppi sono in grassetto.
- Icone per tipo di file (video, audio, archivio, documento, programma), dimensioni leggibili, stati vuoti chiari.
- Doppio click per scaricare; "Scarica" per più file selezionati.

**Novità**
- Elenco dei titoli recenti per categoria (con il numero di titoli); doppio click su un titolo = ricerca in una nuova scheda.
- Indirizzo delle novità modificabile in Impostazioni.

**Download**
- Coda con barra a pezzi (parti arrivate, in arrivo, mancanti), velocità, tempo mancante e stato.
- **Download da più fonti**: i pezzi dello stesso file arrivano da più bot insieme (da 1 a 5 fonti, regolabile), con controllo dei 64 KB di sovrapposizione fra pezzi e scarto delle fonti che non concordano.
- Pannello delle fonti del download selezionato: pezzo per pezzo bot, canale, stato e velocità.
- Ripresa dei trasferimenti interrotti e della coda all'avvio; nuovi tentativi automatici dopo un errore.
- Download contemporanei da 1 a 10, limite di velocità totale, cartella di destinazione per ogni download, sottocartella per categoria.
- Notifica e suono al completamento.

**Archivio**
- Archivio di reti e canali con le liste dei bot; verifica delle liste raggiungibili e attivazione o disattivazione di ognuna.
- Database di liste incluso (13 liste funzionanti al 27/12/2026); si può importare un `DataBase.db`.

**Destinazioni di rete (versione web)**
- Copia dei file completati su un NAS o su un server: SMB, SFTP (password o chiave privata) e FTP / FTPS.
- Prova connessione, impronta del server da approvare, controllo della dimensione prima del nome definitivo, nuovi tentativi, "Riprova copia" e "Copia su…".

**Versione web, Android e Raspberry**
- Stesso motore dell'app, comandato dal browser del telefono o del PC; accesso con codice di configurazione e password (30 giorni di sessione).
- App Android che avvia il motore sul telefono, con notifica fissa e pulsante Esci.
- Installer per Raspberry Pi / Debian: servizio sempre acceso con il comando `xdccmule-servizio`.
- Modalità dimostrativa (`xdccmule-web --demo`) con dati finti, senza rete.

**Aspetto e impostazioni**
- Barra grande con le pagine Novità, Cerca, Download, Archivio, Registro, Impostazioni; barra di stato con velocità, download attivi, reti collegate e liste raggiunte.
- Tema come il sistema, chiaro o scuro; impostazioni a schede (Download, Al termine, Rete, Aspetto); nick IRC, timeout di ricerca e attesa del bot regolabili.
- Registro con le righe di log dell'app.

## Altre schermate

**App per Mac**

| Novità | Ricerca | Download e fonti |
|---|---|---|
| ![Novità](docs/schermate/mac-novita.png) | ![Ricerca](docs/schermate/mac-ricerca.png) | ![Download](docs/schermate/mac-download.png) |

**Versione web, dal computer**

| Ricerca | Download e fonti |
|---|---|
| ![Ricerca](docs/schermate/web-ricerca.png) | ![Download](docs/schermate/web-download.png) |

**Dal telefono** (la pagina usata dall'app Android)

<img src="docs/schermate/telefono-novita.png" alt="Novità dal telefono" width="220"> <img src="docs/schermate/telefono-ricerca.png" alt="Ricerca dal telefono" width="220"> <img src="docs/schermate/telefono-download.png" alt="Download dal telefono" width="220">

## Requisiti

- Mac: macOS su Apple Silicon.
- Android: 10 o successivo, telefono a 64 bit.
- Raspberry / Debian: Debian 12 "Bookworm" o successivo, Python 3.11 o successivo.
- Dai sorgenti: Python 3.11 o successivo.

## Prima apertura

L'app per Mac non è firmata, quindi macOS la blocca la prima volta: trascinala in Applicazioni, aprila, poi vai in Impostazioni di Sistema → Privacy e sicurezza, in fondo premi "Apri comunque" accanto a "xdccMule è stato bloccato" e conferma. Serve una volta sola. Le istruzioni sono anche nel file "Leggimi prima" dentro il .dmg.

Su Android l'APK non viene dal Play Store: all'installazione il telefono chiede di consentire l'installazione da quella app (vedi [documentazione](docs/SVILUPPO.md#android)).

## Responsabilità sui contenuti

xdccMule è solo un client: non ospita né distribuisce file. Ciò che scarichi è sotto la tua responsabilità: verifica di averne il diritto, nel rispetto del diritto d'autore e delle leggi del tuo Paese.

## Licenza

© 2026 Xtreme Pc s.a.s. di Ferrero Carlo & C. Icone dell'interfaccia: [icons8 flat-color-icons](https://github.com/icons8/flat-color-icons), licenza MIT.

## Per sviluppatori

```
python3 -m venv .venv && .venv/bin/pip install -e '.[dev,desktop,web]' && .venv/bin/python -m xdccmule
.venv/bin/pytest -q
bash packaging/build_mac.sh      # app e .dmg per macOS
bash packaging/build_android.sh  # APK
bash packaging/build_linux.sh    # pacchetto per Raspberry / Debian
```

Versione web: `.venv/bin/pip install -e '.[web]'` e poi `.venv/bin/xdccmule-web`. Tutti i dettagli (versione web, Raspberry, Android, destinazioni di rete, impostazioni, prove eseguite) sono in [docs/SVILUPPO.md](docs/SVILUPPO.md).

## English

XDCC client (Python / PySide6) to search for and download packs from the bots of IRC networks. It manages an archive of networks and channels, searches all the bot lists at once and keeps a download queue that resumes interrupted transfers.

- **Multi-source downloads:** pieces of the same file come from several bots at the same time.
- **eMule-like interface:** news, search tabs, a download queue with piece bars and a sources panel.
- **Desktop app** for Mac, plus a **web version** to control it from a phone or PC.
- **Android app**, and an **installer for Raspberry Pi / Debian** (not yet tested on a real Linux system).
- **Network destinations:** finished files can be copied to SMB, SFTP or FTP(S) servers.

The interface and the rest of this documentation are in Italian. Packages (Mac .dmg, Android .apk, Linux .tar.gz) are on the [latest release](https://github.com/xtremepc/xdccMule/releases/latest) page; the repository is private, so the links work only for authorized GitHub accounts. xdccMule is not listed on xtremepc.it.
