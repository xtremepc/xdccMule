#!/usr/bin/env bash
# Prova vera dell'installazione in Docker: Debian 12 arm64 (come un Raspberry a 64 bit) e
# armv7 emulato (32 bit). Senza systemd nel container: XDCCMULE_SENZA_SYSTEMD=1.
# Installa, controlla che /api/auth/state risponda 200 e che ci sia il codice di
# configurazione, rilancia (aggiornamento) e controlla che dati e impostazioni restino,
# infine disinstalla e controlla che i dati restino.
#
#   bash packaging/linux/prova_docker.sh [piattaforma...]   (predefinite linux/arm64 linux/arm/v7)
set -euo pipefail

if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo "Docker non attivo: prova saltata"
    exit 0
fi

QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RADICE="$(cd "$QUI/../.." && pwd)"
PIATTAFORME=("$@")
if [[ ${#PIATTAFORME[@]} -eq 0 ]]; then
    PIATTAFORME=(linux/arm64 linux/arm/v7)
fi
IMMAGINE=debian:bookworm

LAVORO="$(mktemp -d "${TMPDIR:-/tmp}/xdccmule-docker.XXXXXX")"
trap 'rm -rf "$LAVORO"' EXIT

bash "$RADICE/packaging/build_linux.sh" --uscita "$LAVORO"

cat > "$LAVORO/prova_interna.sh" <<'FINE'
#!/usr/bin/env bash
set -euo pipefail
export XDCCMULE_SENZA_SYSTEMD=1
echo "--- processore: $(uname -m)"

risponde() {
    /opt/xdccmule/venv/bin/python - <<'PY'
import sys, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open("http://127.0.0.1:9999/api/auth/state", timeout=10) as r:
    sys.exit(0 if r.status == 200 else 1)
PY
}
fallita() { echo "PROVA FALLITA: $*" >&2; exit 1; }

mkdir -p /prova
tar -xzf /pacchetto/xdccmule-*-linux.tar.gz -C /prova
cd /prova/xdccmule-*/

echo "--- prima installazione"
bash install.sh --nome prova.fritz.box </dev/null
risponde || fallita "nessuna risposta 200 dopo l'installazione"
xdccmule-servizio codice | grep -q '^Codice di configurazione: [0-9]' \
    || fallita "codice di configurazione non trovato"
grep -q 'prova.fritz.box' /etc/xdccmule.conf || fallita "nome mancante nella configurazione"
[[ "$(stat -c %a /var/lib/xdccmule)" == 700 ]] || fallita "permessi di /var/lib/xdccmule"
[[ "$(stat -c %U /srv/xdccmule)" == xdccmule ]] || fallita "proprietario di /srv/xdccmule"
runuser -u xdccmule -- touch /var/lib/xdccmule/segno-prova

echo "--- aggiornamento"
bash install.sh </dev/null
risponde || fallita "nessuna risposta 200 dopo l'aggiornamento"
[[ -f /var/lib/xdccmule/segno-prova ]] || fallita "dati persi nell'aggiornamento"
grep -q 'prova.fritz.box' /etc/xdccmule.conf || fallita "configurazione persa nell'aggiornamento"

echo "--- disinstallazione"
bash install.sh --disinstalla </dev/null
[[ -f /var/lib/xdccmule/segno-prova ]] || fallita "dati tolti dalla disinstallazione"
[[ ! -e /opt/xdccmule ]] || fallita "programma rimasto dopo la disinstallazione"
if id xdccmule >/dev/null 2>&1; then fallita "utente rimasto dopo la disinstallazione"; fi
echo "--- PROVA RIUSCITA su $(uname -m)"
FINE

esito=0
for p in "${PIATTAFORME[@]}"; do
    echo "=== $IMMAGINE su $p"
    if docker run --rm --platform "$p" -v "$LAVORO:/pacchetto:ro" "$IMMAGINE" \
        bash /pacchetto/prova_interna.sh; then
        echo "=== $p: riuscita"
    else
        echo "=== $p: FALLITA" >&2
        esito=1
    fi
done
exit "$esito"
