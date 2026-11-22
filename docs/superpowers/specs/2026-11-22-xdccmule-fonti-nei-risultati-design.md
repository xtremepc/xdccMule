# xdccMule — fonti in evidenza nei risultati di ricerca

Data: 22/11/2026 · Richiesta dell'utente: "evidenzia i file che compaiono su più gruppi" · Base: ramo `feature/icone-colorate`

## Perché
Il download da più fonti va più veloce quando lo stesso file è offerto da bot di **gruppi diversi**
(es. `WG|…`, `WoNd|…`, `WeC|…`), perché i bot dello stesso gruppo si dividono la stessa banda.
L'utente vuole vederlo già nei risultati, per scegliere quei file.

## Cosa
- Nella scheda di ricerca nuova colonna **"Fonti"** dopo "Dimensione": per ogni riga il numero di
  bot diversi che offrono lo stesso file nei risultati di quella scheda e i gruppi distinti:
  `"5 (3 gruppi)"`, `"2 (1 gruppo)"`, `"1"`. Stesso file = stessa regola del download da più fonti
  (`norm_name` del nome uguale **e** stessa dimensione della lista); gruppo = rete + parte del nome
  del bot prima di `|` (come `sources.group_of`).
- **Evidenza**: le righe con almeno **2 gruppi** hanno il nome del file in **grassetto** e una piccola
  icona colorata "più fonti" accanto al numero nella colonna Fonti; tooltip della cella:
  "Disponibile da N bot in G gruppi: download più veloce da più fonti".
- Ordinabile per Fonti (prima i gruppi, poi i bot). L'ordinamento iniziale non cambia.
- I conteggi si aggiornano mentre i risultati arrivano (la stessa riga può passare da 1 a 3 gruppi).
- Colonna nascondibile come le altre.

## Decisioni
- Calcolo nel modello dei risultati con un indice per chiave (norm_name, size_text) aggiornato a ogni
  lotto in arrivo: costo lineare, nessun rallentamento con 40 000 righe.
- Versione 1.3.2 (insieme alle icone colorate della 1.3.1, stesso ramo).
