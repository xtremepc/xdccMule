"""Linux package (Raspberry Pi OS / Debian): shell scripts parse, the tarball holds the expected
files with the pyproject version, ``avvia`` turns the configuration into the right arguments,
the systemd unit has the required protections, the installer refuses to run without root.

Nothing here touches the system or the network: the installer only reaches its root check."""
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
LINUX = PACKAGING / "linux"
BUILD = PACKAGING / "build_linux.sh"
SCRIPTS = [BUILD, LINUX / "install.sh", LINUX / "avvia", LINUX / "xdccmule-servizio",
           LINUX / "prova_docker.sh"]
PACKAGE_FILES = {"install.sh", "avvia", "xdccmule-servizio", "xdccmule.service", "LEGGIMI.txt"}
BASH = shutil.which("bash") or "/bin/bash"


def version() -> str:
    with open(ROOT / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def run(args, **kw) -> subprocess.CompletedProcess:
    kw.setdefault("timeout", 120)
    return subprocess.run(args, capture_output=True, text=True, **kw)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_parse(script):
    assert script.is_file(), script
    r = run([BASH, "-n", str(script)])
    assert r.returncode == 0, r.stderr
    assert script.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in script.read_text(encoding="utf-8")


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_shellcheck(script):
    sc = shutil.which("shellcheck")
    if not sc:
        pytest.skip("shellcheck non installato")
    r = run([sc, "-x", str(script)])
    assert r.returncode == 0, r.stdout + r.stderr


def test_build_makes_the_tarball_with_the_pyproject_version(tmp_path):
    out = tmp_path / "uscita"
    r = run([BASH, str(BUILD), "--uscita", str(out)], timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    v = version()
    tar_path = out / f"xdccmule-{v}-linux.tar.gz"
    assert tar_path.is_file(), list(out.iterdir())
    with tarfile.open(tar_path) as tar:
        members = {m.name: m for m in tar.getmembers()}
    top = f"xdccmule-{v}"
    files = {n[len(top) + 1:] for n, m in members.items() if m.isfile()}
    wheel = f"xdccmule-{v}-py3-none-any.whl"
    assert files == PACKAGE_FILES | {wheel}, files
    assert all(n == top or n.startswith(top + "/") for n in members)   # one folder
    assert not any("/._" in n for n in members)                        # no macOS metadata
    for name in ("install.sh", "avvia", "xdccmule-servizio"):
        assert members[f"{top}/{name}"].mode & stat.S_IXUSR, name
    # the wheel holds the program with the web page
    import zipfile
    with tarfile.open(tar_path) as tar:
        data = tar.extractfile(f"{top}/{wheel}").read()
    whl = tmp_path / wheel
    whl.write_bytes(data)
    names = zipfile.ZipFile(whl).namelist()
    assert "xdccmule/web/__main__.py" in names
    assert "xdccmule/web/static/index.html" in names
    assert not any("__pycache__" in n for n in names)


def test_build_reads_the_version_without_hard_coding_it():
    text = BUILD.read_text(encoding="utf-8")
    assert "pyproject.toml" in text
    assert version() not in text


def _fake_web(tmp_path: Path) -> Path:
    fake = tmp_path / "xdccmule-web"
    fake.write_text('#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done\n')
    fake.chmod(0o755)
    return fake


def _avvia(tmp_path: Path, conf_text: str | None, data_dir: Path | None = None):
    conf = tmp_path / "xdccmule.conf"
    if conf_text is not None:
        conf.write_text(conf_text, encoding="utf-8")
    if data_dir is None:
        data_dir = tmp_path / "dati"
        data_dir.mkdir(exist_ok=True)
    env = dict(os.environ, XDCCMULE_CONF=str(conf), XDCCMULE_WEB=str(_fake_web(tmp_path)),
               XDCCMULE_DATI=str(data_dir))
    return run([BASH, str(LINUX / "avvia")], env=env, timeout=30), data_dir


def test_avvia_passes_the_configuration_as_arguments(tmp_path):
    r, data = _avvia(tmp_path, "PORTA=8123\nCARTELLA='/srv/i miei file'\n"
                               "NOMI='raspberry.local nas.fritz.box'\n")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "--host", "0.0.0.0", "--port", "8123", "--data-dir", str(data),
        "--download-dir", "/srv/i miei file",
        "--allowed-host", "raspberry.local", "--allowed-host", "nas.fritz.box"]


def test_avvia_defaults_without_names(tmp_path):
    r, data = _avvia(tmp_path, "PORTA=9999\nCARTELLA=/srv/xdccmule\nNOMI=\n")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "--host", "0.0.0.0", "--port", "9999", "--data-dir", str(data),
        "--download-dir", "/srv/xdccmule"]


