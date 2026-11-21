# xdccMule — design

Data: 21/11/2026

## Perché

L'xdccMule originale (https://www.xdccmule.org/get_file.php?f=xdccmule_zip) è un
mIRC per Windows con lo script "Extended Global Find" 0.7.5.4: funziona solo su
Windows e dentro mIRC. Si vuole un programma nuovo, in Python, con finestre,
semplice, che faccia lo stesso lavoro altrettanto bene e giri su **macOS e Windows**.
Spunto per l'interfaccia: XdccDownloader di playxz
(https://playxz.altervista.org/blog/xdcc-downloader/).

## Come funziona l'originale (studiato sul pacchetto, 21/11/2026)

1. **Archivio canali** `GlobalFind/DataBase.db` (formato INI, latin-1):
   - una sezione per rete, es. `[Irc-Files]`
   - riga `0=NomeRete*server.irc*sito` → nome, server IRC, sito
   - righe `N=#canale*url_lista*categoria*tipo` → es.
     `1=#Serie-TV*http://www.serie-tv.cartaplayfan.org/scripts.php*1 Serie Tv*public`
     (la categoria inizia con un numero e uno spazio, da togliere; `tipo` è
     `public` o `restricted`).
2. **Ricerca**: per ogni canale, `GET <url_lista>?m=1&q=<parole separate da +>`.
   La risposta è testo; si tengono solo le righe che corrispondono a
   `^#(\d{1,5})\s+(\S+)\s+(\S+)\s+(.+)$` → pacchetto, bot, dimensione (es. `2.3G`),
   nome file. Esempio reale:
   `#29     HD|1080-Silvan|01 2.3G Alienoid.Return.To.The.Future.2024.BDRip.1080x264.ITA.AC3.Sub.Ita.Silvan.mkv`.
   L'originale interroga tutte le liste in parallelo (timeout ~4 s ciascuna).
3. **Download**: connessione al server IRC della rete, ingresso nel canale,
   messaggio privato al bot `xdcc send #29`, il bot risponde con un'offerta
   `DCC SEND`; il file arriva per connessione diretta. Se non si è connessi alla
   rete o nel canale, la richiesta resta sospesa e parte da sola dopo l'ingresso.
   `xdcc remove #N` toglie una richiesta dalla coda del bot.
4. Verifica del 21/11/2026: delle 51 liste nell'archivio ne rispondono 8
   (cartaplayfan.org, wklm.it, williamgattone.it), con migliaia di pacchetti.
   Gli indirizzi di aggiornamento automatico dell'originale
   (`xdccmule.org/GlobalFindEx/DataBase.db`, `update.php`) rispondono 404.
5. Verifica IRC del 21/11/2026: `irc.irc-files.org:6667` (senza SSL) accetta un
   nick casuale non registrato, l'ingresso in `#irc-HD` riesce senza inviti né
   NickServ e il bot `HD|1080-Silvan|01` è presente. La porta 6697 (SSL) è chiusa:
   l'archivio non indica porte, quindi si usa 6667 in chiaro e SSL solo se
   l'utente lo imposta per una rete. Non si è provato un `DCC SEND` reale.
6. Il pacchetto originale scaricato il 21/11/2026 va copiato nel progetto in
   `reference/original/` (solo `GlobalFind/DataBase.db` e `GlobalFind.mrc`, come
   riferimento; il resto è mIRC e non serve). `DataBase.db` diventa l'archivio
   iniziale incluso nel programma.

## Obiettivi (versione 1)

- **Ricerca globale**: una casella, invio, interroga in parallelo tutte le liste
  attive dell'archivio; i risultati arrivano man mano in una tabella ordinabile per
  colonna: File, Dimensione, Bot, Pacchetto, Canale, Rete, Categoria.
  Filtri: rete e categoria. Storico delle ultime ricerche nella casella.
  Sotto la tabella: quante liste hanno risposto, quante in errore.
- **Download con doppio click** (o pulsante "Scarica") su un risultato: entra nella
  coda.
- **Coda download** con: file, dimensione, avanzamento, velocità, tempo mancante,
  stato (in attesa, connessione, in coda dal bot con posizione se il bot la
  comunica, in download, completato, errore con motivo, fermato).
  Menu col tasto destro: ferma, riprendi, riprova, rimuovi, apri file, apri cartella.
- **Download contemporanei** massimi impostabili (predefinito 3); gli altri
  aspettano.
- **Ripresa**: un download interrotto riparte da dove era arrivato (DCC RESUME);
  alla riapertura del programma la coda non completata viene ripresa.
- **Connessioni IRC gestite da sole**: una connessione per rete, condivisa tra i
  download di quella rete; ingresso automatico nel canale; nick casuale se non
  impostato e nuovo nick se occupato; chiusura della connessione quando la rete
  non serve più da qualche minuto.
- **Archivio canali**: quello originale incluso nel programma; finestra
  "Archivio" per attivare/disattivare canali, aggiungere/modificare/togliere reti e
  canali, importare un `DataBase.db`, e pulsante "Verifica liste" che segna quali
  rispondono. Le liste che non rispondono non si cancellano da sole.
- **Canali `restricted`** (scelta mia): si provano come gli altri, con un
  segno nella tabella; se il server o il bot rifiutano (inviti, nick registrato),
  la riga in coda va in errore con il motivo letto dal server. Nelle impostazioni
  c'è un campo facoltativo "password NickServ" per rete: se compilato, il programma
  si identifica prima di entrare nei canali. Niente registrazione automatica del nick.
- **Impostazioni**: cartella di destinazione (predefinita `~/Downloads/xdccMule`),
  nick, download contemporanei, timeout ricerca, avvio automatico della coda.
- **Registro**: finestra con i messaggi di server e bot e gli eventi dei download,
  per capire perché qualcosa non parte.
- Interfaccia **in italiano**.
- Distribuzione: `.app` per macOS e `.exe` per Windows, senza Python da installare.

## Non obiettivi (versione 1)

- Pagina web / server web (rimandata, verrà dopo).
- Programmazione oraria, pulsante "Novità", link xWeasel, schede film
  (CineApp, IMDb…), icona nella barra dell'orologio, chat IRC vera e propria:
  possibili aggiunte successive.
- Linux: non richiesto (Qt probabilmente funziona, ma non si prova).
- Firma e notarizzazione Apple / firma Windows.

## Cosa sarebbe un fallimento

- Download che si fermano a metà senza dire perché, o che non riprendono.
- Programma che non si apre sul Mac o su Windows (l'originale playxz aveva proprio
  questo problema).
- Interfaccia lenta con decine di migliaia di risultati.
- Dover capire IRC per usarlo: chi lo usa cerca, fa doppio click e basta.

## Approcci considerati

- **A. Python + Qt (PySide6)** — scelto dall'utente. Aspetto nativo su Mac e
  Windows, tabelle veloci anche con molte righe, barre di avanzamento. Contro:
  pacchetto finale di 80–100 MB.
- **B. Python + Tkinter/CustomTkinter** — più leggero (20–30 MB) ma aspetto
  meno curato e tabelle lente con liste da 40.000 righe.
- Scartati: interfaccia in pagine web dentro una finestra (pywebview), perché
  l'utente ha chiesto finestre vere e ha rimandato il web; mIRC/Wine sul Mac,
  perché non è "semplice da usare".

## Decisioni sul come

- Python 3.12+, PySide6, client IRC/DCC scritto apposta con `asyncio`
  (niente librerie IRC esterne: serve controllo pieno su DCC SEND, RESUME/ACCEPT e
  DCC passivo/reverse). Il ciclo asyncio va integrato con Qt (es. `qasync`) o in un
  thread separato con segnali: scelta del costruttore.
- Ricerca HTTP con `httpx` asincrono (o `aiohttp`), User-Agent generico, lettura
  in latin-1/utf-8 tollerante.
- Dati dell'utente (impostazioni, archivio modificato, coda) in file JSON nella
  cartella dati dell'utente del sistema (`QStandardPaths`).
- Distribuzione con PyInstaller: `.app` dentro un `.dmg`, costruito sul Mac.
  App **non firmata** (decisione dell'utente): nel `.dmg` c'è un foglio
  "Leggimi prima" con i passaggi per sbloccarla (Impostazioni → Privacy e
  sicurezza → "Apri comunque").
- **Windows** (decisione dell'utente): per ora si sviluppa e si prova solo sul Mac;
  il `.exe` si costruirà più avanti. Il codice però deve restare portabile fin da
  subito: percorsi con `pathlib`/`QStandardPaths`, "apri cartella" con
  `QDesktopServices`, nessuna dipendenza solo-Mac; la spec PyInstaller va scritta
  pensando anche a Windows.
- Mac: pacchetto per Apple Silicon (arm64, il Mac di sviluppo). Mac Intel non
  previsto nella versione 1 (scelta mia).
- Separazione netta tra motore (archivio, ricerca, IRC, DCC, coda) e interfaccia,
  così la futura pagina web potrà usare lo stesso motore.

## Lasciato al costruttore

- Struttura dei moduli, nomi, test (con server IRC e bot finti locali per il DCC).
- Dettagli di DCC: offerte con IP in formato intero, porte, DCC passivo
  (porta 0 + token: il client apre la porta, quindi va detto nel registro che può
  servire un'apertura del router), conferme a 4 byte.
- Riconoscimento dei messaggi dei bot (posizione in coda, "pacchetto non valido",
  "troppe richieste") con regole tolleranti; ciò che non si riconosce va nel registro.
- Icona e aspetto grafico, purché sobri e leggibili in chiaro e scuro.
