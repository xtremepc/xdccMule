# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec di xdccMule. Uso: pyinstaller --noconfirm --clean packaging/xdccmule.spec
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"
RES = SRC / "xdccmule" / "resources"

# Moduli Qt pesanti che l'app non usa (servono solo QtCore/Gui/Widgets/Network).
EXCLUDES = [
    "asyncssh", "smbprotocol", "smbclient", "bcrypt", "cryptography",   # solo versione web (lazy)
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtWebView",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickControls2", "PySide6.QtQuickWidgets",
    "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtBluetooth", "PySide6.QtSensors",
    "PySide6.QtSerialPort", "PySide6.QtSerialBus", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtNfc", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtSql", "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
    "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech", "PySide6.QtHttpServer",
    "PySide6.QtStateMachine", "PySide6.QtUiTools", "PySide6.QtXml", "PySide6.QtConcurrent",
    "PySide6.QtDBus", "PySide6.QtNetworkAuth", "PySide6.QtPrintSupport",
    "tkinter", "pytest", "aiohttp",
]

a = Analysis(
    [str(SRC / "xdccmule" / "__main__.py")],
    pathex=[str(SRC)],
    datas=[(str(RES), "xdccmule/resources")],
    hiddenimports=[],
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform == "win32":
    # Ramo Windows (pronto per dopo): cartella con xdccMule.exe, nessun BUNDLE.
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="xdccMule",
              console=False, icon=str(RES / "icon.ico"))
    coll = COLLECT(exe, a.binaries, a.datas, name="xdccMule")
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="xdccMule", console=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="xdccMule")
    app = BUNDLE(
        coll,
        name="xdccMule.app",
        icon=str(RES / "icon.icns"),
        bundle_identifier="it.xtremelab.xdccmule",
        info_plist={
            "CFBundleName": "xdccMule",
            "CFBundleDisplayName": "xdccMule",
            "CFBundleShortVersionString": "1.7.0",
            "CFBundleVersion": "1.7.0",
            "NSHighResolutionCapable": True,
        },
    )
