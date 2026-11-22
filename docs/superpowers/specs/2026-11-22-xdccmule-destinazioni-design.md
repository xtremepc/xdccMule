# xdccMule — destinazioni di rete (progetto 2 di 4)

Data: 22/11/2026 · Approvato dall'utente (richiesta iniziale + "ok continua" sulla proposta: SMB, SFTP, FTP; AFP sostituito da SMB) · Base: `main` (c162deb, 1.4.0)

## Perché
Con xdccMule su un Raspberry o un server, l'utente vuole che i file finiscano "da qualsiasi parte":
NAS, PC di casa, server con SSH.

## Cosa
- **Destinazioni** configurabili in Impostazioni (versione web; il motore le gestisce, quindi le
  eredita anche l'app Mac in un secondo momento): elenco con nome, tipo e parametri.
  - **Cartella locale** (quella attuale, sempre presente, non eliminabile, nome "Questo computer").
  - **SMB** (NAS, Windows, Mac): server, porta (445), condivisione, cartella dentro la condivisione, utente, password, dominio facoltativo.
  - **SFTP**: server, porta (22), cartella, utente, password **o** chiave privata (testo incollato, con passphrase facoltativa), impronta del server accettata alla prima prova ("fidati di questo server").
  - **FTP / FTPS**: server, porta (21), cartella, utente, password, "connessione cifrata (FTPS)" sì/no, modalità passiva sempre.
  - **AFP**: non disponibile; nel modulo un testo spiega di usare SMB (tutti i NAS lo supportano).
- Pulsante **"Prova connessione"** per ogni destinazione: si collega, crea la cartella se manca, scrive e cancella un file di prova; risponde in italiano ("Connessione riuscita" / motivo dell'errore).
- **Destinazione predefinita** scelta in Impostazioni; con "Chiedi la cartella a ogni download" si sceglie fra le destinazioni.
- **Flusso**: il file si scarica sempre sul disco locale (pezzi, ripresa, controlli come oggi); quando è completo
  (e spostato nella sottocartella per categoria se attiva — la sottocartella si ricrea anche sulla destinazione)
  parte la **copia**: stato "copia su {nome} {percentuale}" con velocità; a copia riuscita e verificata
  (dimensione remota uguale) il file locale viene **cancellato**, salvo l'opzione per destinazione
  "Tieni anche una copia sul disco locale". Il download risulta "completato" solo dopo la copia.
- **Errori di copia**: stato "errore: copia non riuscita su {nome}: {motivo}"; il file locale resta;
  "Riprova" rifà solo la copia (non riscarica); nuovi tentativi automatici come per gli errori temporanei
  (rete, server spento), mai per credenziali sbagliate o cartella non scrivibile.
- **Nome già presente sulla destinazione**: mai sovrascrivere; " (1)", " (2)"… come in locale.
- **Riavvio**: una copia interrotta riparte dall'inizio (file temporaneo `.parte-xdccmule` sulla destinazione, rinominato alla fine).
- **Password e chiavi** salvate in `settings.json` (permessi 0600, solo per l'utente del servizio) — non
  cifrate: lo diciamo nel README e nell'interfaccia. Nelle risposte dell'API non vengono mai rimandate
  (il modulo mostra "••• salvata", lasciando vuoto si mantiene).

## Non obiettivi
AFP, NFS (montabile dal sistema e usabile come "cartella locale"), WebDAV, cloud, sincronizzazione,
destinazioni diverse per categoria, interfaccia dell'app Mac (dopo, se serve).

## Approcci
- **Scaricare in locale e poi copiare con librerie Python (scelto)**: funziona su Mac, Raspberry e Android senza permessi di amministratore né montaggi; la ripresa dei pezzi resta locale e affidabile.
- Montare le condivisioni nel sistema (cifs, sshfs, curlftpfs): serve root, non funziona su Android, ripresa fragile su rete.
- Scrivere i pezzi direttamente sulla destinazione: ripresa e controllo dei pezzi molto più complessi e lenti.

## Decisioni sul come
- Librerie: `smbprotocol` (SMB2/3, Python puro), `asyncssh` (SFTP), `ftplib` della libreria standard (FTP/FTP_TLS) in un thread. Tutte nel gruppo `web` (e nel futuro APK); le copie bloccanti girano in thread per non fermare il motore.
- Nuovo modulo `core/destinations.py` (modello, validazione, `async test(dest)`, `async upload(local, dest, subdir, name, progress) -> str`); il gestore dei download aggiunge uno stato `UPLOADING` ("copia") e i campi `destination`, `upload_received`.
