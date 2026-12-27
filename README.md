# xdccMule

Client XDCC desktop (Python / PySide6) per cercare e scaricare pacchetti dai bot delle reti IRC.
Gestisce un archivio di reti e canali, ricerca su tutte le liste dei bot, coda di download
con ripresa dei trasferimenti interrotti.

**[English](#english)**

## Scarica

Versione **1.7.1**:

- **[Scarica per Mac (.dmg)](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1-arm64.dmg)**: Apple Silicon, 46 MB.
  L'app non è firmata: vedi [Primo avvio](#primo-avvio-dellapp-non-firmata).
- **[Scarica per Android (.apk)](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1.apk)**: Android 10 o successivo,
  64 bit, 45 MB. Vedi [Android](#android).

Tutti i pacchetti: [ultima versione](https://github.com/xtremepc/xdccMule/releases/latest). Il repository è privato: per scaricare serve
aver fatto l'accesso a GitHub con un account autorizzato.

## Schermate

Registrate in modalità dimostrativa: titoli, reti, bot e download sono inventati.

**App per Mac**

![App per Mac: novità, ricerca e download da più fonti](docs/schermate/app-mac.gif)

**Versione web, dal computer**

![Versione web: novità, ricerca e download da più fonti](docs/schermate/web.gif)

**Versione web, dal telefono** (la stessa pagina usata dall'app Android)

<img src="docs/schermate/telefono.gif" alt="Versione web dal telefono: novità, ricerca e download" width="300">

## English

XDCC client (Python / PySide6) to search for and download packs from the bots of IRC networks.
It manages an archive of networks and channels, searches all the bot lists at once and keeps a
download queue that resumes interrupted transfers.

- **Multi-source downloads:** pieces of the same file come from several bots at the same time.
- **eMule-like interface:** news, search tabs, a download queue with piece bars and a sources panel.
- **Desktop app** for Mac, plus a **web version** to control it from a phone or PC.
- **Android app**, and an **installer for Raspberry Pi / Debian** (not yet tested on a real Linux system).
- **Network destinations:** finished files can be copied to SMB, SFTP or FTP(S) servers.

The interface and the rest of this documentation are in Italian.

**Download (version 1.7.1)**

- **[Download for Mac (.dmg)](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1-arm64.dmg)**: Apple Silicon, 46 MB.
  The app is not signed.
- **[Download for Android (.apk)](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1.apk)**: Android 10 or later,
  64-bit, 45 MB. Tested only on an Android 15 emulator.

All packages: [latest release](https://github.com/xtremepc/xdccMule/releases/latest). This repository is private: to download you must be
signed in to GitHub with an authorized account.

The animated screenshots above were recorded in demo mode: titles, networks, bots and downloads
are made up.

## Novità della 1.7.1

- **Liste aggiornate.** Il database incluso veniva da GlobalFind (maggio 2019) e 44 liste su 53
  non esistevano più (siti cancellati, account Altervista sospesi, server spenti). Ora contiene
  le 13 liste che rispondono al 27/12/2026, con i nuovi indirizzi di #GlobaL-CreW e #Doublevi e i
  canali #UnIvErSo-StELLaTo e #Globalworld su GlobalIRC.
- **Più risultati da alcune liste.** I pack con numero oltre #99999 venivano scartati e le
  dimensioni scritte con lo spazio ("791 MB") lette male.
- **Chi aveva già xdccMule:** l'archivio esistente non cambia da solo. In Archivio usa
  "Verifica liste" e poi disattiva quelle in errore. Per le liste nuove importa il `DataBase.db`
  incluso nei sorgenti (`src/xdccmule/resources/DataBase.db`): aggiunge #UnIvErSo-StELLaTo e
  #Globalworld su GlobalIRC, ma non cambia l'indirizzo dei canali che hai già, quindi in GlobalIRC
  correggi a mano #GlobaL-CreW (`http://62.210.211.31/listaglobal/scripts.php`) e #Doublevi
  (`http://www.doublevilist.wklm.it/scripts.php`) e riattivali.

## Novità della 1.3

Aspetto più vicino a eMule:

- Barra grande in alto con le pagine Novità, Cerca, Download, Archivio, Registro, Impostazioni
  (icone grandi con il testo sotto; la pagina attiva resta evidenziata).
- **Cerca**: ogni ricerca si apre in una scheda propria (si può chiudere; chiudere una scheda in
  corso annulla quella ricerca); i filtri per rete, categoria e nome valgono per la scheda corrente.
- **Download**: la coda ha una barra a pezzi (quali parti del file sono arrivate, in arrivo o
  mancanti) e, sotto, il pannello delle fonti del download selezionato (pezzo per pezzo: bot,
  canale, stato, velocità).
- Icone per tipo di file (video, audio, archivio, documento, programma) in risultati e coda.
- Barra di stato in basso: velocità, download attivi, reti collegate, liste raggiunte.
- **Novità**: l'elenco dei titoli recenti per categoria; il doppio click su un titolo apre una
  ricerca. Le novità arrivano da xdccmule.org (`http://xdccmule.org/news.php`); l'indirizzo si
  cambia in Impostazioni → scheda Rete → "Indirizzo delle novità" (vuoto = quello predefinito).

## Versione web

Oltre all'app per Mac, xdccMule si può usare da browser: un servizio (senza Qt) gira su un
computer di casa e lo comandi dal telefono o dal PC. Stesso motore dell'app, ma dati propri:
impostazioni, coda e archivio stanno nella cartella `--data-dir` (predefinita
`~/.local/share/xdccmule`), separata da quella dell'app per Mac
(`~/Library/Application Support/xdccMule`): le due versioni non condividono coda, archivio né
impostazioni.

Serve Python 3.11 o successivo (va bene quello di Raspberry Pi OS / Debian 12 "Bookworm").

**Installazione dai sorgenti** (in un ambiente virtuale):

```
python3 -m venv .venv
.venv/bin/pip install -e '.[web]'
```

**Avvio:**

```
.venv/bin/xdccmule-web
```

Opzioni (tutte facoltative):

- `--host`: indirizzo di ascolto (predefinito `0.0.0.0`, cioè raggiungibile dalla rete di casa).
- `--port`: porta (predefinita `9999`).
- `--data-dir`: cartella di impostazioni, coda e archivio (predefinita `~/.local/share/xdccmule`).
- `--download-dir`: cartella dei download (predefinita `~/Downloads/xdccMule`).
- `--allowed-host NOME`: un nome con cui raggiungi il server (per esempio `nas.casa`) oltre a IP,
  `localhost` e al nome del computer; si può ripetere. Gli altri nomi sono rifiutati.

**Primo avvio.** Il servizio stampa nel registro un *codice di configurazione* di sei cifre
(`Codice di configurazione: 123456`). Apri la pagina, inserisci il codice e crea la password
(almeno 6 caratteri). Il codice serve una volta sola, finché la password non esiste.

**Dal telefono o dal PC di casa.** Apri `http://<indirizzo-del-computer>:9999`: l'indirizzo è
scritto nel registro all'avvio ("dagli altri dispositivi di casa: ..."). Dopo l'accesso il
browser resta collegato per 30 giorni; cambiare la password scollega tutti gli altri browser.

**Esci.** Il pulsante "Esci" scollega solo il browser da cui lo premi: gli altri restano
collegati (per scollegarli tutti cambia la password).

**Password dimenticata.** Ferma il servizio, apri `settings.json` nella cartella dati e togli la
riga `"web_password_hash": "..."` (oppure metti `""` come valore), poi riavvia: nel registro
compare un nuovo codice di configurazione (`Codice di configurazione: 123456`) e la pagina chiede
di creare una password nuova. Coda, archivio e impostazioni restano come sono.

**Password sì/no.** In Impostazioni si può disattivare la richiesta di password (solo se la rete
di casa è fidata: chiunque la raggiunga potrà usare e cambiare tutto) e riattivarla. Per
cambiare l'impostazione serve la password attuale; la pagina avverte dei rischi. Senza password
anche le password NickServ salvate nell'archivio sono visibili a chiunque sia collegato alla rete
di casa.

**Le cartelle.** Impostazioni, coda e archivio stanno nella cartella dati (`--data-dir`); i file
scaricati nella cartella dei download (`--download-dir`, modificabile anche dalle Impostazioni).
Una cartella dati la usa un solo xdccMule alla volta: all'avvio il motore prende il lock
`engine.lock` e, se un altro xdccMule (un secondo servizio o l'app per Mac) la sta già usando, il
servizio esce con il messaggio "Un altro xdccMule sta usando questa cartella dati: ...". Non
indicare come `--data-dir` la cartella dell'app per Mac mentre l'app è aperta (e in generale
meglio non condividerla: le due versioni salverebbero a turno sopra la stessa coda).

**Sicurezza.** Pensato solo per la rete di casa: la connessione è in chiaro (HTTP, niente HTTPS),
quindi la password viaggia non cifrata nella rete locale. **Non esporre la porta a Internet**
(niente inoltro di porte sul router, niente tunnel pubblici). Il servizio rifiuta nomi di host
sconosciuti e richieste da altri siti, limita i tentativi di accesso sbagliati e non mostra mai
la password.

**Per provarlo senza rete:** `xdccmule-web --demo` usa dati finti in cartelle temporanee e ascolta
solo su `127.0.0.1`. Con `--demo` le opzioni `--data-dir` e `--download-dir` accettano solo
cartelle vuote (o nuove).

**Senza l'app desktop.** Con la sola installazione `'.[web]'` il comando `xdccmule` (l'app con
finestre) avvisa che manca la versione desktop: si installa con `pip install -e '.[desktop]'`.

Per tenerlo sempre acceso su un Raspberry o un PC Debian, come servizio che parte da solo, vedi
la sezione seguente.

## Raspberry e Debian

xdccMule web si installa come servizio su Raspberry Pi OS o Debian con un solo comando: parte a
ogni accensione, riparte se cade e lo usi dal browser sulla porta 9999.

**Requisiti.** Raspberry Pi OS o Debian 12 "Bookworm" o più recenti (Python 3.11 o successivo,
systemd), 64 bit (aarch64, x86_64) o 32 bit (armv7l). Raspberry di prima generazione e Zero
(armv6l): non garantiti, lo script avvisa e prova. Durante l'installazione serve internet (per i
pacchetti di sistema e le parti di Python); il programma viaggia nel pacchetto.

**Il pacchetto.** Sul Mac, dalla radice del progetto:

```
bash packaging/build_linux.sh
```

crea `dist/xdccmule-1.7.1-linux.tar.gz` (dentro: `install.sh`, il programma, `LEGGIMI.txt`).
Copialo sul Raspberry con una chiavetta o con `scp`:

```
scp dist/xdccmule-1.7.1-linux.tar.gz pi@raspberrypi.local:
```

**Installazione**, sul Raspberry:

```
tar xzf xdccmule-1.7.1-linux.tar.gz
cd xdccmule-1.7.1
sudo bash install.sh
```

La prima volta chiede la cartella dei download (predefinita `/srv/xdccmule`). Opzioni:
`--cartella DIR` (non in `/usr`, `/boot`, `/efi`, `/etc`: per il servizio sono di sola
lettura; né in `/opt/xdccmule` o `/var/lib/xdccmule`, che la disinstallazione cancella), `--porta N` (da 1024 a 65535, predefinita 9999), `--nome NOME` (ripetibile) per un
altro nome con cui apri la pagina, per esempio `raspberry.fritz.box`; IP, `localhost`, il nome
del computer e `<nome>.local` sono già accettati.

**Codice di configurazione.** Alla fine lo script stampa l'indirizzo da aprire
(`http://<ip>:9999`) e il codice di configurazione: la pagina lo chiede la prima volta per creare
la password. Se lo perdi: `sudo xdccmule-servizio codice` (ogni riavvio, finché la password non
c'è, ne genera uno nuovo).

**Comandi** (`xdccmule-servizio`, in `/usr/local/bin`):

- `xdccmule-servizio stato`: è in funzione?
- `sudo xdccmule-servizio codice`: il codice di configurazione (o "password già creata").
- `sudo xdccmule-servizio registro`: segue il registro (Ctrl+C per uscire).
- `sudo xdccmule-servizio riavvia`, `ferma`, `avvia`.
- `xdccmule-servizio indirizzo`: l'indirizzo da aprire nel browser.

**Dove sono le cose.** Programma in `/opt/xdccmule`, impostazioni, coda e archivio in
`/var/lib/xdccmule` (solo per l'utente `xdccmule`, con cui gira il servizio), download in
`/srv/xdccmule` (o la cartella scelta), porta, cartella e nomi in `/etc/xdccmule.conf`
(`PORTA`, `CARTELLA`, `NOMI`; dopo una modifica a mano `sudo xdccmule-servizio riavvia`). Quando
lo script riscrive il file tiene solo queste tre righe. Se dalle Impostazioni scegli un'altra
cartella dei download, deve essere scrivibile dall'utente `xdccmule`
(`sudo chown xdccmule: /percorso/cartella`).

**Aggiornamento.** Costruisci il pacchetto nuovo, copialo, estrailo e rilancia
`sudo bash install.sh` dalla sua cartella: dati, password, coda e impostazioni restano. Il
programma nuovo si prepara accanto a quello in uso e lo sostituisce solo se è completo e
risponde: se l'aggiornamento non riesce resta la versione di prima.

**Disinstallazione.** `sudo bash install.sh --disinstalla` toglie servizio, programma e utente e
lascia dati e download; con `--elimina-dati` toglie anche `/var/lib/xdccmule` e
`/etc/xdccmule.conf`. I download non vengono mai cancellati.

**32 bit e cosa può mancare.** Su Raspberry Pi OS pip prende le parti già pronte da piwheels.
Dove mancano (per esempio Debian 12 a 32 bit) e `cryptography` non si compila, lo script usa
quella del sistema (`python3-cryptography`): va bene per SMB, ma è troppo vecchia per l'asyncssh
recente, quindi SFTP può restare non disponibile. A fine installazione lo script elenca cosa non
funziona ("SFTP non disponibile su questo sistema"); il resto funziona e le destinazioni mancanti
rispondono con quel messaggio alla prova connessione e alla copia. Senza `bcrypt` non si usano
solo le chiavi SSH cifrate in formato OpenSSH.

**NAS montato nel sistema.** Se i download vanno su una condivisione montata (per esempio in
`/etc/fstab`), montala con `uid=xdccmule` e fai aspettare il montaggio al servizio:

```
sudo systemctl edit xdccmule
```

e scrivi

```
[Unit]
RequiresMountsFor=/mnt/nas
```

In alternativa usa le destinazioni "Copia su" (SMB, SFTP, FTP) dalle Impostazioni.

**Mac e Raspberry insieme.** Non tenere aperti nello stesso momento l'app per Mac e il servizio
sul Raspberry collegati alla stessa rete IRC: molti server accettano poche connessioni dallo
stesso indirizzo (in casa escono tutti con lo stesso IP) e rifiutano le altre. xdccMule lo
riconosce ("il server accetta poche connessioni dal tuo indirizzo: forse xdccMule è aperto anche
su un altro dispositivo") e riprova dopo 5 minuti, ma intanto quella rete resta scollegata.

## Android

xdccMule gira anche sul telefono, in verticale: dentro l'app ci sono lo stesso motore e la stessa
pagina della versione web, raggiungibile solo dal telefono stesso (`127.0.0.1`, con una chiave
nuova a ogni avvio: niente password da creare, nessun altro dispositivo può entrare). Il telefono
si collega a IRC da solo, anche a schermo spento, senza un computer acceso. Dati propri: coda,
archivio e impostazioni non sono condivisi con l'app per Mac né con il Raspberry.

**Requisiti.** Android 10 o successivo, telefono a **64 bit** (ARM64: quasi tutti i telefoni dal
2017). Sui telefoni a 32 bit l'app non si installa.

**Costruire l'APK**, sul Mac (serve Android Studio con l'SDK Android 36 e i build-tools):

```
bash packaging/build_android.sh
```

crea `dist/xdccMule-1.7.1.apk`. La prima volta crea anche la chiave di firma in
`~/.xdccmule-android` (`firma.jks` e `firma.properties`) e poi la riusa. **Fai una copia di
questa cartella** (chiavetta, disco di backup): senza la stessa chiave gli APK futuri non si
installano sopra quello vecchio, e per aggiornare bisognerebbe disinstallare l'app perdendo coda e
impostazioni. Lo script non crea mai una chiave nuova se trova quella vecchia incompleta.

**Copiare l'APK sul telefono**, in uno di questi modi:
- con il cavo USB: copia il file nella cartella Download del telefono (sul Mac serve un programma
  come Android File Transfer o OpenMTP);
- con un servizio cloud (Google Drive, iCloud Drive…) o mandandolo a te stesso, poi aprilo dal
  telefono;
- con `adb install dist/xdccMule-1.7.1.apk` (debug USB attivo nelle Opzioni sviluppatore).

**Installare.** Apri il file `.apk` dal telefono. Android chiede di consentire l'installazione da
fonti sconosciute all'app con cui l'hai aperto (File, Chrome, Drive…): consentila, torna indietro
e premi Installa. Play Protect può avvisare che l'app non è nota: scegli di installarla comunque.

**Permessi.** Al primo avvio l'app chiede di mostrare le notifiche (Android 13 e successivi):
consentilo, è la notifica che tiene acceso xdccMule. Se lo rifiuti xdccMule funziona lo stesso,
ma la notifica e il suo pulsante **Esci** non si vedono: per spegnerlo togli l'app dalle recenti
(si ferma da sola dopo un minuto senza niente in corso) o fermala da Impostazioni → App →
xdccMule → Forza interruzione; puoi riattivare le notifiche da lì. Su Android 10 chiede anche
l'accesso ai file, per scrivere nella cartella Download, e il motore parte solo dopo la risposta:
se lo rifiuti la pagina lo dice, e **Riprova** lo chiede di nuovo (se Android non mostra più la
richiesta, consentilo da Impostazioni → App → xdccMule → Autorizzazioni).

Nell'app non c'è la password né la scheda **Accesso web** delle impostazioni: la pagina risponde
solo sul telefono stesso (127.0.0.1) e solo all'app, con una chiave nuova a ogni avvio.

**La notifica fissa.** Mentre xdccMule è acceso resta una notifica "xdccMule · in attesa" (o
"xdccMule · 2 download in corso · 1.2 MB/s"). Con Home o Indietro l'app va in secondo piano ma
**il motore resta acceso** e la notifica resta "in attesa", finché premi **Esci** nella notifica o
togli l'app dalle app recenti. Esci salva la coda e chiude tutto (con una copia sul NAS in corso
può volerci un po': la notifica dice "chiusura in corso…"). Tolta dalle recenti, con niente in
corso o in coda, si ferma da sola dopo un minuto; con download in corso continua fino alla fine.
Mentre scarica il telefono non si addormenta.

**Dove finiscono i file.** Nella cartella **Download/xdccMule** del telefono: compaiono subito
nelle app File, Galleria e nei lettori. Le destinazioni di rete (NAS) funzionano come nella
versione web: il file viene copiato e, se non chiedi di tenerlo, tolto dal telefono.

**Aggiornare.** Costruisci il nuovo APK (con la stessa chiave), copialo e aprilo: Android lo
installa sopra il vecchio e coda, archivio e impostazioni restano. Prima premi Esci nella notifica.
Non disinstallare per aggiornare: disinstallando si perdono coda, archivio e impostazioni, e i file
restano in Download/xdccMule ma da Android 11 l'app nuova non può più riprendere né sovrascrivere
quelli a metà (per Android sono file di un'altra app): cancellali o rinominali a mano.

**Ottimizzazione della batteria.** Alcuni produttori (Xiaomi, Huawei, Samsung, Oppo, OnePlus…)
chiudono le app in secondo piano anche con la notifica fissa. Se i download si fermano a schermo
spento, apri Impostazioni → App → xdccMule → Batteria e scegli "Senza restrizioni" (o togli
l'ottimizzazione); su alcuni telefoni serve anche consentire l'avvio automatico o "bloccare" l'app
nelle recenti. Indicazioni per marca su [dontkillmyapp.com](https://dontkillmyapp.com).

**Se non parte.** La pagina mostra l'errore con il pulsante **Riprova**, e la notifica sparisce.
Se la cartella Download non è scrivibile, l'errore lo dice con il percorso. Se in Impostazioni →
Download hai scelto un'altra cartella e quella non è scrivibile, l'app parte lo stesso (per
poterla cambiare) e la pagina Log lo dice con il percorso.

**Telefono e altri insieme.** Come per Mac e Raspberry: non tenere collegati alla stessa rete IRC
nello stesso momento il telefono e gli altri, il server potrebbe rifiutare la seconda connessione.

## Destinazioni di rete

Con la versione web i download completati si possono copiare su un NAS o su un server, oltre
che tenerli sul disco del computer. Si gestiscono in Impostazioni → Destinazioni.

**Tipi e campi.** "Questo computer" (la cartella dei download) c'è sempre. In più:
- **SMB** (condivisioni di Windows, Mac, Synology, QNAP...): server, porta (445), condivisione,
  cartella, utente, password, dominio (facoltativo).
- **SFTP** (SSH): server, porta (22), cartella, utente, password oppure chiave privata (PEM o
  OpenSSH, anche con passphrase; una chiave OpenSSH *con passphrase* richiede il componente
  `bcrypt`, vedi **Dipendenze**). I server che hanno solo certificati SSH come chiave del server
  non sono supportati ("il server usa certificati SSH"): serve una chiave del server normale.
- **FTP**: server, porta (21), cartella, utente (vuoto = anonimo), password, e la casella
  "Connessione cifrata (FTPS)".

**AFP non c'è**: Apple l'ha abbandonato; sul NAS usa SMB.

**Prova connessione.** Si collega, crea la cartella se manca, scrive e cancella un file di prova.
La prova non salva nulla. Per SFTP e FTPS un server mai visto non è creduto in silenzio: la
pagina mostra la sua **impronta** (SFTP: quella della chiave del server; FTPS: quella del
certificato, entrambe SHA256) e il pulsante **«Fidati di questo server»**. L'impronta è
un identificativo del server: confrontala con quella che il NAS mostra da solo (in genere nelle
impostazioni di sicurezza o dei certificati del NAS; per SFTP con `ssh-keygen -lf` sul file
della chiave pubblica del server, di solito `/etc/ssh/ssh_host_ed25519_key.pub`). Se coincide,
premi «Fidati»: l'impronta viene salvata e da quel momento le copie vanno solo a quel server. Se
l'impronta cambia, la copia si ferma ("l'impronta del server è cambiata") prima di mandare la
password. Un FTPS con certificato regolare (di una CA) non richiede nulla.

**Quale destinazione.** In Impostazioni si sceglie quella predefinita ("Imposta come
predefinita"). Con «Chiedi la cartella…» attivo e almeno due destinazioni, a ogni download si
può scegliere dove copiarlo.

**Cosa succede ai file.** Il file viene scaricato sempre sul disco locale, per intero: sul
disco del computer (per esempio la scheda SD di un Raspberry) serve spazio libero per tutto il
file, anche se poi finisce sul NAS. Finito, viene copiato sulla destinazione con un nome
provvisorio (`.parte-xdccmule`), si controlla che la dimensione remota sia uguale e solo allora
prende il nome definitivo (mai sopra un file esistente: in caso di nome già usato diventa
"nome (1)"). Con "Una sottocartella per categoria" la stessa sottocartella (per esempio
`Serie TV`) viene creata anche sulla destinazione. Dopo la verifica il file locale viene
cancellato, salvo che la destinazione abbia "Tieni anche una copia sul disco locale"; un file
che era già nella cartella dei download prima del download (stesso nome e stessa dimensione)
viene copiato e lasciato dov'era, mai cancellato. Durante la copia la barra è viola
("copia N%"); al massimo due copie alla volta, le altre aspettano ("copia su NAS: in attesa").

**Server FTP senza SIZE.** Per controllare la dimensione remota si usa il comando SIZE, se
manca MLST, se manca anche quello l'elenco della cartella. Se il server non ne offre nessuno, la
copia vale solo se il trasferimento si è chiuso con "226" (completo) e i byte inviati sono
quanti quelli del file; altrimenti si ferma con "il server FTP non permette di verificare la
dimensione". Su FTP il nome definitivo si dà con un rinomina (RNTO) dopo aver controllato che
il nome sia libero: se nello stesso istante un altro programma crea un file con lo stesso nome
nella stessa cartella, alcuni server lo sovrascrivono (xdccMule non lo può impedire su FTP).

**Errori.** Se la copia fallisce la barra diventa rossa ("copia non riuscita"), il file locale
resta e il motivo è nel dettaglio. Gli errori temporanei (server spento, rete) si ritentano da
soli; **Riprova copia** compare per ogni copia non riuscita, anche mentre si aspetta il nuovo
tentativo automatico (lo anticipa). Un server che smette di rispondere a metà copia viene
lasciato dopo 60 secondi senza dati ("connessione interrotta (nessun dato da 60 s)") e la copia
si ritenta. Se la destinazione è stata cancellata nel frattempo, al posto di Riprova copia c'è
**«Copia su…»**: si sceglie un'altra destinazione (anche "Questo computer", che chiude lì il
download). Se il file è completo e non esiste altrove, «Rimuovi ed elimina file locale» lo
cancella davvero (con conferma): «Rimuovi» da solo non lo cancella mai.

**Password e chiavi.** Sono salvate in `settings.json` nella cartella dati, leggibili solo
dall'utente del servizio (permessi 0600) ma **non cifrate**; la pagina non le mostra e non le
rimanda mai al browser. Una password o chiave salvata viene usata solo con lo **stesso server**
(stesso tipo, indirizzo e porta, e per FTP senza togliere la cifratura FTPS): se cambi
server o passi da FTPS a FTP semplice vanno riscritte, altrimenti chi usa la pagina potrebbe
puntare la destinazione su un server proprio e ricevere la password. Senza password web, chiunque
sia sulla rete di casa può anche usare «Prova connessione» per far contattare al servizio altri
dispositivi della rete.

**Dipendenze.** Il gruppo `web` aggiunge `smbprotocol` (SMB) e `asyncssh` (SFTP). Le chiavi
private OpenSSH con passphrase richiedono anche `bcrypt`, in un gruppo a parte perché su
alcune piattaforme (per esempio Android) non c'è una versione recente:

```
.venv/bin/pip install -e '.[web,sshkeys]'
```

(da un pacchetto: `pip install 'xdccmule[sshkeys]'`). Senza `bcrypt` una chiave del genere è
rifiutata con un messaggio che dice come aggiungerlo; le chiavi PEM o senza passphrase vanno
comunque.

**App per Mac e destinazioni.** L'app per Mac (`.dmg`) non contiene i componenti SMB e SFTP:
se un giorno usasse la stessa cartella dati della versione web con destinazioni SMB o SFTP, le
copie verso quelle destinazioni fallirebbero ("SMB non disponibile…", "SFTP non
disponibile…"); FTP e FTPS invece funzionano (usano solo Python). Meglio non condividere la
cartella dati (vedi **Le cartelle**).

## Le pagine

- **Novità**: categorie a sinistra (con il numero di titoli), titoli a destra, pulsante per
  ricaricare; doppio click su un titolo = ricerca in una nuova scheda.
- **Cerca**: campo grande con cronologia, filtri, tabella dei risultati; doppio click = scarica,
  "Scarica" per i selezionati.
  La colonna "Fonti" dice quanti bot offrono lo stesso file (stesso nome e stessa dimensione) tra
  i risultati della scheda e in quanti gruppi diversi, per esempio "3 (2 gruppi)". I file offerti
  da almeno due gruppi sono in grassetto e hanno un'icona accanto al numero: i bot dello stesso
  gruppo si dividono la banda, quindi da più gruppi il download da più fonti è più veloce. La
  colonna si ordina e si nasconde come le altre.
- **Download**: coda con barra a pezzi e colonna "Fonti"; il pannello in basso mostra le fonti del
  download selezionato (stesso contenuto di "Dettagli fonti…" nel menu della riga).
- **Archivio**: pulsante in barra, apre la finestra con reti e canali.
- **Impostazioni**: pulsante in barra o Cmd+, (menu xdccMule → Impostazioni…), vedi sotto.
- **Registro**: pagina con le righe di log dell'app (anche quelle precedenti alla sua apertura).

## Novità della 1.2

- Download da più fonti (vedi sotto), colonna "Fonti" nella coda e "Dettagli fonti…" (dalla 1.3 anche il pannello fonti nella pagina Download).

## Download da più fonti

Se lo stesso file (stesso nome e stessa dimensione) è offerto da più bot, xdccMule lo scarica da
più bot insieme: ogni fonte riceve un pezzo diverso e alla fine i pezzi vengono uniti. È
automatico: dopo l'inizio del download l'app cerca le altre fonti nelle liste già note e le
aggiunge man mano (fino al numero scelto in Impostazioni → Download, da 1 a 5).

- Controllo di sovrapposizione: i pezzi confinanti si sovrappongono di 64 KB e l'app confronta i
  byte in comune. Se due fonti non concordano, la fonte colpevole viene scartata e il pezzo
  riscaricato; a fine download il file è composto solo da dati verificati.
- In coda c'è la colonna "Fonti" (quante fonti, quante attive); il tooltip della riga e
  "Dettagli fonti…" nel menu della riga mostrano pezzo per pezzo bot, canale, stato e velocità.
- Limiti: valgono solo fonti con stesso nome e stessa dimensione; i bot che non supportano la
  ripresa (RESUME) non possono servire un pezzo a metà file e vengono saltati; molti bot limitano
  i trasferimenti per utente, quindi una fonte può restare in attesa; conviene preferire gruppi
  diversi (reti o canali diversi) per aggirare i limiti.
- Unione dei pezzi: i pezzi vengono accodati al file `.part` stesso, in sottofondo (la finestra
  resta utilizzabile) e senza bisogno di spazio libero per una seconda copia del file.
- La tua coda viene prima: un bot da cui hai messo in coda un download non viene usato come fonte
  aggiuntiva; se lo stava già usando, lo lascia subito e il suo pezzo passa alle altre fonti.
- I file sotto i 16 MB non vengono divisi: per loro le altre fonti non vengono nemmeno cercate.
- Per spegnerla: Impostazioni → Download → togli la spunta a "Scarica da più fonti" (oppure
  imposta "Fonti per download" a 1). I download già divisi in pezzi si completano comunque.

## Novità della 1.1

- Stati vuoti nella tabella dei risultati: "Scrivi un titolo e premi Invio", "Ricerca in corso…",
  "Nessun risultato per «…»" e "Nessun risultato con questi filtri": la finestra non sembra più rotta.
- Nuovo aspetto: barra degli strumenti con icone, casella di ricerca grande, tabelle a righe
  alternate, dimensioni leggibili ("309 MB", "2,3 GB"), titolo della coda con i conteggi
  (attivi, in coda, completati), tema di sistema / chiaro / scuro, colonne mostrabili o nascondibili.
- Finestra Impostazioni a schede (pulsante in barra o Cmd+, dal menu xdccMule → Impostazioni…). Una sola istanza alla volta.
- Limite di velocità totale, cartella di destinazione scelta per ogni download, notifica e suono
  al completamento, sottocartella per categoria.

## Impostazioni

Le modifiche a download contemporanei, limite di velocità, tema e colonne valgono subito, senza
riavvio. Un `settings.json` della 1.0 si carica senza problemi (le opzioni nuove hanno valori predefiniti).

**Scheda Download**
- "Cartella di destinazione", con "Scegli…" e "Apri".
- "Chiedi la cartella a ogni download": al download si apre la scelta cartella (predefinita quella
  impostata); annullando, il download non viene aggiunto. La cartella scelta resta sull'elemento
  della coda anche dopo il riavvio.
- "Download contemporanei", da 1 a 10.
- "Limite di velocità" totale in KB/s (0 = nessun limite), condiviso da tutti i download in corso.
- "Riprova automaticamente dopo un errore": se disattivato, gli errori temporanei vanno subito in "errore".
- "Riprendi la coda all'avvio".

**Scheda Al termine**
- "Mostra una notifica a download completato" (su macOS tramite `osascript`).
- "Emetti un suono a download completato".
- "Una sottocartella per categoria": il file completato va in `<cartella>/<Categoria>/`; se la categoria
  è vuota resta nella cartella.

**Scheda Rete**
- "Nick" IRC.
- "Timeout ricerca", da 2 a 30 secondi.
- "Attesa del bot" (risposta massima del bot), da 30 a 600 secondi (predefinito 120).
- "Indirizzo delle novità": da dove si legge l'elenco della pagina Novità (vuoto = quello
  predefinito, `http://xdccmule.org/news.php`).

**Scheda Aspetto**
- "Tema": come il sistema, chiaro o scuro.
- "Colonne dei risultati": quelle visibili della tabella dei risultati (anche dal menu sull'intestazione).

## Requisiti

- Python 3.11 o successivo (solo per eseguire dai sorgenti o costruire il pacchetto; la suite è
  provata su 3.11 e 3.12)
- macOS su Apple Silicon per il pacchetto `.dmg`; il `.spec` ha già il ramo Windows pronto
  (`icon.ico`, nessun BUNDLE) ma non è ancora stato provato

## Eseguire dai sorgenti

```
python3 -m venv .venv && .venv/bin/pip install -e '.[dev,desktop,web]' && .venv/bin/python -m xdccmule
```

## Test

```
.venv/bin/pytest -q
```

## Costruire il pacchetto per macOS

```
bash packaging/build_mac.sh
```

Serve il `.venv` con il gruppo `desktop` (PySide6, qasync) e PyInstaller (gruppo `dev`):
se mancano, lo script li installa con `.venv/bin/pip install -e '.[dev,desktop]'`.

Produce `dist/xdccMule.app` e `dist/xdccMule-1.7.1-arm64.dmg` (con dentro l'app, il collegamento
ad Applicazioni e `Leggimi prima.txt`). Le icone si rigenerano con
`.venv/bin/python packaging/make_icons.py`.

Icone dell'interfaccia: [icons8 flat-color-icons](https://github.com/icons8/flat-color-icons), licenza MIT
(copia in `src/xdccmule/resources/icons/LICENSE.md`); gli SVG sono in `packaging/icons-src/` e si
convertono in PNG con `.venv/bin/python packaging/render_icons.py`.

## Primo avvio dell'app (non firmata)

L'app non è firmata, quindi macOS la blocca la prima volta: trascinala in Applicazioni, aprila,
poi vai in Impostazioni di Sistema → Privacy e sicurezza, in fondo premi "Apri comunque" accanto
a "xdccMule è stato bloccato" e conferma. Serve una volta sola.

## Responsabilità sui contenuti

xdccMule è solo un client: non ospita né distribuisce file. Ciò che scarichi è sotto la tua
responsabilità: verifica di averne il diritto, nel rispetto del diritto d'autore e delle leggi
del tuo Paese.

## Prove eseguite

Data: 22/11/2026, macOS Apple Silicon, versione 1.7.0 (app Mac come la 1.3.x, più la versione web, le destinazioni di rete, l'installazione su Raspberry e Debian e l'app Android).

- App Android: provata sull'emulatore (Android 15): la pagina si apre con la chiave,
  il servizio resta acceso 75 secondi a schermo spento, Esci lo ferma, riaprendo l'app riparte,
  la tastiera ridimensiona la pagina. Nessuna rete IRC vera e nessun download nella prova.
  **Non è stata provata su un telefono vero**: vanno verificati a mano un download a schermo
  spento (anche la velocità), la copia sul NAS, Esci durante una copia e l'aggiornamento sopra
  un APK già installato. Il primo avvio su **Android 10** (permesso dei file chiesto prima di
  avviare il motore) non è stato provato: l'emulatore era Android 15.

- Installazione su Raspberry e Debian: provati con test automatici la costruzione del pacchetto,
  gli argomenti che `avvia` passa al programma, le direttive del servizio e i controlli delle
  opzioni di `install.sh`; `avvia` provato a mano sul Mac con il server vero in cartelle
  temporanee. **`install.sh` non è stato eseguito su un Raspberry né su Debian**: la prova in
  Docker (`bash packaging/linux/prova_docker.sh`, Debian 12 arm64 e armv7) va lanciata con Docker
  acceso, poi va provato su un Raspberry vero.

- Versione web: provata con i test automatici (server vero su porta locale, client HTTP e
  WebSocket, accesso con password, limiti sui tentativi, arresto ordinato) e con `--demo`. Non è
  stata provata su un Raspberry né da un telefono vero: va verificato a mano.

- Destinazioni di rete: provate **solo con server finti in locale** (pyftpdlib per FTP e FTPS,
  asyncssh per SFTP, SMB con un client sostituito da una cartella) e con la demo. **Non sono
  state provate con un NAS vero**, né con un SMB reale: va verificato a mano (aggiungi una
  destinazione, «Prova connessione», un download di prova, controlla il file sul NAS).
- Suite di test automatici: 872 test verdi e 5 saltati (le prove `shellcheck`, che qui non è
  installato) con `pytest -q -W error`, su Python 3.13 e su Python 3.11.
- Novità: l'elenco è stato letto da una risposta reale di xdccmule.org del 22/11/2026 (salvata in
  `tests/data/news_full.txt`) e il lettore è provato su quel testo; le quattro pagine sono state
  controllate con schermate offscreen, in tema chiaro e scuro.
- Download da più fonti: provato **solo con bot simulati** nei test automatici (server IRC e bot
  XDCC finti in locale: divisione in pezzi, controllo delle sovrapposizioni, fonti con contenuti
  diversi, ripresa dopo il riavvio, unione). **Non è stato provato con bot reali**: va verificato
  a mano (vedi sotto).
- Costruzione: `bash packaging/build_android.sh` produce `xdccMule-1.7.1.apk` e
  `bash packaging/build_linux.sh` produce `xdccmule-1.7.1-linux.tar.gz`; `bash packaging/build_mac.sh`
  è stato eseguito sulla 1.6.0 e non rilanciato per la 1.7.1 (impacchettamento Mac invariato).
- Contenuto del pacchetto verificato: archivio `DataBase.db`, icone, `certifi/cacert.pem` e la
  traduzione italiana di Qt `qtbase_it.qm` sono dentro `xdccMule.app`. L'app impacchettata non è
  stata avviata, per non toccare la coda reale dell'utente; l'avvio e la chiusura dei sorgenti sono
  coperti da `tests/test_app_exit.py` (cartelle temporanee).
- Prove fatte sulla 1.0 (stesso codice di rete): ricerca reale (parola "the": 75.040 pacchetti,
  8 liste su 53 raggiungibili, le altre in errore per lista, normale per liste di terzi) e
  connessione IRC a irc.irc-files.org:6667 con ingresso in #irc-HD, uscita con QUIT.
- Download DCC reali: confermati funzionanti dall'utente, a circa 200 KB/s per bot, che è il
  limite per singolo trasferimento imposto dai bot stessi (non un difetto del client). Noi non
  abbiamo scaricato contenuti di terzi.

**Da verificare a mano:**
- Download da più fonti con bot reali: scegli un file grande offerto da almeno due bot di gruppi
  diversi, controlla in "Dettagli fonti…" che le fonti si aggiungano e che il file finito si apra.
- Interrompi un download chiudendo l'app, riaprila e controlla che riprenda dal punto raggiunto;
  verifica che il pulsante "Apri" accanto alla cartella funzioni.
- Aggiornando da una versione precedente (1.0, 1.1 o 1.2): chiudi prima quella vecchia con Esci e
  aspetta che sia uscita, poi apri la 1.3. La coda e i download parziali restano e riprendono.
- Novità: all'avvio, con la rete attiva, la pagina Novità deve riempirsi con l'elenco letto dal sito
  vero (xdccmule.org); con "Aggiorna" si rilegge, e "Cerca" su un titolo avvia la ricerca.
- Al primo download completato deve comparire un avviso di notifica. Se non compare, apri Impostazioni
  di Sistema → Notifiche e abilita "Script Editor" (di solito la notifica via `osascript` risulta
  attribuita a quell'app) oppure "xdccMule".
