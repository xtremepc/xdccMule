# xdccMule — icone colorate stile eMule

Data: 22/11/2026 · Scelta dell'utente: "Colorate stile eMule" · Base: `main` (138aa34)

## Cosa
Sostituire le icone disegnate a una tinta con icone **colorate piene** in stile eMule (non le sue):
set **icons8 flat-color-icons** (licenza MIT, https://github.com/icons8/flat-color-icons),
file SVG convertiti in PNG (32 e 64 px per gli schermi Retina) e inclusi nel programma con la licenza.

## Abbinamenti
- Barra: Novità → `news`, Cerca → `search`, Download → `download`, Archivio → `database`,
  Registro → `todo_list`, Impostazioni → `settings`; Ferma → `cancel`; Aggiorna → `refresh`;
  Apri cartella → `opened_folder`.
- Tipi di file (risultati, coda, Novità): video → `video_file`, audio → `audio_file`,
  archivio → `package`, documento/libro → `document`, programma → `command_line`, altro → `file`.
- Le icone colorate non si ricolorano col tema (si leggono su chiaro e scuro); restano disegnate in
  codice solo quelle senza equivalente.

## Approcci
- **PNG pre-generati dagli SVG (scelto):** niente QtSvg nel pacchetto (oggi escluso), caricamento semplice.
- SVG a runtime con QtSvg: pacchetto più grande e un modulo in più da includere.
- Disegnarle a mano colorate: tanto lavoro, risultato meno curato.

## Vincoli
Tutte le prove restano verdi; licenza MIT copiata in `resources/icons/LICENSE` e citata nel README;
script di conversione in `packaging/` (non serve per avviare l'app); versione 1.3.1.
