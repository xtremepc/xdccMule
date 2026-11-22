#!/usr/bin/env bash
# Crea l'app Android: dist/xdccMule-<versione>.apk (versione letta da pyproject.toml).
# Costruisce la wheel del programma, la passa a Chaquopy (Python 3.13 sul telefono) con le
# dipendenze della versione web, firma l'APK con la chiave locale ~/.xdccmule-android/firma.jks
# (creata qui alla prima build, mai cancellata: serve a installare gli aggiornamenti sopra).
# La build Gradle scarica da Maven, Chaquopy e PyPI la prima volta.
#
#   bash packaging/build_android.sh
set -euo pipefail

QUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RADICE="$(cd "$QUI/.." && pwd)"
ANDROID_DIR="$RADICE/android"
USCITA="$RADICE/dist"
PIP="$RADICE/.venv/bin/pip"
FIRMA_DIR="$HOME/.xdccmule-android"
FIRMA_JKS="$FIRMA_DIR/firma.jks"
FIRMA_PROP="$FIRMA_DIR/firma.properties"

errore() { echo "Errore: $*" >&2; exit 1; }

case "${1:-}" in
    "") ;;
    -h|--help) echo "Uso: bash packaging/build_android.sh"; exit 0 ;;
    *) echo "Errore: opzione sconosciuta: $1" >&2; exit 2 ;;
esac

# ---------------------------------------------------------------- versione
VERSIONE="$(sed -n 's/^version[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$RADICE/pyproject.toml" | head -n 1)"
[[ -n "$VERSIONE" ]] || errore "versione non trovata in pyproject.toml."
VERSIONE_APP="$(sed -n 's/^[[:space:]]*versionName[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$ANDROID_DIR/app/build.gradle.kts" | head -n 1)"
[[ "$VERSIONE_APP" == "$VERSIONE" ]] || errore "versionName in android/app/build.gradle.kts \
è «$VERSIONE_APP», pyproject.toml dice «$VERSIONE»: allineali."

# ---------------------------------------------------------------- strumenti
[[ -x "$PIP" ]] || errore "manca $PIP (crea il .venv di sviluppo)."

# Python 3.13 sul Mac: Chaquopy lo usa per compilare i .py del telefono
PYTHON_BUILD=""
for p in "$RADICE/.venv/bin/python" /opt/local/bin/python3.13 /opt/homebrew/bin/python3.13 \
         /usr/local/bin/python3.13; do
    if [[ -x "$p" ]] && [[ "$("$p" -c 'import sys; print("%d.%d" % sys.version_info[:2])' \
            2>/dev/null)" == "3.13" ]]; then
        PYTHON_BUILD="$p"; break
    fi
done
[[ -n "$PYTHON_BUILD" ]] || errore "serve Python 3.13 sul Mac (nel .venv o in /opt/local/bin)."

export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
[[ -d "$ANDROID_HOME/platforms/android-36" ]] || errore "manca l'SDK Android 36 in \
$ANDROID_HOME (installalo da Android Studio, SDK Manager)."
[[ -d "$ANDROID_HOME/build-tools" ]] || errore "mancano i build-tools in $ANDROID_HOME."

# Java per Gradle 8.14: dal 17 al 24 (il JBR di Android Studio se va bene, altrimenti un altro)
java_major() {
    "$1/bin/java" -version 2>&1 | sed -n 's/.*version "\([0-9]*\).*/\1/p' | head -n 1
}
JAVA_SCELTO=""
for j in "${JAVA_HOME:-}" "/Applications/Android Studio.app/Contents/jbr/Contents/Home" \
         "$(/usr/libexec/java_home -v 21 2>/dev/null || true)" \
         "$(/usr/libexec/java_home -v 17 2>/dev/null || true)" \
         /opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home \
         /opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home; do
    [[ -n "$j" && -x "$j/bin/java" ]] || continue
    m="$(java_major "$j")"
    if [[ -n "$m" ]] && (( m >= 17 && m <= 24 )); then JAVA_SCELTO="$j"; break; fi
done
[[ -n "$JAVA_SCELTO" ]] || errore "serve Java dal 17 al 24 (per esempio: brew install openjdk@21)."
export JAVA_HOME="$JAVA_SCELTO"
echo "Java: $JAVA_HOME"