def test_avvia_without_configuration_uses_the_defaults(tmp_path):
    r, data = _avvia(tmp_path, None)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "--host", "0.0.0.0", "--port", "9999", "--data-dir", str(data),
        "--download-dir", "/srv/xdccmule"]


def test_avvia_stops_with_a_message_when_the_data_folder_is_missing(tmp_path):
    r, _ = _avvia(tmp_path, "PORTA=9999\n", data_dir=tmp_path / "manca")
    assert r.returncode != 0
    assert r.stdout == ""
    assert "cartella dei dati" in r.stderr


def test_avvia_production_defaults():
    text = (LINUX / "avvia").read_text(encoding="utf-8")
    assert '"${XDCCMULE_CONF:-/etc/xdccmule.conf}"' in text
    assert '"${XDCCMULE_WEB:-/opt/xdccmule/venv/bin/xdccmule-web}"' in text
    assert '"${XDCCMULE_DATI:-/var/lib/xdccmule}"' in text
    assert "exec " in text


def _unit() -> dict[str, list[str]]:
    keys: dict[str, list[str]] = {}
    for line in (LINUX / "xdccmule.service").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "[")) and "=" in line:
            k, v = line.split("=", 1)
            keys.setdefault(k.strip(), []).append(v.strip())
    return keys


def test_unit_has_the_required_directives():
    u = _unit()
    assert u["User"] == ["xdccmule"]
    assert u["Restart"] == ["on-failure"]
    assert u["NoNewPrivileges"] == ["yes"]
    assert u["PrivateTmp"] == ["yes"]
    assert u["ProtectSystem"] == ["full"]
    assert u["ExecStart"] == ["/opt/xdccmule/avvia"]
    assert u["RestartSec"] == ["10"]
    assert u["StartLimitBurst"] == ["5"]
    assert u["WantedBy"] == ["multi-user.target"]
    assert "strict" not in (LINUX / "xdccmule.service").read_text(encoding="utf-8")


@pytest.mark.skipif(os.geteuid() == 0, reason="la prova vuole un utente normale")
def test_install_without_root_stops_with_a_message():
    r = run([BASH, str(LINUX / "install.sh")], timeout=30)
    assert r.returncode != 0
    assert "sudo" in (r.stdout + r.stderr)


@pytest.mark.skipif(os.geteuid() == 0, reason="la prova vuole un utente normale")
@pytest.mark.parametrize("args", [["--porta", "abc"], ["--porta", "70000"],
                                  ["--cartella", "relativa"], ["--boh"],
                                  ["--elimina-dati"], ["--nome", "a b"]])
def test_install_refuses_bad_options(args):
    r = run([BASH, str(LINUX / "install.sh"), *args], timeout=30)
    assert r.returncode != 0
    assert "Errore" in r.stderr


def test_install_help_is_italian():
    r = run([BASH, str(LINUX / "install.sh"), "--help"], timeout=30)
    assert r.returncode == 0
    for opt in ("--cartella", "--porta", "--nome", "--disinstalla", "--elimina-dati"):
        assert opt in r.stdout


def test_install_uses_the_target_paths():
    text = (LINUX / "install.sh").read_text(encoding="utf-8")
    for p in ("/opt/xdccmule", "/var/lib/xdccmule", "/srv/xdccmule", "/etc/xdccmule.conf",
              "/etc/systemd/system/xdccmule.service", "/usr/local/bin/xdccmule-servizio",
              "/api/auth/state", "XDCCMULE_SENZA_SYSTEMD", "--system-site-packages",
              "python3-cryptography", "python3-venv", "python3-pip"):
        assert p in text, p
    assert re.search(r"\[web\]", text) and re.search(r"\[sshkeys\]", text)


def test_servizio_knows_its_commands():
    r = run([BASH, str(LINUX / "xdccmule-servizio")], timeout=30)
    assert r.returncode != 0
    for cmd in ("stato", "codice", "registro", "riavvia", "ferma", "avvia", "indirizzo"):
        assert cmd in r.stdout + r.stderr


def test_prova_docker_skips_when_docker_is_off(tmp_path):
    # an empty PATH-like folder with a docker that always fails stands for Docker off
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "docker").write_text("#!/bin/sh\nexit 1\n")
    (fake / "docker").chmod(0o755)
    env = dict(os.environ, PATH=f"{fake}{os.pathsep}{os.environ['PATH']}")
    r = run([BASH, str(LINUX / "prova_docker.sh")], env=env, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "Docker non attivo: prova saltata" in r.stdout
