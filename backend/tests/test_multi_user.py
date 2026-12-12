"""Each user only sees and uses their own data; the sender never crosses users."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_app_settings
from app.main import app as fastapi_app
from app.models.smtp_account import SmtpAccount
from app.services.auth_service import ensure_superadmin_from_env

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)

pytestmark = pytest.mark.real_auth

ADMIN = ("owner@mailnexa.io", "Owner-Pass-2026!")


def _client(email: str, password: str) -> TestClient:
    c = TestClient(fastapi_app)
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture()
def fresh_users(test_env, monkeypatch):  # noqa: F811
    """Superadmin + Alice + Bob, users with 0 credits."""
    _client0, SessionMaker, mp = test_env
    mp.setenv("SUPERADMIN_EMAIL", ADMIN[0])
    mp.setenv("SUPERADMIN_PASSWORD", ADMIN[1])
    mp.setenv("COOKIE_SECURE", "false")
    get_app_settings.cache_clear()
    with SessionMaker() as db:
        ensure_superadmin_from_env(db)
    admin = _client(*ADMIN)
    for email in ("alice@shopa.io", "bob@shopb.io"):
        r = admin.post("/api/users", json={"email": email, "password": "User-Pass-2026", "must_change_password": False})
        assert r.status_code == 201, r.text
    ids = {u["email"]: u["id"] for u in admin.get("/api/users").json()}
    return {
        "admin": admin,
        "alice": _client("alice@shopa.io", "User-Pass-2026"),
        "bob": _client("bob@shopb.io", "User-Pass-2026"),
        "ids": ids,
        "Session": SessionMaker,
    }


@pytest.fixture()
def users(fresh_users):
    """Same, with enough credits that sending is never the limit."""
    for uid in fresh_users["ids"].values():
        fresh_users["admin"].post(f"/api/users/{uid}/credits", json={"delta": 1000, "note": "test"})
    return fresh_users


def test_users_only_see_their_own_records(users):
    alice, bob = users["alice"], users["bob"]
    srv_a, port_a, cap_a = _start_smtp_server()
    try:
        acct = _create_account(alice, name="Alice SMTP", port=port_a, from_email="billing@shopa.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[("cust@dest.io", "Pen")])
        alice.post("/api/billing-profiles", json={"name": "Alice Ltd", "is_default": True})
        assert alice.post("/api/emails/send-batch", json={"idempotency_key": "alice-send-1", "order_ids": order_ids}).status_code == 200
        assert len(cap_a) == 1

        # Bob sees nothing of Alice's
        assert bob.get("/api/smtp-accounts").json() == []
        assert bob.get("/api/orders").json() == []
        assert bob.get("/api/emails/history").json() == []
        assert bob.get("/api/billing-profiles").json() == []
        assert bob.get(f"/api/orders/{order_ids[0]}").status_code == 404
        body = {
            "name": "pwned", "provider": "custom_smtp", "smtp_host": "127.0.0.1", "smtp_port": port_a,
            "security_mode": "NONE", "username": "x@shopb.io", "password": "x", "sender_name": "x",
            "sender_email": "x@shopb.io", "per_minute_limit": 30, "daily_limit": 500,
        }
        assert bob.put(f"/api/smtp-accounts/{acct['id']}", json=body).status_code == 404
        assert bob.delete(f"/api/smtp-accounts/{acct['id']}").status_code in (404, 400)
        dash = bob.get("/api/dashboard").json()
        assert dash["total_orders"] == 0 and dash["accepted_emails"] == 0 and dash["smtp_sendouts"] == []
        assert dash["smtp_configured"] is False

        # Alice still has hers, untouched
        assert [a["name"] for a in alice.get("/api/smtp-accounts").json()] == ["Alice SMTP"]
        assert len(alice.get("/api/orders").json()) == 1

        # Superadmin can look at Alice's data with the "view as" header
        admin = users["admin"]
        view = {"X-MailNexa-View-As": users["ids"]["alice@shopa.io"]}
        assert len(admin.get("/api/orders", headers=view).json()) == 1
        assert admin.get("/api/orders").json() == []  # superadmin's own data
    finally:
        srv_a.shutdown()


def test_same_customer_email_and_numbers_per_user(users):
    alice, bob = users["alice"], users["bob"]
    srv, port, _cap = _start_smtp_server()
    try:
        a_acct = _create_account(alice, name="A", port=port, from_email="billing@shopa.io", is_default=True)
        b_acct = _create_account(bob, name="B", port=port, from_email="billing@shopb.io", is_default=True)
        _import_orders(alice, smtp_account_id=a_acct["id"], rows=[("same@dest.io", "Pen")])
        _import_orders(bob, smtp_account_id=b_acct["id"], rows=[("same@dest.io", "Cup")])
        a_order = alice.get("/api/orders").json()[0]
        b_order = bob.get("/api/orders").json()[0]
        assert a_order["customer_email"] == b_order["customer_email"] == "same@dest.io"
        # Each user's own numbering starts at 1
        assert a_order["order_number"].endswith("000001") and b_order["order_number"].endswith("000001")
    finally:
        srv.shutdown()


def test_mail_never_goes_through_another_users_smtp(users):
    alice, bob = users["alice"], users["bob"]
    srv_a, port_a, cap_a = _start_smtp_server()
    srv_b, port_b, cap_b = _start_smtp_server()
    try:
        # Same sender domain on purpose: only ownership keeps them apart.
        a_acct = _create_account(alice, name="A", port=port_a, from_email="a@shared.io", is_default=True)
        _create_account(bob, name="B", port=port_b, from_email="b@shared.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=a_acct["id"], rows=[("x1@dest.io", "Pen"), ("x2@dest.io", "Cup")])
        # Alice's own account is paused: the pool must not borrow Bob's same-domain account.
        with users["Session"]() as db:
            acct = db.get(SmtpAccount, uuid.UUID(a_acct["id"]))
            acct.status = "PAUSED"
            acct.paused_reason = "test"
            db.commit()
        alice.post("/api/emails/send-batch", json={"idempotency_key": "alice-cross-1", "order_ids": order_ids})
        assert len(cap_b) == 0 and len(cap_a) == 0
        # Once Alice resumes her own account, her mail goes out through it.
        assert alice.post(f"/api/smtp-accounts/{a_acct['id']}/resume").status_code == 200
        alice.post("/api/emails/bulk-resend", json={"idempotency_key": "alice-cross-2", "order_ids": order_ids})
        assert len(cap_a) == 2 and len(cap_b) == 0
    finally:
        srv_a.shutdown()
        srv_b.shutdown()


def test_global_controls_are_superadmin_only(users):
    alice, admin = users["alice"], users["admin"]
    st = alice.get("/api/queue/status")
    assert st.status_code == 200
    settings = st.json()["settings"]
    payload = {k: settings[k] for k in (
        "pace_ms", "default_per_minute_limit", "default_daily_limit", "max_attempts",
        "retry_base_seconds", "retry_max_seconds", "window_enabled", "window_start", "window_end", "window_tz",
    )}
    assert alice.put("/api/queue/settings", json=payload).status_code == 403
    assert alice.post("/api/queue/pause", json={}).status_code == 403
    assert alice.get("/api/automation/overview").status_code == 403
    assert alice.get("/api/automation/suppressions").status_code == 403
    assert alice.post("/api/deliverability/hooks/arf", json={}).status_code == 403
    assert admin.put("/api/queue/settings", json=payload).status_code == 200
    assert admin.get("/api/automation/overview").status_code == 200

    # "Apply limits to all accounts" is global: it reaches every user's SMTP accounts
    srv, port, _cap = _start_smtp_server()
    try:
        acct = _create_account(alice, name="A", port=port, from_email="billing@shopa.io")
        res = admin.put("/api/queue/settings", json={
            **payload, "default_per_minute_limit": 7, "default_daily_limit": 77, "apply_limits_to_all_accounts": True,
        })
        assert res.status_code == 200 and res.json()["accounts_updated"] >= 1
        mine = next(a for a in alice.get("/api/smtp-accounts").json() if a["id"] == acct["id"])
        assert (mine["per_minute_limit"], mine["daily_limit"]) == (7, 77)
    finally:
        srv.shutdown()


def test_user_with_data_cannot_be_deleted(users):
    alice, admin = users["alice"], users["admin"]
    srv, port, _cap = _start_smtp_server()
    try:
        _create_account(alice, name="A", port=port, from_email="billing@shopa.io")
        res = admin.delete(f"/api/users/{users['ids']['alice@shopa.io']}")
        assert res.status_code == 400 and "Disable" in res.json()["detail"]
        assert admin.delete(f"/api/users/{users['ids']['bob@shopb.io']}").status_code == 204
    finally:
        srv.shutdown()


def test_view_as_unknown_user_is_rejected(users):
    admin, alice = users["admin"], users["alice"]
    assert admin.get("/api/orders", headers={"X-MailNexa-View-As": str(uuid.uuid4())}).status_code == 400
    # A normal user can't use the header to peek at others
    other = {"X-MailNexa-View-As": users["ids"]["bob@shopb.io"]}
    assert alice.get("/api/orders", headers=other).json() == []


MARK = "zqxalicemark"


def test_no_get_endpoint_leaks_another_users_data(users):
    """Alice fills every area with data carrying a unique marker; Bob probes every GET endpoint."""
    alice, bob = users["alice"], users["bob"]
    srv, port, _cap = _start_smtp_server()
    try:
        acct = _create_account(alice, name=f"{MARK} smtp", port=port, from_email=f"{MARK}@shopa.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[(f"{MARK}@dest.io", f"{MARK} pen")])
        assert alice.post("/api/emails/send-batch", json={"idempotency_key": "alice-leak-1", "order_ids": order_ids}).status_code == 200
        bp = alice.post("/api/billing-profiles", json={"profile_name": f"{MARK} ltd", "business_name": f"{MARK} co", "is_default": True})
        assert bp.status_code in (200, 201), bp.text
        tpl = alice.post(
            "/api/templates",
            data={"name": f"{MARK} tpl", "description": MARK, "output_format": "pdf_text"},
            files={"file": ("t.html", f"<html><body>{MARK} {{{{invoice_number}}}}</body></html>".encode(), "text/html")},
        )
        assert tpl.status_code == 201, tpl.text
        alice.post(f"/api/templates/{tpl.json()['id']}/activate")
        alice.put("/api/settings/business-profile", json={"business_name": f"{MARK} biz"})
        alice.put("/api/deliverability/bounce-mailbox", json={
            "email_address": f"{MARK}@shopa.io", "imap_host": "imap.shopa.io", "username": MARK, "password": "x",
        })
        alice.post("/api/deliverability/seeds", json={
            "provider": "GMAIL", "email_address": f"{MARK}@gmail.com", "imap_host": "imap.gmail.com",
            "username": MARK, "password": "x",
        })

        ids = {
            "order": order_ids[0],
            "account": acct["id"],
            "template": tpl.json()["id"],
            "version": tpl.json()["active_version_id"],
            "job": alice.get("/api/emails/history").json()[0]["id"],
            "batch": alice.get("/api/orders").json()[0].get("import_batch_id") or str(uuid.uuid4()),
        }
        # Sanity: Alice herself can see the marker
        for own in ("/api/smtp-accounts", "/api/orders", "/api/emails/history", "/api/billing-profiles",
                    "/api/templates", "/api/settings/business-profile", "/api/deliverability/bounce-mailbox",
                    "/api/deliverability/seeds", f"/api/orders/{ids['order']}"):
            assert MARK in alice.get(own).text, f"setup did not store marker for {own}"

        def fill(path: str) -> list[str]:
            import re as _re
            params = _re.findall(r"\{([^}]+)\}", path)
            if not params:
                return [path]
            out = []
            for key in ("order", "account", "template", "version", "job", "batch"):
                p = path
                for name in params:
                    p = p.replace("{" + name + "}", ids[key])
                out.append(p)
            return out

        fastapi_app.openapi_schema = None
        leaks = []
        probed = 0
        for raw, ops in fastapi_app.openapi()["paths"].items():
            if "get" not in ops or not raw.startswith("/api/") or raw.startswith("/api/users"):
                continue
            for path in fill(raw):
                res = bob.get(path)
                probed += 1
                body = res.content.decode("utf-8", "replace")
                if MARK in body:
                    leaks.append(f"GET {raw} -> {res.status_code}")
        assert probed > 40
        assert leaks == [], "Bob can see Alice's data: " + ", ".join(sorted(set(leaks)))
    finally:
        srv.shutdown()


def test_no_write_endpoint_touches_another_users_data(users):
    alice, bob = users["alice"], users["bob"]
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(alice, name="A smtp", port=port, from_email="billing@shopa.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[("c1@dest.io", "Pen"), ("c2@dest.io", "Cup")])
        alice.post("/api/emails/send-batch", json={"idempotency_key": "alice-w-1", "order_ids": order_ids[:1]})
        tpl = alice.post(
            "/api/templates",
            data={"name": "A tpl", "description": "x", "output_format": "pdf_text"},
            files={"file": ("t.html", b"<html><body>{{invoice_number}}</body></html>", "text/html")},
        ).json()
        job_id = alice.get("/api/emails/history").json()[0]["id"]
        sent_before = len(cap)

        def snapshot():
            return (
                alice.get("/api/smtp-accounts").json(),
                [(o["id"], o["send_status"], o["customer_email"]) for o in alice.get("/api/orders").json()],
                [(t["id"], t["is_active"], t["name"]) for t in alice.get("/api/templates").json()["templates"]],
                len(alice.get("/api/emails/history").json()),
            )

        before = snapshot()
        ids = [order_ids[0], order_ids[1], acct["id"], tpl["id"], tpl["active_version_id"], job_id]

        # Body-based actions with Alice's IDs
        bob.post("/api/emails/send-batch", json={"idempotency_key": "bob-w-1", "order_ids": order_ids})
        bob.post("/api/emails/bulk-resend", json={"idempotency_key": "bob-w-2", "job_ids": [job_id], "order_ids": order_ids})
        bob.post("/api/orders/bulk-cancel", json={"order_ids": order_ids})

        # Every write route, with each of Alice's IDs in the path
        import re as _re
        fastapi_app.openapi_schema = None
        for raw, ops in fastapi_app.openapi()["paths"].items():
            if not raw.startswith("/api/") or raw.startswith(("/api/users", "/api/auth")) or "{" not in raw:
                continue
            for method in ops:
                if method not in ("post", "put", "patch", "delete"):
                    continue
                for oid in ids:
                    path = _re.sub(r"\{[^}]+\}", oid, raw)
                    res = bob.request(method.upper(), path, json={})
                    assert res.status_code >= 400 or method == "delete" and res.status_code == 204 and False, (
                        f"{method.upper()} {raw} with Alice's id answered {res.status_code}"
                    )

        assert snapshot() == before
        assert len(cap) == sent_before
    finally:
        srv.shutdown()


def test_cannot_send_own_mail_through_another_users_smtp_by_id(users):
    alice, bob = users["alice"], users["bob"]
    srv_a, port_a, cap_a = _start_smtp_server()
    srv_b, port_b, cap_b = _start_smtp_server()
    try:
        a_acct = _create_account(alice, name="A", port=port_a, from_email="billing@shopa.io", is_default=True)
        b_acct = _create_account(bob, name="B", port=port_b, from_email="billing@shopb.io", is_default=True)
        # Import naming Alice's account is refused
        up = bob.post(
            "/api/imports/upload",
            data={"smtp_account_id": a_acct["id"]},
            files={"file": ("o.csv", b"customer_name,customer_email,product_name,quantity,unit_price\nX,x@dest.io,Pen,1,5\n", "text/csv")},
        )
        assert up.status_code >= 400, up.text
        order_ids = _import_orders(bob, smtp_account_id=b_acct["id"], rows=[("y@dest.io", "Pen")])
        # Re-route via Alice's account in bulk resend is refused
        res = bob.post("/api/emails/bulk-resend", json={
            "idempotency_key": "bob-steal-1", "order_ids": order_ids, "smtp_account_id": a_acct["id"],
        })
        assert res.status_code == 400
        # Assigning Alice's account to Bob's order is refused
        assign = bob.patch(f"/api/orders/{order_ids[0]}/smtp-account", json={"smtp_account_id": a_acct["id"]})
        assert assign.status_code >= 400
        bob.post("/api/emails/send-batch", json={"idempotency_key": "bob-own-1", "order_ids": order_ids})
        assert len(cap_a) == 0 and len(cap_b) == 1
    finally:
        srv_a.shutdown()
        srv_b.shutdown()
