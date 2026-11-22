"""Web access: password hashing, signed sessions, login limits, setup, CSRF (Origin)."""
import stat

import pytest

from webutil import ORIGIN_EVIL, origin_of
from xdccmule.web import auth
from xdccmule.web.auth import LoginLimiter, Sessions, hash_password, verify_password


# ---------------------------------------------------------------------- primitives
def test_hash_format_and_verify():
    h = hash_password("segreta1")
    kind, salt, digest = h.split("$")
    assert kind == "scrypt" and len(bytes.fromhex(salt)) == 16 and len(bytes.fromhex(digest)) >= 32
    assert verify_password("segreta1", h)
    assert not verify_password("segreta2", h)
    assert hash_password("segreta1") != h                  # a new salt every time
    for bad in ("", "scrypt$zz$11", "md5$00$00", "scrypt$00", "x"):
        assert not verify_password("segreta1", bad)


def test_scrypt_parameters(monkeypatch):
    seen = {}
    real = auth.hashlib.scrypt

    def spy(password, **kw):
        seen.update(kw)
        return real(password, **kw)
    monkeypatch.setattr(auth.hashlib, "scrypt", spy)
    hash_password("abcdef")
    assert (seen["n"], seen["r"], seen["p"], len(seen["salt"])) == (2**14, 8, 1, 16)


def test_verify_uses_constant_time_compare(monkeypatch):
    calls = []
    real = auth.hmac.compare_digest
    monkeypatch.setattr(auth.hmac, "compare_digest",
                        lambda a, b: calls.append(1) or real(a, b))
    verify_password("abcdef", hash_password("abcdef"))
    assert calls


