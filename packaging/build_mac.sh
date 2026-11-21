#!/usr/bin/env bash
# Costruisce dist/xdccMule.app e dist/xdccMule-1.1.0-arm64.dmg. Da lanciare dalla radice del repo.
set -euo pipefail
cd "$(dirname "$0")/.."

.venv/bin/pyinstaller --noconfirm --clean packaging/xdccmule.spec

STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
cp -R dist/xdccMule.app "$STAGING/"
ln -s /Applications "$STAGING/Applications"
cp "packaging/Leggimi prima.txt" "$STAGING/"

DMG="dist/xdccMule-1.1.0-arm64.dmg"
rm -f "$DMG"
hdiutil create -volname xdccMule -srcfolder "$STAGING" -ov -format UDZO "$DMG"
echo "Creato: dist/xdccMule.app e $DMG"
