# xdccMule — download da più fonti

Data: 21/11/2026 · Approvato dall'utente ("automatico per ogni download, procedi") · Base: `feature/v1.1` (22d0300)

## Perché
Ogni bot XDCC limita la banda per invio (misurati 100–300 KB/s); bot dello stesso gruppo si
dividono lo stesso server. L'utente vuole che, avviato un download, il programma trovi da solo lo
stesso file su altri bot/canali e lo scarichi a pezzi da più fonti insieme, come eMule.

## Comportamento
- **Automatico per ogni download**, con interruttore in Impostazioni → Download
  ("Scarica da più fonti", attivo) e "Fonti per download" 1–5 (predefinito 3).
- All'avvio il download parte subito dalla fonte scelta dall'utente, come oggi. In parallelo il
  programma cerca altre fonti: ricerca sulle liste con le parole del nome del file; fonte valida =
  stesso nome (normalizzato come `norm_name`) **e** stessa dimensione testuale della lista
  (`size_text`), bot diverso. Ordine di preferenza: gruppi diversi da quelli già usati (gruppo =
  rete + parte del nome del bot prima del primo `|`, es. `WG`), poi canali/reti diverse, poi il resto.
- **Pezzi.** Quando arriva una seconda fonte e la dimensione vera è nota (dall'offerta DCC della
  prima), il tratto ancora da scaricare viene diviso: la fonte nuova prende la metà finale del pezzo
  più grande rimasto. La prima fonte continua sul suo `.part` (pezzo 0), che ora ha una fine.
  Le altre scrivono in file `<nome>.part.<n>`.
- **Una fonte per pezzo** usa DCC RESUME dall'inizio del pezzo e chiude la connessione quando ha
  ricevuto fino alla fine del pezzo più **64 KB di sovrapposizione** (o fino alla fine del file).
- **Controllo.** I 64 KB in più di un pezzo vengono confrontati con l'inizio del pezzo successivo.
  Se non coincidono, la fonte del pezzo successivo è scartata ("contenuto diverso") e il suo pezzo
  torna da scaricare da un'altra fonte (o dalla prima). La fonte scelta dall'utente non viene mai
  scartata per questo.
- **Ribilanciamento.** Una fonte che finisce il suo pezzo prende metà del tratto rimasto al pezzo
  più lento, se quel tratto supera 8 MB. Una fonte che fallisce (bot che non accetta la ripresa,
  bot pieno, rifiuto, timeout) viene tolta; il suo pezzo resta e lo riprende un'altra fonte.
  Un bot che non accetta la ripresa può servire solo un pezzo che parte da 0.
- **Fine.** Quando tutti i pezzi sono completi e controllati, vengono uniti in ordine nel file
  finale (togliendo le sovrapposizioni) e i file `.part.<n>` cancellati. Poi valgono le regole
  esistenti (nome senza sovrascrivere, sottocartella per categoria, notifica).
- **Riavvio.** Pezzi, fonti e byte ricevuti sono salvati in `queue.json`; alla riapertura ogni
  pezzo riprende dal suo punto.
- **Interfaccia.** Nella coda resta una riga per file con velocità totale e avanzamento totale;
  nuova colonna "Fonti" ("3 (2 attive)", al singolare "2 (1 attiva)"); il tooltip della riga e un comando "Dettagli fonti…"
  nel menu della riga mostrano ogni pezzo: intervallo, fonte (bot, canale, rete), stato, velocità.
- Il limite "Download contemporanei" conta i file, non le fonti. Il limite di velocità totale vale
  per tutte le connessioni insieme (già così).

## Non obiettivi
Impronte/hash (le liste non li danno), fonti trovate su reti non presenti nell'archivio, più di 5 fonti.

## Approcci considerati
- **Pezzi con RESUME e chiusura anticipata (scelto):** usa solo funzioni XDCC standard già usate per la ripresa.
- Scaricare file interi da bot diversi e tenere il più veloce: spreca banda e non accelera il singolo file.
- Aspettare tutte le fonti prima di partire: ritarda l'avvio di secondi o minuti; scartato.

## Rischi accettati
- Stesso nome e dimensione ma contenuto diverso: mitigato dal controllo delle sovrapposizioni.
- Bot/canali con limite di un download per utente: la fonte resta in coda o fallisce e viene tolta.
- Più connessioni ai bot dello stesso operatore: si preferiscono gruppi diversi.
