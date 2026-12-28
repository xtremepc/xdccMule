<p align="center"><img src="docs/icona.png" alt="xdccMule icon" width="112"></p>

<h1 align="center">xdccMule</h1>

<p align="center">XDCC client to search for and download packs from the bots of IRC networks, with an eMule-style interface.<br>
For Mac, from a browser (phone included), on Android and on Raspberry / Debian.</p>

[Italiano](README.md) | **English**

[Technical documentation](docs/SVILUPPO.md) (in Italian) · [Quick guide](GUIDA.md) (in Italian)

> The program's interface is in Italian only. Button and page names are shown below in Italian, with the English meaning in brackets where useful.

## Download

Version **1.7.1**. xdccMule is not listed on [xtremepc.it/download](https://xtremepc.it/download) (page in Italian): the packages are downloaded from GitHub.

| Platform | File | Notes |
|---|---|---|
| Mac (Apple Silicon) | **[xdccMule-1.7.1-arm64.dmg](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1-arm64.dmg)** | Unsigned app: see [First launch](#first-launch) |
| Android 10 or later, 64-bit | **[xdccMule-1.7.1.apk](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccMule-1.7.1.apk)** | Tested only on an Android 15 emulator |
| Raspberry / Debian | **[xdccmule-1.7.1-linux.tar.gz](https://github.com/xtremepc/xdccMule/releases/download/v1.7.1/xdccmule-1.7.1-linux.tar.gz)** | Installs with `sudo bash install.sh`; not yet tested on a real Linux system |

All packages: [latest release](https://github.com/xtremepc/xdccMule/releases/latest). **The repository is private**: the links work only if you are signed in to GitHub with an authorized account.

![Mac app: news, search and multi-source downloads](docs/schermate/app-mac.gif)

Screenshots recorded in demo mode: titles, networks, bots and downloads are made up.

## Features

xdccMule is written in Python (PySide6). It manages an archive of networks and channels, searches all the bot lists at once and keeps a download queue that resumes interrupted transfers.

**Search** ("Cerca")
- Searches all the bot lists of the IRC networks in one go; each search opens in its own tab (closing a running tab cancels the search).
- Filters by network, category and file name; search history; columns can be shown or hidden.
- "Fonti" (Sources) column: how many bots offer the same file (same name and size) and in how many groups; files offered by several groups are in bold.
- Icons by file type (video, audio, archive, document, program), readable sizes, clear empty states.
- Double-click to download; "Scarica" (Download) for several selected files.

**News** ("Novità")
- List of recent titles by category (with the number of titles); double-click a title to search for it in a new tab.
- The news address can be changed in "Impostazioni" (Settings).

**Downloads**
- Queue with a piece bar (parts received, incoming, missing), speed, time left and status.
- **Multi-source downloads**: pieces of the same file arrive from several bots at once (1 to 5 sources, adjustable), with a check of the 64 KB overlap between pieces and rejection of sources that disagree.
- Sources panel for the selected download: for each piece, the bot, channel, status and speed.
- Interrupted transfers and the queue resume at startup; automatic retries after an error.
- 1 to 10 simultaneous downloads, a total speed limit, a destination folder for each download, a subfolder per category.
- Notification and sound when a download completes.

**Archive** ("Archivio")
- Archive of networks and channels with their bot lists; check which lists are reachable and enable or disable each one.
- Built-in list database (13 working lists as of 27/12/2026); you can import a `DataBase.db`.

**Network destinations (web version)**
- Copy completed files to a NAS or a server: SMB, SFTP (password or private key) and FTP / FTPS.
- Connection test, server fingerprint to approve, size check before the final name is set, retries, "Riprova copia" (Retry copy) and "Copia su…" (Copy to…).

**Web version, Android and Raspberry**
- Same engine as the app, controlled from the browser of your phone or PC; sign-in with a setup code and a password (30-day session).
- Android app that starts the engine on the phone, with a permanent notification and an "Esci" (Quit) button.
- Installer for Raspberry Pi / Debian: an always-on service managed with the `xdccmule-servizio` command.
- Demo mode (`xdccmule-web --demo`) with fake data, no network needed.

**Look and settings**
- Large bar with the pages Novità (News), Cerca (Search), Download, Archivio (Archive), Registro (Log), Impostazioni (Settings); status bar with speed, active downloads, connected networks and reachable lists.
- Theme: follow the system, light or dark; settings in tabs (Download, Al termine (When finished), Rete (Network), Aspetto (Appearance)); IRC nick, search timeout and bot wait time are adjustable.
- Log page with the app's log lines.

## More screenshots

**Mac app**

| News | Search | Downloads and sources |
|---|---|---|
| ![News](docs/schermate/mac-novita.png) | ![Search](docs/schermate/mac-ricerca.png) | ![Downloads](docs/schermate/mac-download.png) |

**Web version, from a computer**

| Search | Downloads and sources |
|---|---|
| ![Search](docs/schermate/web-ricerca.png) | ![Downloads](docs/schermate/web-download.png) |

**From a phone** (the page used by the Android app)

<img src="docs/schermate/telefono-novita.png" alt="News on a phone" width="220"> <img src="docs/schermate/telefono-ricerca.png" alt="Search on a phone" width="220"> <img src="docs/schermate/telefono-download.png" alt="Downloads on a phone" width="220">

## Requirements

- Mac: macOS on Apple Silicon.
- Android: 10 or later, 64-bit phone.
- Raspberry / Debian: Debian 12 "Bookworm" or later, Python 3.11 or later.
- From source: Python 3.11 or later.

## First launch

The Mac app is not signed, so macOS blocks it the first time: drag it to Applications, open it, then go to System Settings → Privacy & Security, scroll to the bottom, click "Open Anyway" next to "xdccMule was blocked" and confirm. You only need to do this once. The instructions are also in the "Leggimi prima" (Read me first) file inside the .dmg.

On Android the APK does not come from the Play Store: during installation the phone asks you to allow installing from the app you used to open it (see the [documentation](docs/SVILUPPO.md#android), in Italian).

## Responsibility for content

xdccMule is only a client: it does not host or distribute any files. What you download is your own responsibility: make sure you have the right to it, in compliance with copyright and the laws of your country.

## Licence

xdccMule is free to use; modifying or reselling it is not allowed. The full terms are in [LICENZA.txt](LICENZA.txt) (in Italian).

© 2026 Xtreme Pc s.a.s. di Ferrero Carlo & C. Interface icons: [icons8 flat-color-icons](https://github.com/icons8/flat-color-icons), MIT licence.

## For developers

```
python3 -m venv .venv && .venv/bin/pip install -e '.[dev,desktop,web]' && .venv/bin/python -m xdccmule
.venv/bin/pytest -q
bash packaging/build_mac.sh      # app and .dmg for macOS
bash packaging/build_android.sh  # APK
bash packaging/build_linux.sh    # package for Raspberry / Debian
```

Web version: `.venv/bin/pip install -e '.[web]'` and then `.venv/bin/xdccmule-web`. Full details (web version, Raspberry, Android, network destinations, settings, tests performed) are in [docs/SVILUPPO.md](docs/SVILUPPO.md) (in Italian).
