"""Automatic correction of obvious recipient email typos (import, bulk resend, before send)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.order import Order, OrderAuditLog
from app.services.email_autocorrect import suggest_email_correction

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("ravi@gmail.con", "ravi@gmail.com"),
        ("ravi@company.cmo", "ravi@company.com"),
        ("ravi@company.comm", "ravi@company.com"),
        ("ravi@company,com", "ravi@company.com"),
        ("ravi@company..com", "ravi@company.com"),
        ("ravi@company.com.", "ravi@company.com"),
        (" ravi@company.vom ", "ravi@company.com"),
        ("ravi@gmial.com", "ravi@gmail.com"),
        ("ravi@gmail.co", "ravi@gmail.com"),
        ("ravi@gmail.cm", "ravi@gmail.com"),
        ("ravi@gmailcom", "ravi@gmail.com"),
        ("ravi@yaho.com", "ravi@yahoo.com"),
        ("ravi@hotmial.com", "ravi@hotmail.com"),
        ("ravi@rediffmial.com", "ravi@rediffmail.com"),
        ("mailto:ravi@outlook.com", "ravi@outlook.com"),
        ("Ravi <ravi@outlook.con>", "ravi@outlook.com"),
    ],
)
def test_fixes_obvious_typos(raw, expected):
    fix = suggest_email_correction(raw)
    assert fix is not None, raw
    assert fix.corrected.lower() == expected


@pytest.mark.parametrize(
    "raw",
    [
        "ravi@gmail.com",
        "ravi@ymail.com",  # real provider, one letter from gmail: must not be "fixed"
        "ravi@mail.com",
        "ravi@email.com",  # ambiguous (gmail.com / mail.com): leave it
        "ravi@company.co",  # .co is a real TLD for an unknown company
        "ravi@company.in",
        "ravi@yahoo.co.in",
        "ravi@hotmail.fr",
        "ravi@shop.com.au",
        "ravi@dest",  # unclear, never guessed
        "not an email",
        "",
    ],
)
def test_leaves_valid_or_unclear_addresses_alone(raw):
    assert suggest_email_correction(raw) is None


def test_import_fixes_typos_and_reports_them(test_env):
    client, SessionMaker, _ = test_env
    srv, port, _cap = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        csv = (
            "customer_name,customer_email,product_name,quantity,unit_price\n"
            "A,anil@dest.con,Pen,1,10\n"
            "B,bina@dest.com,Pen,1,10\n"
        ).encode()
        up = client.post(
            "/api/imports/upload",
            data={"smtp_account_id": acct["id"]},
            files={"file": ("o.csv", csv, "text/csv")},
        ).json()
        val = client.post(
            f"/api/imports/{up['batch_id']}/validate", json={"column_mapping": up["suggested_mapping"]}
        ).json()
        assert val["valid_rows"] == 2 and val["rejected_rows"] == 0
        fixes = val["email_corrections"]
        assert len(fixes) == 1
        assert fixes[0]["original"] == "anil@dest.con" and fixes[0]["corrected"] == "anil@dest.com"
        assert {g["customer_email"] for g in val["grouped_orders"]} == {"anil@dest.com", "bina@dest.com"}
    finally:
        srv.shutdown()


def test_worker_fixes_typo_before_sending_and_records_it(test_env):
    client, SessionMaker, _ = test_env
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("anil@dest.com", "Pen")])
        # Typo introduced after import (e.g. older data or an API client)
        with SessionMaker() as db:
            db.get(Order, uuid.UUID(order_ids[0])).customer.email = "anil@dest.con"
            db.commit()

        r = client.post("/api/emails/send-batch", json={"idempotency_key": "autofix-send-1", "order_ids": order_ids})
        assert r.status_code == 200, r.text
        assert len(cap) == 1
        assert "anil@dest.com" in cap[0]["rcpt_to"]

        hist = client.get("/api/emails/history").json()
        assert hist[0]["recipient"] == "anil@dest.com" and hist[0]["state"] == "ACCEPTED"
        with SessionMaker() as db:
            order = db.get(Order, uuid.UUID(order_ids[0]))
            assert order.customer.email == "anil@dest.com"
            audit = db.execute(
                select(OrderAuditLog).where(
                    OrderAuditLog.order_id == order.id, OrderAuditLog.field_name == "customer_email"
                )
            ).scalars().all()
            assert any(a.old_value == "anil@dest.con" and a.new_value == "anil@dest.com" for a in audit)
            assert any("Auto-corrected" in (a.reason or "") for a in audit)
    finally:
        srv.shutdown()


def test_auto_fix_can_be_turned_off(test_env):
    client, SessionMaker, _ = test_env
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        st = client.get("/api/queue/status").json()["settings"]
        payload = {k: st[k] for k in (
            "pace_ms", "default_per_minute_limit", "default_daily_limit", "max_attempts",
            "retry_base_seconds", "retry_max_seconds", "window_enabled", "window_start", "window_end", "window_tz",
        )}
        assert st["auto_fix_emails"] is True
        saved = client.put("/api/queue/settings", json=dict(payload, auto_fix_emails=False))
        assert saved.status_code == 200 and saved.json()["settings"]["auto_fix_emails"] is False

        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("anil@dest.com", "Pen")])
        with SessionMaker() as db:
            db.get(Order, uuid.UUID(order_ids[0])).customer.email = "anil@dest.con"
            db.commit()
        client.post("/api/emails/send-batch", json={"idempotency_key": "autofix-off-1", "order_ids": order_ids})
        with SessionMaker() as db:
            assert db.get(Order, uuid.UUID(order_ids[0])).customer.email == "anil@dest.con"
        assert all("<anil@dest.com>" not in c["rcpt_to"] for c in cap)
    finally:
        srv.shutdown()


def test_bulk_resend_preview_auto_fixes_invalid_address(test_env):
    client, SessionMaker, _ = test_env
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("anil@dest.com", "Pen")])
        with SessionMaker() as db:
            db.get(Order, uuid.UUID(order_ids[0])).customer.email = "anil@dest,com"
            db.commit()
        body = {"idempotency_key": "autofix-bulk-1", "order_ids": order_ids}
        prev = client.post("/api/emails/bulk-resend", json=dict(body, dry_run=True)).json()
        item = prev["items"][0]
        assert item["action"] == "send" and item["new_recipient"] == "anil@dest.com"
        assert "autocorrected" in item["issues"]

        res = client.post("/api/emails/bulk-resend", json=body)
        assert res.status_code == 200, res.text
        assert "<anil@dest.com>" in cap[-1]["rcpt_to"]
    finally:
        srv.shutdown()
