# xdccMule

Client XDCC desktop (Python / PySide6) per cercare e scaricare pacchetti dai bot delle reti IRC.
Gestisce un archivio di reti e canali, ricerca su tutte le liste dei bot, coda di download
con ripresa dei trasferimenti interrotti.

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

- Python 3.12 o successivo (solo per eseguire dai sorgenti o costruire il pacchetto)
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

Produce `dist/xdccMule.app` e `dist/xdccMule-1.3.2-arm64.dmg` (con dentro l'app, il collegamento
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

Data: 22/11/2026, macOS Apple Silicon, versione 1.3.2 (icone colorate; il resto come la 1.3.0).

- Suite di test automatici: 474 test, tutti verdi (`pytest -q -W error`), eseguita tre volte di
  fila con esito sempre verde.
- Novità: l'elenco è stato letto da una risposta reale di xdccmule.org del 22/11/2026 (salvata in
  `tests/data/news_full.txt`) e il lettore è provato su quel testo; le quattro pagine sono state
  controllate con schermate offscreen, in tema chiaro e scuro.
- Download da più fonti: provato **solo con bot simulati** nei test automatici (server IRC e bot
  XDCC finti in locale: divisione in pezzi, controllo delle sovrapposizioni, fonti con contenuti
  diversi, ripresa dopo il riavvio, unione). **Non è stato provato con bot reali**: va verificato
  a mano (vedi sotto).
- Costruzione: `bash packaging/build_mac.sh` riuscita, produce `xdccMule-1.3.2-arm64.dmg`.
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
