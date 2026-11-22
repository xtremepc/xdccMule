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
    r = await c.post("/api/auth/setup", json={"password": "abc"})
    assert r.status == 400 and "almeno" in (await r.json())["error"]
    r = await c.post("/api/auth/setup", json={"password": "segreta1"})
    assert r.status == 200
    assert c.engine.settings.web_password_hash.startswith("scrypt$")
    assert "segreta1" not in (c.engine.data_dir / "settings.json").read_text()
    assert (await c.get("/api/state")).status == 200      # setup logs in
    r = await c.post("/api/auth/setup", json={"password": "altra123"})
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
    r = await c.put("/api/settings", json={"web_require_password": False})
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
    r = await c.put("/api/settings", json={"web_require_password": False},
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
