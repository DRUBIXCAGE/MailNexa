"""Login system: one superadmin from .env, superadmin-managed users, sessions, lockout, route protection."""

from __future__ import annotations

import re
import uuid

import pytest

from app.core.config import get_app_settings
from app.main import app as fastapi_app
from app.models.user import User
from app.services.auth_service import SESSION_COOKIE, ensure_superadmin_from_env

from tests.test_concurrency_and_deliverability import test_env  # noqa: F401  (fixture import)

pytestmark = pytest.mark.real_auth

ADMIN_EMAIL = "owner@mailnexa.io"
ADMIN_PASS = "Owner-Pass-2026!"
PUBLIC = {
    ("GET", "/api/health"),
    ("GET", "/api/auth/status"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
}


@pytest.fixture()
def env(test_env, monkeypatch):  # noqa: F811
    client, SessionMaker, mp = test_env
    mp.setenv("SUPERADMIN_EMAIL", ADMIN_EMAIL)
    mp.setenv("SUPERADMIN_PASSWORD", ADMIN_PASS)
    mp.setenv("COOKIE_SECURE", "false")  # TestClient talks plain http
    get_app_settings.cache_clear()
    with SessionMaker() as db:
        assert ensure_superadmin_from_env(db) == "created"
    return client, SessionMaker


def _login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_every_api_route_requires_login_except_public_ones(env):
    client, _ = env
    client.cookies.clear()
    checked = 0
    fastapi_app.openapi_schema = None
    for raw_path, ops in fastapi_app.openapi()["paths"].items():
        if not raw_path.startswith("/api/"):
            continue
        path = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), raw_path)
        for method in ops:
            method = method.upper()
            if (method, raw_path) in PUBLIC:
                continue
            res = client.request(method, path)
            assert res.status_code == 401, f"{method} {raw_path} answered {res.status_code} without login"
            checked += 1
    assert checked > 50


def test_unsubscribe_link_stays_public(env):
    client, _ = env
    client.cookies.clear()
    res = client.get("/u/not-a-real-token")
    assert res.status_code != 401


def test_superadmin_bootstrap_is_single_and_never_overwritten(env, monkeypatch):
    client, SessionMaker = env
    monkeypatch.setenv("SUPERADMIN_EMAIL", "someone-else@mailnexa.io")
    monkeypatch.setenv("SUPERADMIN_PASSWORD", "Another-Pass-99")
    get_app_settings.cache_clear()
    with SessionMaker() as db:
        assert ensure_superadmin_from_env(db) == "exists"
        admins = [u for u in db.query(User).all() if u.role == "superadmin"]
        assert [a.email for a in admins] == [ADMIN_EMAIL]
    assert client.get("/api/auth/status").json() == {"setup_required": False}


def test_weak_env_password_is_refused(test_env, monkeypatch):  # noqa: F811
    _client, SessionMaker, _ = test_env
    monkeypatch.setenv("SUPERADMIN_EMAIL", ADMIN_EMAIL)
    monkeypatch.setenv("SUPERADMIN_PASSWORD", "short")
    get_app_settings.cache_clear()
    with SessionMaker() as db:
        assert ensure_superadmin_from_env(db) == "invalid_env"
        assert db.query(User).count() == 0


def test_login_logout_and_cookie_flags(env):
    client, _ = env
    bad = _login(client, ADMIN_EMAIL, "wrong-password-1")
    assert bad.status_code == 401 and bad.json()["detail"] == "Incorrect email or password."
    unknown = _login(client, "nobody@mailnexa.io", ADMIN_PASS)
    assert unknown.json()["detail"] == "Incorrect email or password."

    ok = _login(client, ADMIN_EMAIL.upper(), ADMIN_PASS)
    assert ok.status_code == 200 and ok.json()["role"] == "superadmin"
    set_cookie = ok.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie

    assert client.get("/api/auth/me").json()["email"] == ADMIN_EMAIL
    assert client.get("/api/dashboard").status_code == 200

    assert client.post("/api/auth/logout").status_code == 204
    client.cookies.clear()
    assert client.get("/api/dashboard").status_code == 401


