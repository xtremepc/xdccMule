#!/usr/bin/env bash
# Crea il pacchetto per Raspberry Pi OS / Debian: dist/xdccmule-<versione>-linux.tar.gz
# con la cartella xdccmule-<versione>/ (install.sh, avvia, xdccmule-servizio, xdccmule.service,
# LEGGIMI.txt e la wheel del programma). Usa il .venv di sviluppo, senza rete.
#
#   bash packaging/build_linux.sh [--uscita CARTELLA]     (predefinita: dist/)
set -euo pipefail

QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RADICE="$(cd "$QUI/.." && pwd)"
USCITA="$RADICE/dist"
PIP="$RADICE/.venv/bin/pip"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --uscita)
            [[ $# -ge 2 ]] || { echo "Errore: --uscita vuole una cartella." >&2; exit 2; }
            USCITA="$2"; shift 2 ;;
        -h|--help)
            echo "Uso: bash packaging/build_linux.sh [--uscita CARTELLA]"; exit 0 ;;
        *)
            echo "Errore: opzione sconosciuta: $1" >&2; exit 2 ;;
    esac
done

[[ -x "$PIP" ]] || { echo "Errore: manca $PIP (crea il .venv di sviluppo)." >&2; exit 1; }

# la versione viene da pyproject.toml (prima riga «version = "…"»)
VERSIONE="$(sed -n 's/^version[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$RADICE/pyproject.toml" | head -n 1)"
[[ -n "$VERSIONE" ]] || { echo "Errore: versione non trovata in pyproject.toml." >&2; exit 1; }

LAVORO="$(mktemp -d "${TMPDIR:-/tmp}/xdccmule-linux.XXXXXX")"
trap 'rm -rf "$LAVORO"' EXIT

# copia pulita dei sorgenti: la wheel non prende file vecchi da build/ né cache
export COPYFILE_DISABLE=1
mkdir -p "$LAVORO/sorgente" "$LAVORO/ruote"
tar -C "$RADICE" --exclude '__pycache__' --exclude '*.pyc' --exclude '*.egg-info' \
    --exclude '.DS_Store' -cf - pyproject.toml README.md src \
    | tar -C "$LAVORO/sorgente" -xf -

PIP_DISABLE_PIP_VERSION_CHECK=1 "$PIP" wheel "$LAVORO/sorgente" --no-deps \
    --no-build-isolation --no-index -q -w "$LAVORO/ruote"

RUOTA="xdccmule-$VERSIONE-py3-none-any.whl"
[[ -f "$LAVORO/ruote/$RUOTA" ]] || { echo "Errore: wheel $RUOTA non creata." >&2; exit 1; }

NOME="xdccmule-$VERSIONE"
PACCHETTO="$LAVORO/pacchetto/$NOME"
mkdir -p "$PACCHETTO"
for f in install.sh avvia xdccmule-servizio; do
    install -m 0755 "$QUI/linux/$f" "$PACCHETTO/$f"
done
for f in xdccmule.service LEGGIMI.txt; do
    install -m 0644 "$QUI/linux/$f" "$PACCHETTO/$f"
done
install -m 0644 "$LAVORO/ruote/$RUOTA" "$PACCHETTO/$RUOTA"
install -m 0644 "$RADICE/LICENZA.txt" "$PACCHETTO/LICENZA.txt"

mkdir -p "$USCITA"
USCITA="$(cd "$USCITA" && pwd)"
ARCHIVIO="$USCITA/$NOME-linux.tar.gz"
if tar --version 2>/dev/null | grep -q bsdtar; then
    tar -C "$LAVORO/pacchetto" --uid 0 --gid 0 --uname root --gname root --no-xattrs \
        -czf "$ARCHIVIO" "$NOME"
else
    tar -C "$LAVORO/pacchetto" --owner 0 --group 0 -czf "$ARCHIVIO" "$NOME"
fi
echo "Pacchetto pronto: $ARCHIVIO"