def test_secret_file_is_private_and_reused(tmp_path):
    path = tmp_path / "web_secret"
    a = Sessions(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    b = Sessions(path)
    token = a.issue("scrypt$00$11")
    assert b.valid(token, "scrypt$00$11")                  # same secret after a restart


def test_session_expiry_tampering_and_password_version(tmp_path):
    now = [1_000_000.0]
    s = Sessions(tmp_path / "web_secret", clock=lambda: now[0])
    token = s.issue("hash-1")
    assert s.valid(token, "hash-1")
    assert not s.valid(token, "hash-2")                    # password changed: invalid
    assert not s.valid(token[:-1] + ("0" if token[-1] != "0" else "1"), "hash-1")
    assert not s.valid("", "hash-1") and not s.valid("a.b.c", "hash-1")
    now[0] += auth.SESSION_DAYS * 86400 - 10
    assert s.valid(token, "hash-1")
    now[0] += 20
    assert not s.valid(token, "hash-1")                    # 30 days later
    fresh = s.issue("hash-1")
    s.rotate()
    assert not s.valid(fresh, "hash-1")


def test_login_limiter_window():
    now = [0.0]
    lim = LoginLimiter(clock=lambda: now[0])
    for _ in range(4):
        lim.failed("1.2.3.4")
    assert not lim.blocked("1.2.3.4")
    lim.failed("1.2.3.4")
    assert lim.blocked("1.2.3.4") and not lim.blocked("5.6.7.8")
    now[0] += 61
    assert not lim.blocked("1.2.3.4")


# ---------------------------------------------------------------------- HTTP flows
async def test_setup_then_login_logout(web):
    c = await web(require=True, password=None)
    st = await (await c.get("/api/auth/state")).json()
    assert st == {"require_password": True, "password_set": False, "authenticated": False,
                  "setup_needed": True}
    r = await c.get("/api/state")
    assert r.status == 401 and (await r.json())["setup"] is True
    from xdccmule.web.server import STATE
    code = c.app[STATE].setup_code
    r = await c.post("/api/auth/setup", json={"password": "abc", "code": code})
    assert r.status == 400 and "almeno" in (await r.json())["error"]
    r = await c.post("/api/auth/setup", json={"password": "segreta1", "code": code})
    assert r.status == 200
    assert c.engine.settings.web_password_hash.startswith("scrypt$")
    assert "segreta1" not in (c.engine.data_dir / "settings.json").read_text()
    assert (await c.get("/api/state")).status == 200      # setup logs in
    r = await c.post("/api/auth/setup", json={"password": "altra123", "code": code})
    assert r.status == 409                                 # only once
    await c.post("/api/auth/logout")
    assert (await c.get("/api/state")).status == 401
    r = await c.post("/api/auth/login", json={"password": "sbagliata"})
    assert r.status == 401 and (await r.json())["error"] == "Password errata."
    r = await c.post("/api/auth/login", json={"password": "segreta1"})
    assert r.status == 200
    cookie = r.cookies["xm_session"]
    assert cookie["httponly"] and cookie["samesite"] == "Strict"
    assert int(cookie["max-age"]) == 30 * 86400
    assert (await c.get("/api/state")).status == 200


async def test_too_many_wrong_logins(web):
    c = await web(password="segreta1")
    for _ in range(5):
        assert (await c.post("/api/auth/login", json={"password": "no"})).status == 401
    r = await c.post("/api/auth/login", json={"password": "segreta1"})   # even the right one
    assert r.status == 429
    assert (await r.json())["error"] == "Troppi tentativi sbagliati: riprova fra un minuto."


async def test_disable_password_and_come_back_without(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    r = await c.put("/api/settings", json={"web_require_password": False,
                                           "current_password": "segreta1"})
    assert r.status == 200
    c.session.cookie_jar.clear()
    assert (await c.get("/api/state")).status == 200
    st = await (await c.get("/api/auth/state")).json()
    assert st["require_password"] is False and st["authenticated"] is True
    # turning it back on needs a password already set (here it is) and keeps us in
    r = await c.put("/api/settings", json={"web_require_password": True})
    assert r.status == 200
    assert (await c.get("/api/state")).status == 200


async def test_enable_password_without_one_is_refused(web):
    c = await web(require=False, password=None)
    r = await c.put("/api/settings", json={"web_require_password": True})
    assert r.status == 400 and (await r.json())["error"] == "Imposta prima una password."


async def test_change_password_invalidates_other_sessions(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    other = await c.another()
    await other.login("segreta1")
    assert (await other.get("/api/state")).status == 200
    r = await c.post("/api/settings/password", json={"current": "sbagliata", "new": "nuova123"})
    assert r.status == 400 and (await r.json())["error"] == "La password attuale non è corretta."
    r = await c.post("/api/settings/password", json={"current": "segreta1", "new": "nuova123"})
    assert r.status == 200
    assert (await c.get("/api/state")).status == 200       # this browser stays in
    assert (await other.get("/api/state")).status == 401   # the other one is out
    assert (await other.post("/api/auth/login", json={"password": "segreta1"})).status == 401
    assert (await other.post("/api/auth/login", json={"password": "nuova123"})).status == 200


async def test_set_password_while_open(web):
    c = await web(require=False, password=None)
    r = await c.post("/api/settings/password", json={"new": "prima123"})
    assert r.status == 200 and verify_password("prima123", c.engine.settings.web_password_hash)
    # once set, the current one is required
    r = await c.post("/api/settings/password", json={"new": "seconda1"})
    assert r.status == 400


# ---------------------------------------------------------------------- Review Focus 1
PROTECTED = [
    ("GET", "/api/state"), ("POST", "/api/search"), ("POST", "/api/search/cancel"),
    ("POST", "/api/search/1/close"), ("POST", "/api/downloads"),
    ("POST", "/api/downloads/x/stop"), ("POST", "/api/downloads/x/resume"),
    ("POST", "/api/downloads/x/remove"), ("GET", "/api/archive"), ("PUT", "/api/archive"),
    ("POST", "/api/archive/import"), ("POST", "/api/archive/verify"),
    ("POST", "/api/archive/disable-failing"), ("GET", "/api/settings"),
    ("PUT", "/api/settings"), ("POST", "/api/settings/password"),
    ("POST", "/api/news/refresh"), ("GET", "/api/log"),
]


async def test_every_api_needs_a_session(web):
    c = await web(password="segreta1")
    for method, path in PROTECTED:
        r = await c.request(method, path, json={})
        assert r.status == 401, (method, path, r.status)
    assert (await c.get("/api/nonesiste")).status == 401   # unknown routes too
    # the WebSocket is refused before the upgrade
    with pytest.raises(Exception) as exc:
        await c.ws_connect("/ws")
    assert "401" in str(exc.value)
    # the login page itself is public
    assert (await c.get("/")).status == 200
    assert (await c.get("/api/auth/state")).status == 200


async def test_forged_cookie_is_refused(web):
    c = await web(password="segreta1")
    c.session.cookie_jar.update_cookies({"xm_session": "9999999999.abc.def"})
    assert (await c.get("/api/state")).status == 401


# ---------------------------------------------------------------------- Review Focus 2
async def test_csrf_from_another_site_is_refused(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    for headers in ({"Origin": ORIGIN_EVIL}, {"Origin": "null"},
                    {"Sec-Fetch-Site": "cross-site"}):
        r = await c.put("/api/settings", json={"web_require_password": False}, headers=headers)
        assert r.status == 403, headers
        assert "altro sito" in (await r.json())["error"]
    assert c.engine.settings.web_require_password is True
    r = await c.post("/api/auth/login", json={"password": "segreta1"},
                     headers={"Origin": ORIGIN_EVIL})
    assert r.status == 403
    with pytest.raises(Exception) as exc:
        await c.ws_connect("/ws", headers={"Origin": ORIGIN_EVIL})
    assert "403" in str(exc.value)
    # the same page is fine
    r = await c.put("/api/settings", json={"web_require_password": False,
                                           "current_password": "segreta1"},
                    headers={"Origin": origin_of(c)})
    assert r.status == 200


async def test_csrf_checked_also_without_password(web):
    c = await web(require=False, password=None)
    r = await c.post("/api/downloads/x/remove", json={}, headers={"Origin": ORIGIN_EVIL})
    assert r.status == 403
    ws = await c.ws_connect("/ws", headers={"Origin": origin_of(c)})
    assert (await ws.receive_json())["type"] == "hello"
    await ws.close()


async def test_security_headers(web):
    c = await web(require=False, password=None)
    r = await c.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    r = await c.get("/api/state")
    assert r.headers["Cache-Control"] == "no-store"


# ---------------------------------------------------------------------- review fixes
async def test_parallel_wrong_logins_are_limited(web):
    import asyncio
    c = await web(password="segreta1")
    rs = await asyncio.gather(*(c.post("/api/auth/login", json={"password": "no"})
                                for _ in range(20)))
    codes = [r.status for r in rs]
    assert codes.count(401) <= 5 and codes.count(429) >= 15, codes


async def test_parallel_wrong_current_passwords_are_limited(web):
    import asyncio
    c = await web(password="segreta1")
    await c.login("segreta1")
    rs = await asyncio.gather(*(c.post("/api/settings/password",
                                       json={"current": "no", "new": "nuova123"})
                                for _ in range(20)))
    codes = [r.status for r in rs]
    assert codes.count(400) <= 5 and codes.count(429) >= 15, codes


def test_global_failure_cap():
    now = [0.0]
    lim = LoginLimiter(clock=lambda: now[0])
    for i in range(30):
        assert lim.begin(f"10.0.0.{i}")
        lim.end(f"10.0.0.{i}", ok=False)
    assert not lim.begin("10.0.1.1")                       # 30 failures/minute everywhere
    now[0] += 61
    assert lim.begin("10.0.1.1")


def test_success_releases_the_reservation():
    lim = LoginLimiter()
    for _ in range(10):
        assert lim.begin("1.1.1.1")
        lim.end("1.1.1.1", ok=True)
    assert not lim.blocked("1.1.1.1")


@pytest.mark.parametrize("host", ["127.0.0.1", "192.168.1.20:9999", "[::1]:9999", "localhost",
                                  "LOCALHOST:9999"])
def test_host_allowed_accepts_ips_and_local_names(host):
    assert auth.host_allowed(host, ())


def test_host_allowed_names(monkeypatch):
    monkeypatch.setattr(auth.socket, "gethostname", lambda: "raspberrypi")
    assert auth.host_allowed("raspberrypi:9999", ())
    assert auth.host_allowed("raspberrypi.local:9999", ())
    assert auth.host_allowed("mulo.casa:9999", ("mulo.casa",))
    for bad in ("evil.example", "evil.example:9999", "raspberrypi.evil.example", "", None):
        assert not auth.host_allowed(bad, ())


async def test_dns_rebinding_host_is_refused(web):
    c = await web(require=False, password=None)
    evil = {"Host": "evil.example:9999"}
    for path in ("/api/state", "/", "/icons/download.png"):
        r = await c.get(path, headers=evil)
        assert r.status == 403, path
    r = await c.get("/api/state", headers=evil)
    assert (await r.json())["error"] == "Richiesta rifiutata: indirizzo non riconosciuto."
    with pytest.raises(Exception) as exc:
        await c.ws_connect("/ws", headers=evil)
    assert "403" in str(exc.value)
    assert (await c.get("/api/state")).status == 200


async def test_allowed_host_option(web):
    c = await web(require=False, password=None, allowed_hosts=["mulo.casa"])
    assert (await c.get("/api/state", headers={"Host": "mulo.casa:9999"})).status == 200


async def test_setup_needs_the_code_from_the_log(web):
    from xdccmule.web.server import STATE
    c = await web(require=True, password=None)
    code = c.app[STATE].setup_code
    assert code and len(code) == 6 and code.isdigit()
    r = await c.post("/api/auth/setup", json={"password": "segreta1"})
    assert r.status == 403 and "Codice" in (await r.json())["error"]
    r = await c.post("/api/auth/setup", json={"password": "segreta1", "code": "000000"
                                              if code != "000000" else "111111"})
    assert r.status == 403
    assert c.engine.settings.web_password_hash == ""
    r = await c.post("/api/auth/setup", json={"password": "segreta1", "code": code})
    assert r.status == 200
    assert c.app[STATE].setup_code is None


async def test_no_setup_code_when_a_password_exists(web):
    from xdccmule.web.server import STATE
    c = await web(password="segreta1")
    assert c.app[STATE].setup_code is None


def test_private_json_files(tmp_path):
    from xdccmule.core.archive import ArchiveStore
    from xdccmule.core.settings import Settings, save_settings
    save_settings(tmp_path / "settings.json", Settings(download_dir=str(tmp_path)))
    ArchiveStore(tmp_path / "archive.json").save([])
    for name in ("settings.json", "archive.json"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


async def test_turning_the_password_off_needs_the_current_one(web):
    c = await web(password="segreta1")
    await c.login("segreta1")
    r = await c.put("/api/settings", json={"web_require_password": False})
    assert r.status == 403
    assert (await r.json())["error"] == "Per disattivare la password scrivi quella attuale."
    r = await c.put("/api/settings", json={"web_require_password": False,
                                           "current_password": "sbagliata"})
    assert r.status == 403 and c.engine.settings.web_require_password is True
    r = await c.put("/api/settings", json={"web_require_password": False,
                                           "current_password": "segreta1"})
    assert r.status == 200 and c.engine.settings.web_require_password is False


async def test_old_world_readable_files_are_tightened(web, tmp_path):
    from xdccmule.core.engine import Engine
    e = Engine(tmp_path / "vecchi", tmp_path / "dl")
    e.save_settings()
    e.archive.save([])
    for p in (e.settings_path, e.archive.path):
        p.chmod(0o644)
    await web(require=False, engine=e)
    for p in (e.settings_path, e.archive.path):
        assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_global_cap_counts_requests_in_flight():
    lim = LoginLimiter(global_failures=3)
    assert all(lim.begin(f"10.0.0.{i}") for i in range(3))
    assert not lim.begin("10.0.0.9")                       # three checks already running
    lim.end("10.0.0.0", ok=True)
    assert lim.begin("10.0.0.9")


async def test_setup_code_with_non_ascii_is_refused_not_500(web):
    c = await web(require=True, password=None)
    for bad in ("12345é", "١٢٣٤٥٦", "12345", "1234567", "12 456"):
        r = await c.post("/api/auth/setup", json={"password": "segreta1", "code": bad})
        assert r.status == 403 and "Codice" in (await r.json())["error"], bad
    assert c.engine.settings.web_password_hash == ""


async def test_requests_are_refused_once_shutting_down(web):
    from xdccmule.web.server import STATE
    c = await web(require=False)
    assert (await c.get("/api/state")).status == 200
    c.app[STATE].shutting_down = True
    r = await c.get("/api/state")
    assert r.status == 503 and "arresto" in (await r.json())["error"]