def test_superadmin_creates_user_who_must_change_password(env):
    client, _ = env
    _login(client, ADMIN_EMAIL, ADMIN_PASS)
    created = client.post(
        "/api/users", json={"email": "Staff@Shopmail.io", "name": "Staff", "password": "Temp-Pass-123"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["role"] == "user" and created.json()["must_change_password"] is True
    dup = client.post("/api/users", json={"email": "staff@shopmail.io", "password": "Temp-Pass-123"})
    assert dup.status_code == 400
    weak = client.post("/api/users", json={"email": "x@shopmail.io", "password": "123"})
    assert weak.status_code == 400 and "at least" in weak.json()["detail"]

    staff = type(client)(fastapi_app)
    assert _login(staff, "staff@shopmail.io", "Temp-Pass-123").status_code == 200
    blocked = staff.get("/api/orders")
    assert blocked.status_code == 403 and blocked.json()["detail"] == "password_change_required"
    changed = staff.post(
        "/api/auth/change-password",
        json={"current_password": "Temp-Pass-123", "new_password": "Staff-Own-Pass-7"},
    )
    assert changed.status_code == 200 and changed.json()["must_change_password"] is False
    assert staff.get("/api/orders").status_code == 200

    # Normal users can't manage users.
    assert staff.get("/api/users").status_code == 403
    assert staff.post("/api/users", json={"email": "y@shopmail.io", "password": "Temp-Pass-123"}).status_code == 403


def test_superadmin_is_protected_and_user_controls_work(env):
    client, _ = env
    _login(client, ADMIN_EMAIL, ADMIN_PASS)
    users = client.get("/api/users").json()
    admin_id = next(u["id"] for u in users if u["role"] == "superadmin")
    assert client.delete(f"/api/users/{admin_id}").status_code == 400
    assert client.patch(f"/api/users/{admin_id}", json={"is_active": False}).status_code == 400
    assert client.post(f"/api/users/{admin_id}/reset-password", json={"new_password": "Hijack-Pass-11"}).status_code == 400

    uid = client.post(
        "/api/users", json={"email": "ops@shopmail.io", "password": "Ops-Pass-1234", "must_change_password": False}
    ).json()["id"]
    ops = type(client)(fastapi_app)
    _login(ops, "ops@shopmail.io", "Ops-Pass-1234")
    assert ops.get("/api/orders").status_code == 200

    # Disabling signs the user out immediately and blocks login.
    assert client.patch(f"/api/users/{uid}", json={"is_active": False}).json()["is_active"] is False
    assert ops.get("/api/orders").status_code == 401
    assert "disabled" in _login(ops, "ops@shopmail.io", "Ops-Pass-1234").json()["detail"]

    # Reset password: old one stops working, user must change the new one.
    client.patch(f"/api/users/{uid}", json={"is_active": True})
    reset = client.post(f"/api/users/{uid}/reset-password", json={"new_password": "Reset-Pass-5678"})
    assert reset.status_code == 200 and reset.json()["must_change_password"] is True
    assert _login(ops, "ops@shopmail.io", "Ops-Pass-1234").status_code == 401
    assert _login(ops, "ops@shopmail.io", "Reset-Pass-5678").status_code == 200

    assert client.delete(f"/api/users/{uid}").status_code == 204
    assert ops.get("/api/auth/me").status_code == 401


def test_lockout_after_repeated_wrong_passwords(env, monkeypatch):
    client, SessionMaker = env
    for _ in range(5):
        assert _login(client, ADMIN_EMAIL, "not-the-password").status_code == 401
    locked = _login(client, ADMIN_EMAIL, ADMIN_PASS)
    assert locked.status_code == 401 and "Try again in" in locked.json()["detail"]
    with SessionMaker() as db:
        admin = db.query(User).filter(User.email == ADMIN_EMAIL).one()
        admin.locked_until = None
        db.commit()
    assert _login(client, ADMIN_EMAIL, ADMIN_PASS).status_code == 200


def test_change_password_signs_out_other_devices(env):
    client, _ = env
    other = type(client)(fastapi_app)
    _login(client, ADMIN_EMAIL, ADMIN_PASS)
    _login(other, ADMIN_EMAIL, ADMIN_PASS)
    wrong = client.post(
        "/api/auth/change-password", json={"current_password": "nope-nope-nope", "new_password": "Brand-New-Pass-1"}
    )
    assert wrong.status_code == 400
    ok = client.post(
        "/api/auth/change-password", json={"current_password": ADMIN_PASS, "new_password": "Brand-New-Pass-1"}
    )
    assert ok.status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    assert client.cookies.get(SESSION_COOKIE)
