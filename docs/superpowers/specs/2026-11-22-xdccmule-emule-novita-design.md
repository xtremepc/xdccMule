# xdccMule 1.3 — aspetto stile eMule e Novità

Data: 22/11/2026 · Approvato dall'utente ("sì procedi", sullo schizzo in chat) · Base: `main` (da08d9b)

## Perché
L'utente vuole l'interfaccia "più simile a eMule" e la lista delle novità che aveva l'xdccMule
originale (pulsante "Novità": titoli recenti per categoria, doppio click = ricerca).

## Novità (fonte verificata il 22/11/2026)
`GET http://xdccmule.org/news.php` (HTTP 200, testo, righe che finiscono con `<br>`):
```
TAB:1,2,…,10*11,…,20*…*187,…,196<br>
Categorie:CINEMA,BDRip,ANDROID,…,SERIE-TV-Pir8
1 1/1  Zootropolis 2 2025 iTALiAN MD WEBDL XviD WRS avi<br>
…
196 10/196  Viola Come Il Mare 3x02 Seconda Puntata iTALiAN 720p WEBRip AAC x265 Pir8 mkv<br>
```
- `TAB:` = gruppi di numeri separati da `*`; il gruppo k (da 1) contiene i numeri delle righe della
  categoria k di `Categorie:` (stesso ordine). Le righe `N a/b  Titolo` danno il titolo della riga N.
- Righe con titolo vuoto o `--/--` si ignorano. Le righe di intestazione possono stare in testa o in coda.
- **Ricerca da un titolo**: si tolgono l'estensione finale (ultima parola se è un'estensione nota) e una
  prima parola uguale al nome della categoria; si tengono le parole fino alla prima che è un anno
  (`19xx`/`20xx`) o un episodio (`\d+x\d+`, `S\d+E\d+`) compresa, ma solo se non è la prima parola; se non c'è, le prime 5 parole.
  Es. "Zootropolis 2 2025 iTALiAN MD WEBDL XviD WRS avi" → "Zootropolis 2 2025";
  "Nord Sud Ovest Est 1x08 Episodio 8 iTALiAN WEBRip XviD Pir8 srt" → "Nord Sud Ovest Est 1x08";
  (categoria ANDROID) "ANDROID Who Uses My WiFi Pro v2 1 3 apk ITA rar" → "Who Uses My WiFi Pro".
- Si scarica all'avvio e con "Aggiorna"; errore di rete → messaggio nella pagina, l'app continua.

## Aspetto stile eMule
- **Barra grande** in alto, icone grandi (circa 32 px) con testo sotto: Novità, Cerca, Download,
  Archivio, Registro, Impostazioni. I primi cinque cambiano **pagina** (una sola visibile, a tutto
  schermo); Impostazioni apre la finestra a schede esistente. Pagina iniziale: Cerca.
- **Pagina Cerca**: casella di ricerca e filtri in alto; **una scheda per ricerca** (titolo = parole
  cercate, chiudibile con ×); una nuova ricerca apre una nuova scheda; una sola ricerca in corso alla
  volta (avviarne un'altra ferma quella in corso, i risultati già arrivati restano nella sua scheda);
  stati vuoti come oggi, per scheda.
- **Pagina Download**: coda in alto; sotto, **pannello fonti** del file selezionato (pezzi: n°,
  da–a, bot, canale, rete, stato, velocità, ricevuto; più le fonti scartate). Sostituisce la finestra
  "Dettagli fonti…" (il comando nel menu della riga resta e seleziona la riga mostrando il pannello).
- **Barra di avanzamento a pezzi** nella colonna Avanzamento: la barra è divisa secondo i pezzi del
  file; verde = completato/verificato, blu = in arrivo (parte ricevuta), grigio = mancante; percentuale
  sopra, leggibile in chiaro e scuro. A fonte singola è una barra normale.
- **Pagina Novità**: a sinistra le categorie (con il numero di titoli), a destra i titoli della
  categoria scelta; doppio click (o Invio, o "Cerca") → va alla pagina Cerca e apre una scheda con la
  ricerca del titolo; in alto "Aggiorna" e l'ora dell'ultimo aggiornamento.
- **Pagina Registro**: il registro di oggi, a tutto schermo (sostituisce la finestra separata).
- **Barra di stato** sempre visibile: "↓ {velocità totale} · {n} download attivi · {r} reti collegate
  · liste {ok}/{tot}" (le liste dall'ultima ricerca o verifica).
- **Icone per tipo di file** nella prima colonna di risultati e coda: video (mkv avi mp4 m4v mov wmv
  mpg ts), audio (mp3 flac aac ogg m4a wav), archivio (rar zip 7z tar gz part01…), libro/documento
  (pdf epub mobi azw3 cbr cbz doc txt srt), programma (exe dmg apk iso pkg msi), altro. Disegnate in
  codice, niente icone di eMule né file esterni.
- Tema chiaro/scuro/sistema, colonne nascondibili, testi italiani: invariati.

## Non obiettivi
Copiare grafica, icone o nomi di eMule; ricerche multiple contemporanee; statistiche/grafici;
pagina server stile eMule (l'Archivio resta una finestra di dialogo aperta dal pulsante).

## Decisioni sul come (mie)
- `QStackedWidget` per le pagine; i widget esistenti (risultati, coda, registro) si spostano nelle
  pagine senza cambiare la logica; `SourcesDialog` diventa un pannello riusando lo stesso modello.
- Le schede di ricerca hanno ciascuna il proprio `ResultsModel`/`ResultsFilter`; il bridge etichetta
  i risultati con un id di ricerca così quelli di una ricerca fermata non finiscono nella scheda nuova.
- `core/news.py` senza Qt (httpx); URL nelle impostazioni (`news_url`, predefinito quello sopra).
