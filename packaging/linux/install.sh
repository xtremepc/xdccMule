#!/usr/bin/env bash
# Installa (o aggiorna) xdccMule web come servizio su Raspberry Pi OS e Debian 12 o più recenti.
#
#   sudo bash install.sh [--cartella DIR] [--porta N] [--nome NOME]...
#   sudo bash install.sh --disinstalla [--elimina-dati]
#
# Rilanciarlo con un pacchetto più nuovo aggiorna il programma e conserva dati e impostazioni.
set -euo pipefail
umask 022     # programma, conf e unità leggibili da tutti anche con un umask restrittivo

QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

UTENTE=xdccmule
PROGRAMMA=/opt/xdccmule
VENV=/opt/xdccmule/venv
DATI=/var/lib/xdccmule
CARTELLA_PREDEFINITA=/srv/xdccmule
CONF=/etc/xdccmule.conf
UNITA=/etc/systemd/system/xdccmule.service
COMANDO=/usr/local/bin/xdccmule-servizio
PORTA_PREDEFINITA=9999
# variabile nascosta per le prove in container: niente systemd, avvia in background
SENZA_SYSTEMD="${XDCCMULE_SENZA_SYSTEMD:-0}"

errore() {
    printf 'Errore: %s\n' "$*" >&2
    exit 1
}
avviso() { printf 'Avviso: %s\n' "$*" >&2; }
passo() { printf '\n==> %s\n' "$*"; }

uso() {
    cat <<'FINE'
Installazione di xdccMule web come servizio (Raspberry Pi OS, Debian 12 o più recenti).

Uso: sudo bash install.sh [opzioni]

  --cartella DIR   cartella dei download (predefinita /srv/xdccmule o quella già scelta)
  --porta N        porta dell'interfaccia web, da 1024 a 65535
                   (predefinita 9999 o quella già scelta)
  --nome NOME      altro nome con cui raggiungi il computer, es. raspberry.fritz.box
                   (ripetibile; <nome del computer>.local è sempre accettato)
  --disinstalla    toglie servizio, programma e utente; lascia dati e download
  --elimina-dati   con --disinstalla toglie anche /var/lib/xdccmule e /etc/xdccmule.conf
                   (mai i download)
  -h, --help       questo aiuto

Rilanciare lo script con un pacchetto nuovo aggiorna xdccMule e conserva dati e impostazioni.
FINE
}

