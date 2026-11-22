# xdccMule — guida rapida

## Dove si trova
Cartella del progetto: `/Users/carlo.alberto/Documents/PROGETTI-VibeCoding/xdccMule`

- `dist/xdccMule-1.5.0-arm64.dmg` — app per Mac (la più recente; le altre .dmg sono versioni vecchie)
- `README.md` — istruzioni complete
- `src/xdccmule/` — codice del programma
- I file scaricati finiscono in `~/Downloads/xdccMule` (cambiabile nelle Impostazioni)

## App per Mac
1. Apri `dist/xdccMule-1.5.0-arm64.dmg`.
2. Trascina xdccMule in Applicazioni.
3. La prima volta macOS la blocca perché non è firmata: prova ad aprirla, poi vai in
   **Impostazioni di Sistema → Privacy e sicurezza**, in fondo premi **Apri comunque** e conferma
   (dettagli nel file "Leggimi prima" dentro la .dmg).

## Versione web (dal browser)
Avvio, dal Terminale:

```
cd ~/Documents/PROGETTI-VibeCoding/xdccMule
.venv/bin/xdccmule-web
```

Poi apri nel browser `http://localhost:9999`. Da un altro dispositivo di casa usa
`http://<indirizzo-del-mac>:9999`. Per fermarla premi Ctrl+C nel Terminale.

### Primo accesso e codice di configurazione
- La prima volta la pagina chiede di creare una password e un **codice di configurazione** di 6 cifre.
- Il codice è scritto nel Terminale in cui hai avviato `xdccmule-web` (riga "Codice di configurazione: 123456").
- Serve perché nessun altro sulla rete di casa possa creare la password prima di te.
- Dopo aver creato la password il codice non serve più.
- La password si può cambiare o disattivare in **Impostazioni → Accesso web** (per disattivarla serve
  quella attuale).

### Destinazioni di rete (NAS)
In **Impostazioni → Destinazioni** puoi aggiungere un NAS o un server (SMB, SFTP, FTP/FTPS):
1. Compila i dati e premi **Prova connessione**.
2. Per SFTP/FTPS, alla prima prova premi **Fidati di questo server**.
3. Scegli la destinazione predefinita, oppure "Chiedi a ogni download".

Finito il download, il file viene copiato sulla destinazione. Il file sul Mac viene cancellato solo
dopo una copia verificata, a meno che tu scelga "Tieni anche una copia sul disco locale".
