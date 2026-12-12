"""Prepaid credits: 1 per delivered mail, superadmin tops up, nothing sent beyond the balance."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.config import get_app_settings
from app.models.email_job import EmailJob
from app.models.reliability import Outbox
from app.models.user import User
from app.modules.queue import celery_app as celery_mod
from app.modules.queue import worker_service

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)
from tests.test_multi_user import fresh_users  # noqa: F401  (fixture import)

pytestmark = pytest.mark.real_auth


@pytest.fixture()
def users(fresh_users):  # noqa: F811
    return fresh_users

QUEUE_FIELDS = (
    "pace_ms", "default_per_minute_limit", "default_daily_limit", "max_attempts",
    "retry_base_seconds", "retry_max_seconds", "window_enabled", "window_start", "window_end", "window_tz",
)


def _alice_id(users) -> str:
    return users["ids"]["alice@shopa.io"]


def _topup(users, delta: int, note: str = "UPI 500"):
    return users["admin"].post(f"/api/users/{_alice_id(users)}/credits", json={"delta": delta, "note": note})


def test_no_credits_no_sending_and_contact_shown(users):
    alice, admin = users["alice"], users["admin"]
    st = admin.get("/api/queue/status").json()["settings"]
    payload = {k: st[k] for k in QUEUE_FIELDS}
    saved = admin.put("/api/queue/settings", json=dict(payload, contact_telegram="@mailnexa_admin", contact_whatsapp="+919876543210"))
    assert saved.status_code == 200, saved.text

    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(alice, name="A", port=port, from_email="billing@shopa.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[("c1@dest.io", "Pen")])
        res = alice.post("/api/emails/send-batch", json={"idempotency_key": "no-credit-1", "order_ids": order_ids})
        assert res.status_code == 400
        assert "Not enough credits" in res.json()["detail"] and "@mailnexa_admin" in res.json()["detail"]
        assert cap == []
        me = alice.get("/api/credits/me").json()
        assert me == {
            "unlimited": False, "balance": 0, "reserved": 0, "available": 0,
            "contact_telegram": "@mailnexa_admin", "contact_whatsapp": "+919876543210", "credits_note": None,
        }
        # Saving queue settings without contact fields keeps them
        admin.put("/api/queue/settings", json=payload)
        assert alice.get("/api/credits/me").json()["contact_telegram"] == "@mailnexa_admin"
    finally:
        srv.shutdown()


def test_one_credit_per_delivered_mail_and_prepaid_limit(users):
    alice = users["alice"]
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(alice, name="A", port=port, from_email="billing@shopa.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[(f"c{i}@dest.io", "Pen") for i in range(3)])
        up = _topup(users, 2)
        assert up.status_code == 200 and up.json()["credit_balance"] == 2

        too_many = alice.post("/api/emails/send-batch", json={"idempotency_key": "prepaid-1", "order_ids": order_ids})
        assert too_many.status_code == 400 and "needs 3" in too_many.json()["detail"]
        assert cap == []

        ok = alice.post("/api/emails/send-batch", json={"idempotency_key": "prepaid-2", "order_ids": order_ids[:2]})
        assert ok.status_code == 200, ok.text
        assert len(cap) == 2
        me = alice.get("/api/credits/me").json()
        assert me["balance"] == 0 and me["reserved"] == 0

        ledger = alice.get("/api/credits/ledger").json()
        assert [e["kind"] for e in ledger].count("send") == 2
        assert [e["kind"] for e in ledger].count("topup") == 1
        assert ledger[0]["balance_after"] == 0

        # Out of credits: resend is refused too
        job_id = alice.get("/api/emails/history").json()[0]["id"]
        assert alice.post(f"/api/emails/{job_id}/resend", json={}).status_code == 400
    finally:
        srv.shutdown()


def test_failed_mail_is_free(users):
    alice = users["alice"]
    _topup(users, 1)
    # Nothing listens on this port: the send fails, no credit used.
    acct = _create_account(alice, name="Dead", port=1, from_email="billing@shopa.io", is_default=True)
    order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[("c1@dest.io", "Pen")])
    alice.post("/api/emails/send-batch", json={"idempotency_key": "fail-free-1", "order_ids": order_ids})
    state = alice.get("/api/emails/history").json()[0]["state"]
    assert state != "ACCEPTED"
    assert alice.get("/api/credits/me").json()["balance"] == 1


def test_mail_waits_at_zero_credits_and_goes_out_after_topup(users, monkeypatch):
    alice, admin, Session = users["alice"], users["admin"], users["Session"]
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(alice, name="A", port=port, from_email="billing@shopa.io", is_default=True)
        order_ids = _import_orders(alice, smtp_account_id=acct["id"], rows=[("c1@dest.io", "Pen")])
        _topup(users, 1)
        # Queue it without sending yet, then the balance is corrected to 0 before the worker runs.
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        monkeypatch.setattr(celery_mod.celery_app.conf, "task_always_eager", False)
        get_app_settings.cache_clear()
        assert alice.post("/api/emails/send-batch", json={"idempotency_key": "wait-for-credit-1", "order_ids": order_ids}).status_code == 200
        fix = _topup(users, -1, "correction")
        assert fix.status_code == 200 and fix.json()["credit_balance"] == 0
        assert _topup(users, -1).status_code == 400  # never below 0

        with Session() as db:
            row = db.execute(select(Outbox)).scalars().first()
            job_id, purpose = uuid.UUID(row.payload["job_id"]), row.payload["purpose"]
        res = worker_service.execute_email_job(job_id, purpose=purpose, session_factory=Session)
        assert res["status"] == "held" and cap == []
        with Session() as db:
            job = db.get(EmailJob, job_id)
            assert job.state == "QUEUED" and job.attempt_count == 0
            assert job.error_detail.startswith("Out of credits")

        # Top-up releases it immediately
        _topup(users, 5)
        with Session() as db:
            job = db.get(EmailJob, job_id)
            assert job.error_detail is None and job.next_attempt_at is None
            row = db.execute(select(Outbox).where(Outbox.status == "pending")).scalars().first()
            purpose = row.payload["purpose"]
        res = worker_service.execute_email_job(job_id, purpose=purpose, session_factory=Session)
        assert res["status"] == "accepted" and len(cap) == 1
        assert alice.get("/api/credits/me").json()["balance"] == 4
    finally:
        srv.shutdown()


def test_superadmin_is_unlimited_and_users_cant_topup(users):
    admin, alice = users["admin"], users["alice"]
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(admin, name="Admin", port=port, from_email="billing@mailnexa.io", is_default=True)
        order_ids = _import_orders(admin, smtp_account_id=acct["id"], rows=[("c1@dest.io", "Pen")])
        assert admin.post("/api/emails/send-batch", json={"idempotency_key": "admin-send-1", "order_ids": order_ids}).status_code == 200
        assert len(cap) == 1
        assert admin.get("/api/credits/me").json()["unlimited"] is True
        assert admin.get("/api/credits/ledger").json() == []
        assert alice.post(f"/api/users/{_alice_id(users)}/credits", json={"delta": 1000}).status_code == 403
        admin_id = next(u["id"] for u in admin.get("/api/users").json() if u["role"] == "superadmin")
        assert admin.post(f"/api/users/{admin_id}/credits", json={"delta": 5}).status_code == 400
        with users["Session"]() as db:
            assert db.get(User, uuid.UUID(_alice_id(users))).credit_balance == 0
    finally:
        srv.shutdown()


def test_admin_sees_user_ledger_and_balance(users):
    admin = users["admin"]
    _topup(users, 300, "Paid via UPI ref 123")
    users_list = {u["email"]: u for u in admin.get("/api/users").json()}
    assert users_list["alice@shopa.io"]["credit_balance"] == 300
    ledger = admin.get(f"/api/users/{_alice_id(users)}/credits/ledger").json()
    assert ledger[0]["delta"] == 300 and ledger[0]["note"] == "Paid via UPI ref 123"