# ---------------------------------------------------------------- chiave di firma
if [[ ! -f "$FIRMA_PROP" ]]; then
    [[ ! -e "$FIRMA_JKS" ]] || errore "c'è $FIRMA_JKS ma manca $FIRMA_PROP con le sue password: \
ripristinalo dal backup (non creo una chiave nuova: gli aggiornamenti non si installerebbero)."
    echo "Creo la chiave di firma in $FIRMA_JKS (tienila: firma tutti gli aggiornamenti)."
    mkdir -p "$FIRMA_DIR"
    chmod 700 "$FIRMA_DIR"
    XM_FIRMA_PASSWORD="$("$PYTHON_BUILD" -c 'import secrets; print(secrets.token_urlsafe(24))')"
    export XM_FIRMA_PASSWORD
    "$JAVA_HOME/bin/keytool" -genkeypair -keystore "$FIRMA_JKS" -storetype PKCS12 \
        -alias xdccmule -keyalg RSA -keysize 4096 -validity 36500 \
        -dname "CN=xdccMule" -storepass:env XM_FIRMA_PASSWORD -keypass:env XM_FIRMA_PASSWORD \
        >/dev/null
    chmod 600 "$FIRMA_JKS"
    ( umask 077
      printf 'storeFile=%s\nstorePassword=%s\nkeyAlias=xdccmule\nkeyPassword=%s\n' \
          "$FIRMA_JKS" "$XM_FIRMA_PASSWORD" "$XM_FIRMA_PASSWORD" > "$FIRMA_PROP" )
    chmod 600 "$FIRMA_PROP"
    unset XM_FIRMA_PASSWORD
fi
[[ -f "$FIRMA_JKS" ]] || errore "manca $FIRMA_JKS (indicato in $FIRMA_PROP)."

# ---------------------------------------------------------------- wheel del programma
LAVORO="$(mktemp -d "${TMPDIR:-/tmp}/xdccmule-android.XXXXXX")"
trap 'rm -rf "$LAVORO"' EXIT

export COPYFILE_DISABLE=1
mkdir -p "$LAVORO/sorgente" "$LAVORO/ruote"
tar -C "$RADICE" --exclude '__pycache__' --exclude '*.pyc' --exclude '*.egg-info' \
    --exclude '.DS_Store' -cf - pyproject.toml README.md src \
    | tar -C "$LAVORO/sorgente" -xf -
PIP_DISABLE_PIP_VERSION_CHECK=1 "$PIP" wheel "$LAVORO/sorgente" --no-deps \
    --no-build-isolation --no-index -q -w "$LAVORO/ruote"
RUOTA="$LAVORO/ruote/xdccmule-$VERSIONE-py3-none-any.whl"
[[ -f "$RUOTA" ]] || errore "wheel $(basename "$RUOTA") non creata."
# la pagina web deve viaggiare dentro la wheel
"$PYTHON_BUILD" -I -c 'import sys, zipfile
nomi = set(zipfile.ZipFile(sys.argv[1]).namelist())
manca = [n for n in ("xdccmule/web/static/index.html", "xdccmule/web/static/app.js",
                     "xdccmule/android.py") if n not in nomi]
sys.exit("mancano nella wheel: " + ", ".join(manca) if manca else 0)' "$RUOTA" \
    || errore "la wheel non contiene la pagina web."

# ---------------------------------------------------------------- Gradle
echo "Costruisco l'APK $VERSIONE (la prima volta scarica parecchio)…"
cd "$ANDROID_DIR"
./gradlew --console=plain -q assembleRelease \
    -PxdccmuleRuota="$RUOTA" -PxdccmulePython="$PYTHON_BUILD" -PxdccmuleFirma="$FIRMA_PROP" \
    || errore "build Gradle non riuscita (vedi i messaggi sopra)."

APK="$ANDROID_DIR/app/build/outputs/apk/release/app-release.apk"
[[ -f "$APK" ]] || errore "APK firmato non trovato in $APK."

mkdir -p "$USCITA"
cp "$APK" "$USCITA/xdccMule-$VERSIONE.apk"
echo "Creato: dist/xdccMule-$VERSIONE.apk ($(du -h "$USCITA/xdccMule-$VERSIONE.apk" | cut -f1))"
