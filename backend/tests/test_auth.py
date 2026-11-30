"""Sign-in, roles and approval (plan/auth/SKILL.md §7)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from market import auth
from market.api import main
from market.db import init_db
from market.models import User

BOARD = {"targets": [{"id": "SPX", "regime": {"state": "BULL", "alerts": []}}]}


def _claims(credential: str) -> dict:
    if credential == "bad":
        raise auth.InvalidToken("bad signature")
    return {"sub": f"sub-{credential}", "email": f"{credential}@gmail.com", "email_verified": True, "name": credential}


@pytest.fixture
def db(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    init_db(eng)
    Session = sessionmaker(eng, expire_on_commit=False)

    def get_db():
        with Session() as s:
            yield s

    monkeypatch.setattr(main, "GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setattr(auth, "verify_google_token", _claims)
    # Endpoints past the auth check get small fixed data instead of building from prices.
    monkeypatch.setattr(main, "cached_strategy", lambda store: {"targets": {}})
    monkeypatch.setattr(main, "cached_dashboard", lambda store, group="market": BOARD)
    main.app.dependency_overrides[auth.get_db] = get_db
    main.app.dependency_overrides[main.get_store] = lambda: None
    yield Session
    main.app.dependency_overrides.clear()


def client() -> TestClient:
    return TestClient(main.app, base_url="https://testserver")  # the cookie is Secure


def sign_in(name: str) -> tuple[TestClient, dict]:
    c = client()
    r = c.post("/api/auth/google", json={"credential": name})
    assert r.status_code == 200, r.text
    return c, r.json()["user"]


def test_first_user_is_admin_then_others_wait_for_approval(db):
    a, ua = sign_in("alice")
    assert (ua["role"], ua["status"]) == ("admin", "active")
    assert a.get("/api/strategy/overview").status_code == 200
    assert a.get("/api/auth/me").json()["user"]["email"] == "alice@gmail.com"

    b, ub = sign_in("bob")
    assert (ub["role"], ub["status"]) == ("member", "pending")
    r = b.get("/api/strategy/overview")
    assert r.status_code == 403 and r.json()["detail"] == "pending"
    assert b.get("/api/auth/me").json()["user"]["status"] == "pending"
    assert b.get("/api/dashboard").json()["targets"][0]["regime"] is None  # pending = no strategy
    assert b.get("/api/admin/users").status_code == 403

    users = a.get("/api/admin/users").json()["users"]
    assert [u["email"] for u in users] == ["bob@gmail.com", "alice@gmail.com"]  # pending first
    r = a.post(f"/api/admin/users/{ub['id']}", json={"status": "active"})
    assert r.status_code == 200 and r.json()["user"]["reviewed_by"] == ua["id"]

    assert b.get("/api/strategy/overview").status_code == 200
    assert b.get("/api/dashboard").json()["targets"][0]["regime"]["state"] == "BULL"

    # Signing in again is the same account, still the only admin.
    _, again = sign_in("alice")
    assert again["id"] == ua["id"] and again["role"] == "admin"


def test_anonymous_and_forged_cookie_are_blocked(db):
    sign_in("alice")
    forged = client()
    forged.cookies.set(auth.SESSION_COOKIE, "forged")
    for c in (client(), forged):
        assert c.get("/api/strategy/signals").status_code == 401
        assert c.get("/api/strategy/1/SPX").status_code == 401
        assert c.get("/api/strategy/overview").status_code == 401
        assert c.post("/api/jobs/run").status_code == 401
        assert c.get("/api/admin/users").status_code == 401
        r = c.get("/api/dashboard")
        assert r.status_code == 200 and all(t["regime"] is None for t in r.json()["targets"])
        assert c.get("/api/stocks").json()["targets"][0]["regime"] is None
        assert c.get("/api/auth/me").json() == {"user": None, "google_client_id": "test-client"}

    assert client().post("/api/auth/google", json={"credential": "bad"}).status_code == 401
    with db() as s:
        assert s.query(User).count() == 1  # a rejected token creates nobody


def test_disable_logs_out_and_last_admin_is_protected(db):
    a, ua = sign_in("alice")
    b, ub = sign_in("bob")
    a.post(f"/api/admin/users/{ub['id']}", json={"status": "active"})
    assert b.get("/api/strategy/overview").status_code == 200

    assert a.post(f"/api/admin/users/{ub['id']}", json={"status": "disabled"}).status_code == 200
    assert b.get("/api/strategy/overview").status_code == 401  # old cookie stops working at once
    assert b.get("/api/auth/me").json()["user"] is None
    assert client().post("/api/auth/google", json={"credential": "bob"}).status_code == 403  # no new session

    r = a.post(f"/api/admin/users/{ua['id']}", json={"role": "member"})
    assert r.status_code == 400
    assert a.post(f"/api/admin/users/{ua['id']}", json={"status": "disabled"}).status_code == 400
    assert a.get("/api/auth/me").json()["user"]["role"] == "admin"

    # Re-enabled (a rejected user can be let in later) and promoted: now alice may step down.
    a.post(f"/api/admin/users/{ub['id']}", json={"status": "active", "role": "admin"})
    b2, _ = sign_in("bob")
    assert b2.post(f"/api/admin/users/{ua['id']}", json={"role": "member"}).status_code == 200
    assert a.get("/api/admin/users").status_code == 403


def test_logout_and_bad_input(db):
    a, ua = sign_in("alice")
    assert a.post(f"/api/admin/users/{ua['id']}", json={"status": "pending"}).status_code == 400
    assert a.post(f"/api/admin/users/{ua['id']}", json={"role": "owner"}).status_code == 400
    assert a.post("/api/admin/users/999", json={"status": "active"}).status_code == 404
    assert a.post("/api/auth/logout").status_code == 200
    assert a.get("/api/strategy/overview").status_code == 401


def test_sign_in_disabled_without_client_id(db, monkeypatch):
    monkeypatch.setattr(main, "GOOGLE_CLIENT_ID", "")
    assert client().post("/api/auth/google", json={"credential": "alice"}).status_code == 503


def test_email_alerts_switch(db):
    a, _ = sign_in("alice")
    b, _ = sign_in("bob")  # pending
    r = a.post("/api/auth/me", json={"email_alerts": False})
    assert r.status_code == 200 and r.json()["user"]["email_alerts"] is False
    assert a.get("/api/auth/me").json()["user"]["email_alerts"] is False
    assert b.post("/api/auth/me", json={"email_alerts": False}).status_code == 403
    assert client().post("/api/auth/me", json={"email_alerts": False}).status_code == 401


def _redirect_sign_in(c: TestClient, credential: str, csrf: str | None = "t", form_csrf: str = "t"):
    if csrf is not None:
        c.cookies.set("g_csrf_token", csrf)
    return c.post(
        "/api/auth/google/redirect",
        data={"credential": credential, "g_csrf_token": form_csrf},
        follow_redirects=False,
    )


def test_redirect_mode_sign_in_sets_cookie_and_returns_to_site(db):
    c = client()
    r = _redirect_sign_in(c, "alice")
    assert r.status_code == 303 and r.headers["location"] == "/?login=ok"
    me = c.get("/api/auth/me").json()["user"]
    assert me["email"] == "alice@gmail.com" and me["role"] == "admin"
    assert c.get("/api/strategy/overview").status_code == 200

    # The browser may not send Google's CSRF cookie on this cross-site POST: still fine.
    c2 = client()
    assert _redirect_sign_in(c2, "bob", csrf=None).headers["location"] == "/?login=ok"
    assert c2.get("/api/auth/me").json()["user"]["status"] == "pending"


def test_redirect_mode_errors_go_back_with_a_reason(db, monkeypatch):
    c = client()
    assert _redirect_sign_in(c, "bad").headers["location"] == "/?login_error=invalid"
    assert _redirect_sign_in(c, "alice", csrf="a", form_csrf="b").headers["location"] == "/?login_error=csrf"
    assert _redirect_sign_in(c, "").headers["location"] == "/?login_error=invalid"
    assert c.get("/api/auth/me").json()["user"] is None

    a, _ = sign_in("alice")
    _, ub = sign_in("bob")
    a.post(f"/api/admin/users/{ub['id']}", json={"status": "disabled"})
    assert _redirect_sign_in(client(), "bob").headers["location"] == "/?login_error=disabled"

    monkeypatch.setattr(main, "GOOGLE_CLIENT_ID", "")
    assert _redirect_sign_in(client(), "alice").headers["location"] == "/?login_error=not_configured"


def test_jobs_run_accepts_api_key(db, monkeypatch):
    from market import config

    monkeypatch.setattr(config, "JOBS_API_KEY", "s3cret")
    monkeypatch.setattr(main.daily, "is_running", lambda: False)
    monkeypatch.setattr(main, "_run_job_and_warm", lambda full: None)

    r = client().post("/api/jobs/run", headers={"X-API-Key": "s3cret"})
    assert r.status_code == 202 and r.json() == {"status": "started", "full": False}
    r = client().post("/api/jobs/run", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401 and r.json()["detail"] == "invalid API key"
    assert client().post("/api/jobs/run").status_code == 401  # no key, not signed in

    # A signed-in admin still works without a key; a pending member does not.
    a, _ = sign_in("alice")
    assert a.post("/api/jobs/run").status_code == 202
    b, _ = sign_in("bob")
    assert b.post("/api/jobs/run").status_code == 403


def test_jobs_api_key_disabled_when_unset(db, monkeypatch):
    from market import config

    monkeypatch.setattr(config, "JOBS_API_KEY", "")
    assert client().post("/api/jobs/run", headers={"X-API-Key": ""}).status_code == 401
    r = client().post("/api/jobs/run", headers={"X-API-Key": "anything"})
    assert r.status_code == 503 and "JOBS_API_KEY unset" in r.json()["detail"]
