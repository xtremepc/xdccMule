#!/usr/bin/env bash
# Costruisce dist/xdccMule.app e dist/xdccMule-1.7.1-arm64.dmg. Da lanciare dalla radice del repo.
set -euo pipefail
cd "$(dirname "$0")/.."

# PySide6/qasync sono nel gruppo "desktop" e PyInstaller in "dev": senza, il bundle non parte
if ! .venv/bin/python -c "import PySide6, qasync, PyInstaller" 2>/dev/null; then
    .venv/bin/pip install -e '.[dev,desktop]'
fi

.venv/bin/pyinstaller --noconfirm --clean packaging/xdccmule.spec

STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
cp -R dist/xdccMule.app "$STAGING/"
ln -s /Applications "$STAGING/Applications"
cp "packaging/Leggimi prima.txt" "$STAGING/"
cp LICENZA.txt "$STAGING/"

DMG="dist/xdccMule-1.7.1-arm64.dmg"
rm -f "$DMG"
hdiutil create -volname xdccMule -srcfolder "$STAGING" -ov -format UDZO "$DMG"
echo "Creato: dist/xdccMule.app e $DMG"
