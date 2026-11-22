# xdccMule — app Android (progetto 4 di 4)

Data: 22/11/2026 · Approvato dall'utente ("sì, anche a schermo spento, vai": il telefono scarica da
sé, i download continuano a schermo spento con una notifica fissa) · Base: `main` (d943cfd, 1.6.0)

## Perché
L'utente vuole xdccMule sul telefono, in verticale, che funzioni come la versione Mac: cercare,
mettere in coda, scaricare, copiare sul NAS, senza un computer acceso. Il telefono si collega a IRC
da solo; non è un telecomando del Raspberry.

## Cosa
- **APK** `dist/xdccMule-1.7.0.apk`, installato a mano (niente Play Store), creato sul Mac con
  `bash packaging/build_android.sh`. Firmato sempre con la stessa chiave locale, così un APK nuovo
  si installa sopra il vecchio mantenendo coda, impostazioni e file.
- **Interfaccia**: la stessa pagina web della versione browser, a schermo intero in un WebView,
  solo verticale. Nessuna password e nessun codice di configurazione: si entra subito.
- **Motore sul telefono**: il motore Python (`core/`) e il server web girano dentro l'app, in ascolto
  solo su `127.0.0.1` (mai raggiungibile da altri dispositivi). Le altre app del telefono non
  possono usarlo: ogni richiesta deve portare una chiave segreta nuova a ogni avvio, che l'app dà
  solo al proprio WebView.
- **Schermo spento**: il motore gira in un servizio in primo piano con notifica fissa
  ("xdccMule · 2 download in corso · 1,2 MB/s"; tocco = apre l'app; pulsante **Esci** = ferma tutto
  salvando la coda). Mentre c'è qualcosa in corso o in coda il telefono non si addormenta
  (wake lock parziale + Wi‑Fi lock). Alla prima apertura l'app chiede il permesso per le notifiche
  (Android 13+).
- **Quando si ferma**: il servizio resta acceso finché l'app è aperta o qualcosa è in corso/in coda;
  chiusa l'app e senza nulla da fare si ferma da solo dopo 1 minuto. Riaprendo l'app riparte e la
  coda riprende come sul Mac dopo un riavvio.
- **File**: in `Download/xdccMule` (visibili nell'app File e dal PC via USB), con le sottocartelle
  per categoria come oggi; dopo ogni file completato l'app lo segnala ad Android perché compaia subito.
  Le destinazioni di rete (SMB, SFTP, FTP) funzionano come sul Mac.
- **Tasto Indietro**: chiude prima finestre e pannelli della pagina, poi manda l'app in secondo piano
  (non ferma i download).
- **Tastiera**: non deve coprire il campo in cui si scrive (pagina ridimensionata quando si apre).
- **Pagina più leggera**: il messaggio iniziale verso la pagina (oggi fino a ~12 MB con molte
  ricerche aperte) va ridotto, perché sul telefono rallenta l'apertura e consuma memoria.
- **Documenti**: README sezione "Android", `GUIDA.md` aggiornata, versione 1.7.0.

## Non obiettivi
Play Store, iPhone, tablet in orizzontale, telefoni a 32 bit (Python 3.13 in Chaquopy è solo 64 bit;
quasi tutti i telefoni dal 2017 lo sono), accesso al telefono da altri dispositivi, scelta di cartelle
fuori da `Download` (per il resto ci sono le destinazioni di rete), avvio automatico all'accensione
del telefono, interfaccia nativa Android diversa dalla pagina web.

## Anti-obiettivi
- Un download che si ferma appena lo schermo si spegne.
- Una porta aperta sul Wi‑Fi o usabile da altre app del telefono.
- Un aggiornamento dell'APK che cancella coda o impostazioni.

## Approcci
- **App Android con Chaquopy + WebView (scelto)**: riusa motore e pagina così come sono; Chaquopy
  17.2 ha pacchetti pronti per Python 3.13 (cryptography 42.0.8, aiohttp 3.10.10, bcrypt 3.2.2);
  la parte Android (Kotlin) è piccola: attività, servizio, notifica.
- BeeWare/Briefcase: interfaccia nativa da rifare con Toga, pacchetti compilati meno pronti.
- Kivy/python-for-android: build su Linux o Docker, interfaccia da rifare.

## Decisioni sul come (mie, correggibili)
- Progetto Gradle in `android/` (Kotlin), Chaquopy 17.2, Python 3.13, ABI `arm64-v8a` e `x86_64`
  (emulatore), minSdk 29 (Android 10; `requestLegacyExternalStorage` per scrivere in `Download`).
- Servizio di tipo `specialUse` (il tipo `dataSync` su Android 15 si ferma dopo 6 ore).
- Lato Python un modulo `xdccmule/android.py` con avvio e arresto chiamabili da un thread che non è
  il principale (`serve()` deve accettare un arresto esterno: oggi si ferma solo con i segnali, che
  fuori dal thread principale non si installano); restituisce la porta scelta.
- Dati in `filesDir` dell'app (restano negli aggiornamenti, spariscono disinstallando).
- La chiave segreta: il server la accetta come cookie di sessione valido; l'app la imposta nel
  CookieManager del WebView prima di caricare la pagina. Con la chiave, la pagina non chiede password.
- Versioni dei pacchetti fissate per Android dove serve (asyncssh compatibile con cryptography 42).
- Prove: pytest per la parte Python (avvio/arresto da un altro thread, chiave, messaggio ridotto);
  build dell'APK come prova di compilazione; prova vera su emulatore se si riesce a scaricare
  un'immagine di sistema, altrimenti sul telefono dell'utente.
- Lasciato al costruttore: struttura del codice Kotlin, testi esatti della notifica oltre a quello
  sopra, come ridurre il messaggio iniziale, porta (fissa o libera).
