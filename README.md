# xdccMule

Client XDCC desktop (Python / PySide6) per cercare e scaricare pacchetti dai bot delle reti IRC.
Gestisce un archivio di reti e canali, ricerca su tutte le liste dei bot, coda di download
con ripresa dei trasferimenti interrotti.

## Requisiti

- Python 3.12 o successivo (solo per eseguire dai sorgenti o costruire il pacchetto)
- macOS su Apple Silicon per il pacchetto `.dmg`; il `.spec` ha già il ramo Windows pronto
  (`icon.ico`, nessun BUNDLE) ma non è ancora stato provato

## Eseguire dai sorgenti

```
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/python -m xdccmule
```

## Test

```
.venv/bin/pytest -q
```

## Costruire il pacchetto per macOS

```
bash packaging/build_mac.sh
```

Produce `dist/xdccMule.app` e `dist/xdccMule-1.0.0-arm64.dmg` (con dentro l'app, il collegamento
ad Applicazioni e `Leggimi prima.txt`). Le icone si rigenerano con
`.venv/bin/python packaging/make_icons.py`.

## Primo avvio dell'app (non firmata)

L'app non è firmata, quindi macOS la blocca la prima volta: trascinala in Applicazioni, aprila,
poi vai in Impostazioni di Sistema → Privacy e sicurezza, in fondo premi "Apri comunque" accanto
a "xdccMule è stato bloccato" e conferma. Serve una volta sola.

## Responsabilità sui contenuti

xdccMule è solo un client: non ospita né distribuisce file. Ciò che scarichi è sotto la tua
responsabilità: verifica di averne il diritto, nel rispetto del diritto d'autore e delle leggi
del tuo Paese.

## Prove eseguite

Data: 21/11/2026, macOS Apple Silicon.

- Suite di test automatici: tutti verdi.
- Costruzione: `bash packaging/build_mac.sh` riuscita. `xdccMule.app` circa 100 MB,
  `xdccMule-1.0.0-arm64.dmg` circa 44 MB.
- App impacchettata avviata con ambiente pulito (`env -i`, PATH senza Python): parte, resta
  attiva oltre 10 secondi senza errori in output, si chiude correttamente. Con un impacchettamento
  di prova identico per dati inclusi, l'archivio incorporato risulta letto dall'interno del
  pacchetto (12 reti) e le richieste HTTPS funzionano.
- Ricerca reale (codice dei sorgenti, archivio incorporato, parola "the"): 75.040 pacchetti
  trovati; 8 liste su 53 hanno risposto, le altre risultano irraggiungibili, in timeout o
  rifiutate (403/404): è normale per liste di terzi e viene mostrato come errore per lista.
- Connessione IRC a irc.irc-files.org:6667, ingresso in #irc-HD: riuscita, 80 nick presenti,
  bot `HD|1080-Silvan|01` presente; uscita con QUIT. Non è stato inviato alcun `xdcc send`.

**Non eseguito:** un vero download DCC da un vero bot (contenuti di terzi, probabilmente
protetti da diritto d'autore). Da verificare a mano: scarica un pacchetto piccolo a tua scelta e
controlla che arrivi a "completato"; poi interrompi un secondo download chiudendo l'app, riaprila
e controlla che riprenda dal punto raggiunto; verifica anche che "Apri cartella" funzioni.
