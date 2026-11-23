"""Android project: manifest, Gradle settings and build script, checked as files (no Gradle,
no network). The APK itself is built by ``bash packaging/build_android.sh``."""
import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"
APP = ANDROID / "app"
MAIN = APP / "src" / "main"
MANIFEST = MAIN / "AndroidManifest.xml"
GRADLE_APP = APP / "build.gradle.kts"
BUILD = ROOT / "packaging" / "build_android.sh"
KOTLIN = MAIN / "java" / "it" / "xdccmule"
A = "{http://schemas.android.com/apk/res/android}"


def version() -> str:
    with open(ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def manifest() -> ET.Element:
    return ET.parse(MANIFEST).getroot()


def gradle() -> str:
    return GRADLE_APP.read_text(encoding="utf-8")


# ---------------------------------------------------------------------- manifest
def test_manifest_permissions():
    perms = {p.get(A + "name"): p for p in manifest().iter("uses-permission")}
    for name in ("INTERNET", "FOREGROUND_SERVICE", "FOREGROUND_SERVICE_SPECIAL_USE",
                 "POST_NOTIFICATIONS", "WAKE_LOCK", "ACCESS_WIFI_STATE",
                 "WRITE_EXTERNAL_STORAGE"):
        assert f"android.permission.{name}" in perms, name
    assert perms["android.permission.WRITE_EXTERNAL_STORAGE"].get(A + "maxSdkVersion") == "29"
    app = manifest().find("application")
    assert app.get(A + "requestLegacyExternalStorage") == "true"
    assert app.get(A + "networkSecurityConfig") == "@xml/network_security_config"
    assert app.get(A + "usesCleartextTraffic") in (None, "false")     # only via the config


def test_activity_is_portrait_with_adjust_resize():
    acts = list(manifest().iter("activity"))
    assert [a.get(A + "name") for a in acts] == [".MainActivity"]
    a = acts[0]
    assert a.get(A + "screenOrientation") == "portrait"
    assert a.get(A + "windowSoftInputMode") == "adjustResize"
    assert a.get(A + "exported") == "true"
    actions = [x.get(A + "name") for x in a.iter("action")]
    assert actions == ["android.intent.action.MAIN"]


def test_service_is_special_use_and_private():
    svcs = list(manifest().iter("service"))
    assert len(svcs) == 1
    s = svcs[0]
    assert s.get(A + "name") == ".MotoreService"
    assert s.get(A + "foregroundServiceType") == "specialUse"
    assert s.get(A + "exported") == "false"
    props = {p.get(A + "name") for p in s.iter("property")}
    assert "android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE" in props   # required on Android 14+


def test_cleartext_only_towards_127_0_0_1():
    cfg = ET.parse(MAIN / "res" / "xml" / "network_security_config.xml").getroot()
    base = cfg.find("base-config")
    assert base is not None and base.get("cleartextTrafficPermitted") == "false"
    domains = cfg.findall("domain-config")
    assert len(domains) == 1 and domains[0].get("cleartextTrafficPermitted") == "true"
    names = [(d.text or "").strip() for d in domains[0].iter("domain")]
    assert names == ["127.0.0.1"]
    assert domains[0].find("domain").get("includeSubdomains") in (None, "false")


def test_strings_are_italian_and_match_the_notification_text():
    strings = {s.get("name"): s.text for s in
               ET.parse(MAIN / "res" / "values" / "strings.xml").getroot().iter("string")}
    assert strings["app_name"] == "xdccMule"
    assert strings["canale_download"] == "Download"
    assert strings["notifica_attesa"] == "xdccMule · in attesa"
    assert strings["notifica_download"] == "xdccMule · %1$d download in corso · %2$s"
    assert strings["esci"] == "Esci"


# ---------------------------------------------------------------------- Gradle
def _value(name: str) -> str:
    m = re.search(rf"^\s*{name}\s*=\s*(.+?)\s*$", gradle(), re.M)
    assert m, name
    return m.group(1).strip('"')


def test_gradle_app_settings():
    assert _value("namespace") == "it.xdccmule"
    assert _value("applicationId") == "it.xdccmule"
    assert _value("minSdk") == "29"
    assert _value("targetSdk") == "36"
    assert _value("compileSdk") == "36"
    assert re.search(r'abiFilters \+= listOf\("arm64-v8a", "x86_64"\)', gradle())
    assert re.search(r'version = "3\.13"', gradle())          # Python on the phone


def test_version_name_and_code_follow_pyproject():
    v = version()
    assert _value("versionName") == v
    major, minor, patch = (int(x) for x in v.split("."))
    assert int(_value("versionCode")) == major * 10000 + minor * 100 + patch


def test_chaquopy_gets_pinned_android_packages_and_extracts_the_page():
    g = gradle()
    assert 'install("$ruota[web,sshkeys]")' in g
    for pin in ("cryptography==42.0.8", "aiohttp==3.10.10", "bcrypt==3.2.2"):
        assert f'install("{pin}")' in g, pin
    m = re.search(r'install\("asyncssh==2\.(\d+)\.\d+"\)', g)
    assert m and int(m.group(1)) < 24          # 2.24 needs cryptography >= 48
    assert re.search(r'extractPackages\([^)]*"xdccmule"', g)  # aiohttp serves real files


def test_gradle_versions_and_wrapper():
    root = (ANDROID / "build.gradle.kts").read_text(encoding="utf-8")
    assert 'id("com.android.application") version "8.13.2"' in root
    assert 'id("com.chaquo.python") version "17.2.0"' in root
    props = (ANDROID / "gradle" / "wrapper" / "gradle-wrapper.properties").read_text()
    assert "gradle-8.14.3-all.zip" in props
    assert (ANDROID / "gradle" / "wrapper" / "gradle-wrapper.jar").is_file()
    assert (ANDROID / "gradlew").stat().st_mode & 0o111


def test_kotlin_cookie_name_matches_the_server():
    from xdccmule.web.auth import COOKIE
    act = (KOTLIN / "MainActivity.kt").read_text(encoding="utf-8")
    assert f'const val COOKIE = "{COOKIE}"' in act
    assert 'const val HOST = "127.0.0.1"' in act


def test_service_calls_the_python_entry_points():
    svc = (KOTLIN / "MotoreService.kt").read_text(encoding="utf-8")
    assert 'getModule("xdccmule.android")' in svc
    for call in ('"Servizio"', '"avvia"', '"ferma"', '"stato"'):
        assert call in svc, call
    assert "FOREGROUND_SERVICE_TYPE_SPECIAL_USE" in svc
    assert "MediaScannerConnection.scanFile" in svc
    assert "60_000L" in svc and "2_000L" in svc       # automatic stop, notification refresh


def test_android_10_starts_the_engine_after_the_file_permission():
    """On Android 10 the first look at Download needs WRITE_EXTERNAL_STORAGE: wait for it."""
    act = (KOTLIN / "MainActivity.kt").read_text(encoding="utf-8")
    assert "if (!chiediPermessi()) avviaServizio()" in act
    assert "chiediPermessi()\n        avviaServizio()" not in act
    result = act[act.index("override fun onRequestPermissionsResult"):]
    result = result[:result.index("\n    }\n")]
    assert "SDK_INT != 29" in result                  # 11+: nothing waits on the answer
    assert "avviaServizio()" in result and "errore_permesso_file" in result
    riprova = act[act.index("riprova.setOnClickListener"):]
    riprova = riprova[:riprova.index("\n        }\n")]
    assert "mancaPermessoFile()" in riprova and "requestPermissions(" in riprova
    assert "POST_NOTIFICATIONS" in act                # 13+: still asked, never waited for
    strings = (MAIN / "res" / "values" / "strings.xml").read_text(encoding="utf-8")
    assert 'name="errore_permesso_file"' in strings and "Riprova" in strings


def test_no_notification_after_the_service_is_destroyed():
    svc = (KOTLIN / "MotoreService.kt").read_text(encoding="utf-8")
    destroy = svc[svc.index("override fun onDestroy()"):]
    destroy = destroy[:destroy.index("\n    }\n")]
    assert "distrutto = true" in destroy and "cancel(NOTIFICA)" in destroy
    for fn in ("private fun aggiorna(", "private fun aggiornaNotifica(", "private fun pronto("):
        body = svc[svc.index(fn):]
        assert "distrutto" in body[:body.index("\n    }\n")], fn


def test_activity_follows_light_and_dark():
    """uiMode is not handled by the activity: the page reloads with the new theme."""
    a = next(manifest().iter("activity"))
    assert "uiMode" not in (a.get(A + "configChanges") or "")


def _body(text: str, start: str) -> str:
    body = text[text.index(start):]
    return body[:body.index("\n    }\n")]


def test_reopening_during_esci_waits_and_starts_again():
    """Opened while Esci still saves the queue: a waiting screen, then a fresh start."""
    act = (KOTLIN / "MainActivity.kt").read_text(encoding="utf-8")
    svc = (KOTLIN / "MotoreService.kt").read_text(encoding="utf-8")
    assert "R.string.chiusura_in_corso" in _body(act, "override fun inChiusura()")
    assert "finishAndRemoveTask" not in _body(act, "override fun inChiusura()")
    assert "chiusura -> a.inChiusura()" in _body(svc, "fun ascolta(")
    esci = _body(svc, "private fun esci()")
    # only the pages open at Esci go away; one opened later makes the service start again
    assert esci.index("ascoltatori.clear()") < esci.index("it.chiudi()")
    assert "ascoltatori.isNotEmpty()" in esci and "riparti()" in esci
    assert "giro = null" in esci                         # avvia() schedules it again
    riparti = _body(svc, "private fun riparti()")
    assert "chiusura = false" in riparti and "avvia()" in riparti
    assert "finito = false" in riparti and "inPrimoPiano(" in riparti
    # the stop may end before the reopened page connects: then the page itself restarts it
    assert "finito = true" in esci
    assert "chiusura && finito -> riparti()" in _body(svc, "fun ascolta(")
    start = _body(svc, "override fun onStartCommand(")
    assert start.index("AZIONE_ESCI") < start.index("chiusura && finito")


# ---------------------------------------------------------------------- build script / repo
def test_build_script_parses():
    bash = shutil.which("bash") or "/bin/bash"
    r = subprocess.run([bash, "-n", str(BUILD)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_build_script_reads_the_version_and_keeps_the_signing_key():
    text = BUILD.read_text(encoding="utf-8")
    assert version() not in text                       # read from pyproject, not hard-coded
    assert "pyproject.toml" in text
    assert "dist/xdccMule-$VERSIONE.apk" in text
    assert "firma.jks" in text and "assembleRelease" in text
    for line in text.splitlines():                    # the key is never deleted
        if re.search(r"\brm\b", line):
            assert "FIRMA" not in line and "firma" not in line, line


def test_build_outputs_and_keys_stay_out_of_git():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    for entry in ("android/.gradle/", "android/build/", "android/app/build/",
                  "android/local.properties"):
        assert entry in ignored, entry
    assert not list(ANDROID.rglob("*.jks")) and not list(ANDROID.rglob("*.keystore"))


@pytest.mark.parametrize("density", ["mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"])
def test_launcher_icon_for_every_density(density):
    assert (MAIN / "res" / f"mipmap-{density}" / "ic_launcher_foreground.png").is_file()
