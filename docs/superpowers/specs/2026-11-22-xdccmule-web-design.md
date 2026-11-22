# xdccMule Web (progetto 1 di 4)

Data: 22/11/2026 · Approvato dall'utente ("procedi pure!") · Base: `main` (1e41b83, 1.3.2)

## Perché
L'utente vuole usare xdccMule da browser su un computer sempre acceso (Raspberry, Debian), solo lui
e solo da casa, con password disattivabile. La stessa pagina servirà poi all'app Android
(progetto 4), quindi deve funzionare anche in verticale su telefono.
Progetti successivi (fuori da questo): 2 destinazioni di rete (SMB/SFTP/FTP), 3 script
Raspberry/Debian, 4 APK Android.

## Cosa
- Comando `xdccmule-web` (e `python -m xdccmule.web`) che avvia motore + server su
  `0.0.0.0:9999` (opzioni `--host`, `--port`, `--data-dir`, `--download-dir`); nessuna dipendenza
  da PySide6 per questa versione. L'app Mac resta com'è.
- **Stesse funzioni dell'app**: Novità (categorie, titoli, doppio click/tocco → ricerca), Cerca a
  schede (filtri rete/categoria/testo, colonna Fonti con evidenza, stati vuoti), Download (coda con
  barra a pezzi, velocità, tempo mancante, stato, Fonti; pannello fonti del file selezionato;
  azioni: ferma, riprendi/riprova, rimuovi, rimuovi ed elimina parziale), Archivio (reti e canali,
  attiva/disattiva, aggiungi/modifica/rimuovi, importa DataBase.db, verifica liste, disattiva
  quelle che non rispondono), Registro, Impostazioni (tutte quelle dell'app che hanno senso senza
  finestre, + Accesso web), barra di stato (velocità, download attivi, reti, liste).
  Non servono sul web: tema chiaro/scuro forzato (segue il sistema del browser), "Apri file/cartella",
  notifiche di sistema (sostituite da un avviso nella pagina quando un download finisce).
  "Chiedi la cartella a ogni download" diventa la scelta fra le cartelle configurate (in questo
  progetto: solo la cartella di download; i NAS arrivano col progetto 2).
- **Aggiornamenti in tempo reale** via WebSocket (risultati che arrivano, avanzamento, registro, novità).
- **Interfaccia responsive** (HTML/CSS/JS senza strumenti di build, nessuna libreria esterna da CDN —
  deve funzionare offline in casa e dentro l'APK):
  - **largo (≥ 900 px)**: stile eMule come l'app (barra grande con icone colorate, tabelle, pannello fonti sotto la coda);
  - **stretto/telefono verticale**: barra a schede in basso (Novità, Cerca, Download, Altro→Archivio/Registro/Impostazioni),
    elenchi a card (nome, dimensione, fonti, barra a pezzi, stato, pulsanti grandi), dettagli fonti in un pannello a scorrimento.
  - Testi italiani, icone colorate già incluse (PNG serviti dal server).
- **Accesso**:
  - impostazioni `web_require_password` (predefinito **vero**) e `web_password_hash`
    (scrypt con sale; mai la password in chiaro);
  - se la password è richiesta ma non ancora impostata, la prima pagina chiede di crearne una;
  - pagina di accesso → cookie di sessione firmato (`HttpOnly`, `SameSite=Strict`), durata 30 giorni,
    "Esci" nella pagina; 5 tentativi sbagliati per minuto per indirizzo, poi attesa;
  - in Impostazioni → Accesso web: "Richiedi password" (on/off) e "Cambia password";
  - tutte le chiamate (API e WebSocket) controllano la sessione quando la password è richiesta;
    protezione CSRF sulle richieste che modificano (token nella pagina o controllo dell'Origin).
- Riavviare il servizio non perde nulla: coda, impostazioni, archivio come oggi (stessi file JSON).

## Non obiettivi
Accesso da fuori casa / HTTPS (solo rete di casa), più utenti, destinazioni di rete (progetto 2),
script di installazione (progetto 3), APK (progetto 4).

## Approcci
- **aiohttp + WebSocket + pagina JS scritta a mano (scelto)**: una sola dipendenza leggera, stesso loop
  asyncio del motore, funziona su Raspberry e dentro l'APK.
- FastAPI/uvicorn: più dipendenze (pydantic con estensioni compilate, problematiche su Android).
- Pagine generate dal server con HTMX: aggiornamenti in tempo reale e barra a pezzi più scomodi.

## Decisioni sul come
- Nuovo `core/engine.py` (senza Qt): possiede impostazioni, archivio, pool, gestore, ricerche con id,
  novità, verifica liste, e notifica gli eventi a più ascoltatori. L'`EngineBridge` Qt lo usa invece
  di duplicare la logica (le prove esistenti restano verdi).
- `src/xdccmule/web/`: `server.py` (app aiohttp, rotte, WebSocket, autenticazione), `auth.py`,
  `static/` (index.html, app.css, app.js, icone).
- Dipendenze: aiohttp nel gruppo `web` del pyproject; PySide6/qasync spostati nel gruppo `desktop`
  (l'app Mac e il pacchetto .dmg continuano a usarli).