# la cartella dei download: percorso completo, non / e non dove il servizio non può scrivere
# (ProtectSystem=full rende /usr, /boot, /efi e /etc di sola lettura). Risultato in CARTELLA_OK.
# il percorso senza //, . e .. (senza guardare il disco): «/srv/../usr/x» diventa «/usr/x»
normalizza() {
    local -a pezzi=() fuori=()
    local p
    IFS=/ read -r -a pezzi <<< "$1"
    for p in ${pezzi[@]+"${pezzi[@]}"}; do
        case "$p" in
            ''|.) ;;
            ..) if [[ ${#fuori[@]} -gt 0 ]]; then unset 'fuori[${#fuori[@]}-1]'; fi ;;
            *) fuori+=("$p") ;;
        esac
    done
    local IFS=/
    printf '/%s' "${fuori[*]-}"
}
# il percorso con i collegamenti simbolici risolti: della parte che esiste già sul disco
risolvi() {
    local p="$1" resto="" r
    while [[ "$p" != / && ! -e "$p" ]]; do
        resto="/${p##*/}$resto"
        p="${p%/*}"
        [[ -n "$p" ]] || p=/
    done
    r="$(readlink -f "$p" 2>/dev/null)" || r="$p"
    [[ "$r" != / ]] || r=""
    normalizza "$r$resto"
}
# il messaggio se la cartella non va bene, niente se va bene
cartella_vietata() {
    case "$1/" in
        //)
            echo "la cartella dei download non può essere / (es. /srv/xdccmule)." ;;
        /usr/*|/boot/*|/efi/*|/etc/*)
            echo "la cartella dei download non può stare in /usr, /boot, /efi o /etc: per il servizio sono di sola lettura (es. /srv/xdccmule)." ;;
        /opt/xdccmule/*|/var/lib/xdccmule/*)
            echo "la cartella dei download non può stare in /opt/xdccmule o /var/lib/xdccmule: la disinstallazione la cancellerebbe (es. /srv/xdccmule)." ;;
    esac
}
controlla_cartella() {
    local c="$1" msg
    if [[ "$c" != /* ]]; then
        errore "la cartella va indicata con il percorso completo (es. /srv/xdccmule)."
    fi
    c="$(normalizza "$c")"
    msg="$(cartella_vietata "$c")"
    if [[ -z "$msg" ]]; then          # anche dove porta davvero (collegamenti simbolici)
        msg="$(cartella_vietata "$(risolvi "$c")")"
    fi
    [[ -z "$msg" ]] || errore "$msg"
    CARTELLA_OK="$c"
}

# ---------------------------------------------------------------- opzioni
OPT_CARTELLA=""
OPT_PORTA=""
OPT_NOMI=()
DISINSTALLA=0
ELIMINA_DATI=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --cartella|--porta|--nome)
            [[ $# -ge 2 && -n "$2" ]] || errore "$1 vuole un valore."
            case "$1" in
                --cartella) OPT_CARTELLA="$2" ;;
                --porta) OPT_PORTA="$2" ;;
                --nome) OPT_NOMI+=("$2") ;;
            esac
            shift 2 ;;
        --disinstalla) DISINSTALLA=1; shift ;;
        --elimina-dati) ELIMINA_DATI=1; shift ;;
        -h|--help) uso; exit 0 ;;
        *) errore "opzione sconosciuta: $1 (vedi «bash install.sh --help»)." ;;
    esac
done

if [[ -n "$OPT_PORTA" ]]; then
    if [[ ! "$OPT_PORTA" =~ ^[0-9]{1,5}$ ]] || (( 10#$OPT_PORTA < 1024 || 10#$OPT_PORTA > 65535 ))
    then
        errore "porta non valida: $OPT_PORTA (un numero da 1024 a 65535; le porte più basse sono riservate al sistema)."
    fi
    OPT_PORTA="$((10#$OPT_PORTA))"
fi
if [[ -n "$OPT_CARTELLA" ]]; then
    controlla_cartella "$OPT_CARTELLA"
    OPT_CARTELLA="$CARTELLA_OK"
fi
for n in ${OPT_NOMI[@]+"${OPT_NOMI[@]}"}; do
    if [[ ! "$n" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
        errore "nome non valido: «${n}» (solo lettere, cifre, punti e trattini)."
    fi
done
if [[ "$ELIMINA_DATI" == 1 && "$DISINSTALLA" != 1 ]]; then
    errore "--elimina-dati si usa solo insieme a --disinstalla."
fi

if [[ "$(id -u)" -ne 0 ]]; then
    errore "serve l'amministratore: lancia «sudo bash install.sh»."
fi

# ---------------------------------------------------------------- servizio
servizio_systemd() { [[ "$SENZA_SYSTEMD" != 1 ]]; }

ferma_servizio() {
    if servizio_systemd; then
        systemctl disable --now xdccmule.service >/dev/null 2>&1 || true
    elif [[ -x "$COMANDO" ]]; then
        XDCCMULE_SENZA_SYSTEMD=1 "$COMANDO" ferma >/dev/null || true
    fi
}

# ---------------------------------------------------------------- disinstallazione
if [[ "$DISINSTALLA" == 1 ]]; then
    passo "Disinstallazione di xdccMule"
    ferma_servizio
    if [[ -f "$UNITA" ]]; then
        rm -f "$UNITA"
        if servizio_systemd; then
            systemctl daemon-reload || true
        fi
    fi
    rm -rf "$PROGRAMMA"
    rm -f "$COMANDO"
    if id "$UTENTE" >/dev/null 2>&1; then
        userdel "$UTENTE" 2>/dev/null || avviso "non riesco a togliere l'utente $UTENTE."
    fi
    if [[ "$ELIMINA_DATI" == 1 ]]; then
        rm -rf "$DATI"
        rm -f "$CONF"
        echo "Tolti programma, servizio, utente, impostazioni e dati ($DATI)."
    else
        echo "Tolti programma, servizio e utente. Restano i dati in $DATI e $CONF."
    fi
    echo "I download non sono stati toccati."
    exit 0
fi

# ---------------------------------------------------------------- controlli (nulla è cambiato)
RUOTA=""
for f in "$QUI"/xdccmule-*-py3-none-any.whl; do
    if [[ -f "$f" ]]; then
        if [[ -n "$RUOTA" ]]; then
            errore "nella cartella del pacchetto ci sono più versioni del programma ($(basename "$RUOTA"), $(basename "$f")): estrai il pacchetto in una cartella nuova e lancia install.sh da lì."
        fi
        RUOTA="$f"
    fi
done
[[ -n "$RUOTA" ]] || errore "nel pacchetto manca il programma (xdccmule-*.whl): estrai di nuovo il file .tar.gz e lancia install.sh dalla sua cartella."
for f in avvia xdccmule-servizio xdccmule.service; do
    [[ -f "$QUI/$f" ]] || errore "nel pacchetto manca $f: estrai di nuovo il file .tar.gz."
done
VERSIONE="$(basename "$RUOTA")"
VERSIONE="${VERSIONE#xdccmule-}"
VERSIONE="${VERSIONE%-py3-none-any.whl}"

if [[ ! -f /etc/debian_version ]] || ! command -v apt-get >/dev/null 2>&1; then
    errore "sistema non supportato: serve Raspberry Pi OS o Debian 12 o più recenti."
fi
if servizio_systemd; then
    if [[ ! -d /run/systemd/system ]] || ! command -v systemctl >/dev/null 2>&1; then
        errore "manca systemd: xdccMule si installa come servizio systemd (Raspberry Pi OS, Debian)."
    fi
fi

ARCH="$(uname -m)"
case "$ARCH" in
    aarch64|arm64|x86_64|armv7l) ;;
    armv6l) avviso "Raspberry a 32 bit di prima generazione (armv6l): non garantito, provo lo stesso." ;;
    *) errore "processore non supportato: $ARCH (servono aarch64, x86_64 o armv7l)." ;;
esac

python_adatto() {
    command -v python3 >/dev/null 2>&1 \
        && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null
}
if command -v python3 >/dev/null 2>&1; then
    python_adatto || errore "Python $(python3 -c 'import platform; print(platform.python_version())') troppo vecchio: serve 3.11 o più recente (Debian 12 o più recenti)."
else
    # Python non c'è ancora: decide la versione di Debian (12 = Python 3.11)
    # shellcheck source=/dev/null
    VERSIONE_DEBIAN="$(. /etc/os-release 2>/dev/null; printf '%s' "${VERSION_ID:-}")"
    if [[ "$VERSIONE_DEBIAN" =~ ^[0-9]+$ ]] && (( VERSIONE_DEBIAN < 12 )); then
        errore "Debian $VERSIONE_DEBIAN troppo vecchio: serve Debian 12 o più recente."
    fi
fi

# ---------------------------------------------------------------- impostazioni
CONF_PORTA=""
CONF_CARTELLA=""
CONF_NOMI=""
if [[ -r "$CONF" ]]; then
    leggi_conf() {
        local PORTA="" CARTELLA="" NOMI=""
        # shellcheck source=/dev/null
        . "$CONF"
        CONF_PORTA="$PORTA"
        CONF_CARTELLA="$CARTELLA"
        CONF_NOMI="$NOMI"
    }
    leggi_conf
fi

PORTA="${OPT_PORTA:-${CONF_PORTA:-$PORTA_PREDEFINITA}}"
if [[ -n "$OPT_CARTELLA" ]]; then
    CARTELLA="$OPT_CARTELLA"
elif [[ -n "$CONF_CARTELLA" ]]; then
    CARTELLA="$CONF_CARTELLA"
elif [[ -t 0 ]]; then
    read -r -p "Cartella dei download [$CARTELLA_PREDEFINITA]: " risposta || risposta=""
    controlla_cartella "${risposta:-$CARTELLA_PREDEFINITA}"
    CARTELLA="$CARTELLA_OK"
else
    CARTELLA="$CARTELLA_PREDEFINITA"
fi

NOME_COMPUTER="$(hostname 2>/dev/null || true)"
NOME_COMPUTER="${NOME_COMPUTER%%.*}"
NOMI=""
aggiungi_nome() {
    local n="$1"
    [[ -n "$n" ]] || return 0
    case " $NOMI " in *" $n "*) return 0 ;; esac
    NOMI="${NOMI:+$NOMI }$n"
}
NOMI_VECCHI=()
read -r -a NOMI_VECCHI <<< "$CONF_NOMI" || true
for n in ${NOMI_VECCHI[@]+"${NOMI_VECCHI[@]}"}; do aggiungi_nome "$n"; done
if [[ -n "$NOME_COMPUTER" ]]; then
    aggiungi_nome "$NOME_COMPUTER.local"
fi
for n in ${OPT_NOMI[@]+"${OPT_NOMI[@]}"}; do aggiungi_nome "$n"; done

AGGIORNAMENTO=0
if [[ -x "$VENV/bin/python" ]]; then
    AGGIORNAMENTO=1
fi

if [[ "$AGGIORNAMENTO" == 1 ]]; then
    passo "Aggiornamento di xdccMule alla versione $VERSIONE"
else
    passo "Installazione di xdccMule $VERSIONE"
fi

# ---------------------------------------------------------------- 1. pacchetti di sistema
passo "Pacchetti di sistema"
export DEBIAN_FRONTEND=noninteractive
manca_pacchetto() {
    local p
    for p in "$@"; do
        # shellcheck disable=SC2016  # ${Status} è il formato di dpkg-query, non una variabile
        dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' || return 0
    done
    return 1
}
APT_AGGIORNATO=0
apt_installa() {
    if manca_pacchetto "$@"; then
        if [[ "$APT_AGGIORNATO" == 0 ]]; then
            apt-get update -q || errore "apt-get update non riuscito: controlla la connessione a internet."
            APT_AGGIORNATO=1
        fi
        apt-get install -y -q --no-install-recommends "$@"
    fi
}
apt_installa python3 python3-venv python3-pip ca-certificates \
    || errore "non riesco a installare python3-venv e python3-pip con apt."
python_adatto || errore "serve Python 3.11 o più recente (Debian 12 o più recenti)."

# ---------------------------------------------------------------- 2. utente e cartelle
passo "Utente $UTENTE e cartelle"
if ! id "$UTENTE" >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$DATI" --no-create-home \
        --shell /usr/sbin/nologin --comment "xdccMule" "$UTENTE"
fi

install -d -m 0700 -o "$UTENTE" -g "$UTENTE" "$DATI"
chown -R "$UTENTE:$UTENTE" "$DATI"
chmod 0700 "$DATI"

scrivibile_da_utente() {
    # shellcheck disable=SC2016  # le variabili le espande sh, non bash
    runuser -u "$UTENTE" -- sh -c 'f="$1/.xdccmule-prova.$$"; : > "$f" && rm -f "$f"' \
        sh "$1" >/dev/null 2>&1
}
if [[ ! -d "$CARTELLA" ]]; then
    if [[ -e "$CARTELLA" ]]; then
        errore "$CARTELLA esiste ma non è una cartella."
    fi
    mkdir -p "$CARTELLA" 2>/dev/null \
        || errore "non riesco a creare la cartella dei download $CARTELLA."
    chown "$UTENTE:$UTENTE" "$CARTELLA"
    chmod 0755 "$CARTELLA"
elif [[ "$CARTELLA" == "$CARTELLA_PREDEFINITA" ]]; then
    chown "$UTENTE:$UTENTE" "$CARTELLA"
fi
scrivibile_da_utente "$CARTELLA" \
    || errore "la cartella dei download $CARTELLA non è scrivibile dall'utente $UTENTE. Dai i permessi (es. «sudo chown $UTENTE: '$CARTELLA'»; per un NAS montalo con uid=$UTENTE) e rilancia, oppure scegli un'altra cartella con --cartella."

# ---------------------------------------------------------------- 3. ambiente Python
passo "Programma in $PROGRAMMA (può volerci qualche minuto)"
install -d -m 0755 "$PROGRAMMA"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore

# il programma nuovo si prepara accanto a quello in uso ($VENV è un collegamento) e prende il
# suo posto solo se è completo: un aggiornamento non riuscito lascia la versione precedente
NUOVO="$PROGRAMMA/venv-$(date +%Y%m%d%H%M%S)"
PRECEDENTE=""
SCAMBIATO=0
REGISTRO_PIP="$(mktemp)"
COPIE="$(mktemp -d)"          # avvia, comando, unità e conf di prima: tornano con il programma
FILE_TOCCATI=0
pulisci() {
    if [[ "$SCAMBIATO" == 0 ]]; then
        rm -rf "$NUOVO"
        # fermato fra la sovrascrittura dei file e lo scambio: tornano quelli di prima,
        # che vanno con il programma ancora in uso
        if [[ "$FILE_TOCCATI" == 1 ]]; then
            rimetti_file || true
        fi
    fi
    rm -f "$REGISTRO_PIP"
    rm -rf "$COPIE"
}
trap pulisci EXIT
IN_USO="$(readlink -f "$VENV" 2>/dev/null || true)"
for d in "$PROGRAMMA"/venv-*; do          # resti di installazioni interrotte
    if [[ -d "$d" && "$d" != "$IN_USO" ]]; then
        rm -rf "$d"
    fi
done

venv_di_sistema() { grep -qi '^include-system-site-packages *= *true' "$1/pyvenv.cfg" 2>/dev/null; }
crea_venv() {
    rm -rf "$NUOVO"
    python3 -m venv "$@" "$NUOVO" || errore "non riesco a creare l'ambiente Python in $NUOVO."
}
pip() { "$NUOVO/bin/python" -m pip "$@"; }
importa() { "$NUOVO/bin/python" -c "import $1" >/dev/null 2>&1; }
installa_web() { pip install "$RUOTA[web]" 2>&1 | tee "$REGISTRO_PIP"; }
# pip è fallito proprio su cryptography (niente wheel pronta, compilazione non riuscita)?
colpa_di_cryptography() {
    grep -Eqi '(failed to build|failed building wheel for|could not build wheels for|no matching distribution found for|satisfies the requirement)[[:space:]]+cryptography|based projects \(.*cryptography' \
        "$REGISTRO_PIP"
}

# un ambiente che usava già cryptography del sistema riparte uguale
if [[ -f "$VENV/pyvenv.cfg" ]] && venv_di_sistema "$VENV"; then
    crea_venv --system-site-packages
else
    crea_venv
fi
if ! installa_web; then
    if colpa_di_cryptography && ! venv_di_sistema "$NUOVO"; then
        avviso "cryptography non si installa: uso quella del sistema (python3-cryptography)."
        apt_installa python3-cryptography || avviso "python3-cryptography non disponibile con apt."
        crea_venv --system-site-packages
        installa_web || true
    fi
fi
# quello che non è entrato tutto insieme si installa un pezzo per volta: mai a metà
if ! importa aiohttp || ! importa asyncssh || ! importa smbclient; then
    if ! pip install --no-deps "$RUOTA" || ! pip install httpx certifi; then
        errore "non riesco a installare il programma (httpx, certifi): controlla la connessione a internet."
    fi
    importa aiohttp || pip install "aiohttp>=3.9" || true
    importa smbclient || pip install "smbprotocol>=1.13" || true
    importa asyncssh || pip install "asyncssh>=2.14" || true
fi
# bcrypt per le chiavi OpenSSH cifrate: tentato a parte, senza è solo una mancanza minore
pip install "$RUOTA[sshkeys]" >/dev/null 2>&1 || true

MANCA=()
importa aiohttp \
    || errore "manca aiohttp: l'interfaccia web non può partire. Controlla la connessione a internet e rilancia lo script."
importa xdccmule.web.server \
    || errore "il programma installato non si avvia (import di xdccmule.web.server non riuscito)."
importa asyncssh || MANCA+=("SFTP non disponibile su questo sistema (manca asyncssh)")
importa smbclient || MANCA+=("SMB non disponibile su questo sistema: niente copie su NAS SMB né importazione da cartelle SMB (manca smbprotocol)")
if importa asyncssh && ! importa bcrypt; then
    MANCA+=("chiavi SSH cifrate in formato OpenSSH non utilizzabili (manca bcrypt): usa una chiave senza frase o la password")
fi

# ---------------------------------------------------------------- 4. configurazione e servizio
passo "Configurazione e servizio"
FILE_SALVATI=("$PROGRAMMA/avvia" "$COMANDO" "$UNITA" "$CONF")
rimetti_file() {
    local i
    for i in "${!FILE_SALVATI[@]}"; do
        if [[ -f "$COPIE/$i" ]]; then
            cp -p "$COPIE/$i" "${FILE_SALVATI[$i]}"
        else
            rm -f "${FILE_SALVATI[$i]}"        # non c'era prima
        fi
    done
    if servizio_systemd; then
        systemctl daemon-reload || true
    fi
}
for i in "${!FILE_SALVATI[@]}"; do
    if [[ -f "${FILE_SALVATI[$i]}" ]]; then
        cp -p "${FILE_SALVATI[$i]}" "$COPIE/$i"
    fi
done
FILE_TOCCATI=1
install -m 0755 "$QUI/avvia" "$PROGRAMMA/avvia"
install -m 0755 "$QUI/xdccmule-servizio" "$COMANDO"

NUOVA_CONF="$(printf 'PORTA=%q\nCARTELLA=%q\nNOMI=%q\n' "$PORTA" "$CARTELLA" "$NOMI")"
if [[ ! -f "$CONF" || "$PORTA" != "$CONF_PORTA" || "$CARTELLA" != "$CONF_CARTELLA" \
      || "$NOMI" != "$CONF_NOMI" ]]; then
    {
        echo "# Impostazioni del servizio xdccMule (lette da /opt/xdccmule/avvia)."
        echo "# PORTA: porta web; CARTELLA: download predefiniti; NOMI: altri nomi, separati da spazio."
        echo "# Dopo una modifica: sudo xdccmule-servizio riavvia"
        printf '%s\n' "$NUOVA_CONF"
    } > "$CONF.nuovo"
    chmod 0644 "$CONF.nuovo"
    mv -f "$CONF.nuovo" "$CONF"
fi

avvia_servizio() {
    if servizio_systemd; then
        if [[ "$UNITA_C_ERA" == 1 || "$AGGIORNAMENTO" == 1 ]]; then
            systemctl enable xdccmule.service >/dev/null 2>&1 || true
            systemctl reset-failed xdccmule.service >/dev/null 2>&1 || true
            systemctl restart xdccmule.service
        else
            systemctl enable --now xdccmule.service
        fi
    else
        XDCCMULE_SENZA_SYSTEMD=1 "$COMANDO" riavvia >/dev/null
    fi
}
attendi_risposta() {
    "$VENV/bin/python" - "$PORTA" <<'FINE'
import sys, time, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
url = f"http://127.0.0.1:{sys.argv[1]}/api/auth/state"
fine = time.monotonic() + 60
while time.monotonic() < fine:
    try:
        with opener.open(url, timeout=3) as r:
            if r.status == 200:
                sys.exit(0)
    except Exception:
        pass
    time.sleep(1)
sys.exit(1)
FINE
}
rimetti_precedente() {
    [[ -n "$PRECEDENTE" && -d "$PRECEDENTE" ]] || return 1
    if [[ "$PRECEDENTE" == "$PROGRAMMA/venv-precedente" ]]; then
        rm -f "$VENV"
        mv "$PRECEDENTE" "$VENV"
    else
        ln -sfn "$PRECEDENTE" "$VENV"
    fi
    rm -rf "$NUOVO"
    PRECEDENTE=""
    rimetti_file
    # la porta di prima, per l'attesa della risposta
    if [[ -r "$CONF" ]]; then
        # shellcheck source=/dev/null
        PORTA="$(PORTA=""; . "$CONF"; printf '%s' "${PORTA:-$PORTA_PREDEFINITA}")"
    fi
}

UNITA_C_ERA=0
if servizio_systemd; then
    if [[ -f "$UNITA" ]]; then
        UNITA_C_ERA=1
    fi
    install -m 0644 "$QUI/xdccmule.service" "$UNITA"
    systemctl daemon-reload
fi

# scambio: il collegamento $VENV passa al programma nuovo
if [[ -L "$VENV" ]]; then
    PRECEDENTE="$(readlink -f "$VENV")"
elif [[ -d "$VENV" ]]; then                # installazione vecchia con la cartella vera
    PRECEDENTE="$PROGRAMMA/venv-precedente"
    rm -rf "$PRECEDENTE"
    mv "$VENV" "$PRECEDENTE"
fi
ln -sfn "$NUOVO" "$VENV"
SCAMBIATO=1

passo "Attendo che xdccMule risponda"
if ! avvia_servizio || ! attendi_risposta; then
    if rimetti_precedente; then
        avviso "la versione nuova non parte: rimetto quella di prima."
        if avvia_servizio && attendi_risposta; then
            errore "aggiornamento non riuscito: è di nuovo in funzione la versione precedente. Guarda «sudo xdccmule-servizio registro»."
        fi
    fi
    errore "xdccMule non risponde sulla porta $PORTA dopo 60 secondi: guarda «sudo xdccmule-servizio registro»."
fi
if [[ -n "$PRECEDENTE" ]]; then
    rm -rf "$PRECEDENTE"
fi

CODICE=""
for _ in 1 2 3 4 5 6 7 8 9 10; do
    CODICE="$(XDCCMULE_SENZA_SYSTEMD="$SENZA_SYSTEMD" "$COMANDO" codice 2>/dev/null || true)"
    if [[ "$CODICE" == "Codice di configurazione:"* || "$CODICE" == *"password già creata"* ]]
    then
        break
    fi
    sleep 1
done

echo
echo "================================================================"
echo " xdccMule $VERSIONE è installato e in funzione."
echo "================================================================"
XDCCMULE_SENZA_SYSTEMD="$SENZA_SYSTEMD" "$COMANDO" indirizzo
echo "Download in: $CARTELLA"
if [[ "$CODICE" == "Codice di configurazione:"* ]]; then
    echo
    echo "$CODICE"
    echo "Alla prima apertura la pagina chiede questo codice per creare la password."
fi
if [[ ${#MANCA[@]} -gt 0 ]]; then
    echo
    echo "Non disponibile su questo sistema (il resto funziona):"
    for m in "${MANCA[@]}"; do echo "  - $m"; done
fi
cat <<'FINE'

Comandi utili:
  xdccmule-servizio stato       è in funzione?
  sudo xdccmule-servizio codice     codice di configurazione (se manca la password)
  sudo xdccmule-servizio registro   segue il registro
  sudo xdccmule-servizio riavvia | ferma | avvia
  xdccmule-servizio indirizzo   indirizzo da aprire nel browser
Il servizio riparte da solo a ogni accensione.
Aggiornare: estrai il pacchetto nuovo e rilancia «sudo bash install.sh».
Disinstallare: sudo bash install.sh --disinstalla
FINE
