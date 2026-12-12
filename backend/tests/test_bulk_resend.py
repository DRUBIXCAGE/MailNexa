"""Bulk resend from Email History / Orders with new SMTP, format, subject, schedule and fixes."""

from __future__ import annotations

import email
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import get_app_settings
from app.models.email_job import EmailJob
from app.models.order import Order
from app.models.reliability import Outbox, Suppression
from app.modules.queue import celery_app as celery_mod
from app.modules.queue.outbox import dispatch_pending_outbox

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)


def _subject(cap: dict) -> str:
    return str(email.message_from_bytes(cap["raw_bytes"])["Subject"])


def _non_eager(monkeypatch):
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
    monkeypatch.setattr(celery_mod.celery_app.conf, "task_always_eager", False)
    get_app_settings.cache_clear()


def test_bulk_resend_history_through_other_domain_smtp_with_format_and_subject(test_env):
    client, SessionMaker, _ = test_env
    srv_a, port_a, cap_a = _start_smtp_server()
    srv_b, port_b, cap_b = _start_smtp_server()
    try:
        acct_a = _create_account(client, name="Store A", port=port_a, from_email="billing@storea.com", is_default=True)
        acct_b = _create_account(client, name="Store B", port=port_b, from_email="billing@storeb.com")
        order_ids = _import_orders(client, smtp_account_id=acct_a["id"], rows=[("r1@dest.com", "X"), ("r2@dest.com", "Y")])
        r = client.post("/api/emails/send-batch", json={"idempotency_key": "first-send-1", "order_ids": order_ids})
        assert r.status_code == 200, r.text
        assert len(cap_a) == 2
        job_ids = [j["id"] for j in client.get("/api/emails/history").json()]

        body = {
            "idempotency_key": "bulk-resend-b-1",
            "job_ids": job_ids,
            "smtp_account_id": acct_b["id"],
            "invoice_output": "pdf_image",
            "custom_subject": "Corrected invoice {invoice_number}",
        }
        preview = client.post("/api/emails/bulk-resend", json=dict(body, dry_run=True)).json()
        assert preview["dry_run"] and preview["will_send"] == 2 and preview["skipped"] == 0
        assert len(cap_b) == 0  # preview sends nothing

        res = client.post("/api/emails/bulk-resend", json=body)
        assert res.status_code == 200, res.text
        assert res.json()["will_send"] == 2
        # Cross-domain re-route is allowed (old domain guardrail bypassed for explicit bulk resend)
        assert len(cap_b) == 2 and len(cap_a) == 2
        assert all(_subject(c).startswith("Corrected invoice") for c in cap_b)

        with SessionMaker() as db:
            new_jobs = list(db.execute(select(EmailJob).where(EmailJob.batch_id == uuid.UUID(res.json()["batch_id"]))).scalars())
            assert {j.state for j in new_jobs} == {"ACCEPTED"}
            assert {j.output_format for j in new_jobs} == {"pdf_image"}
            for o in db.execute(select(Order)).scalars():
                assert str(o.smtp_account_id) == acct_b["id"] and o.sending_domain == "storeb.com"

        again = client.post("/api/emails/bulk-resend", json=body).json()
        assert again["already_submitted"] is True and len(cap_b) == 2

        # Re-routed orders keep working afterwards: a later resend that keeps each order's account
        # (and the single-row Resend button) must go out via Store B, not hit the import-batch guardrail.
        keep = client.post(
            "/api/emails/bulk-resend",
            json={"idempotency_key": "bulk-resend-keep-1", "order_ids": order_ids},
        )
        assert keep.status_code == 200, keep.text
        assert len(cap_b) == 4 and len(cap_a) == 2
        latest = client.get("/api/emails/history", params={"limit": 1}).json()[0]
        single = client.post(f"/api/emails/{latest['id']}/resend", json={})
        assert single.status_code == 200, single.text
        assert len(cap_b) == 5
    finally:
        srv_a.shutdown()
        srv_b.shutdown()


def test_bulk_resend_fixes_invalid_email_and_lifts_suppression(test_env):
    client, SessionMaker, _ = test_env
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        _import_orders(client, smtp_account_id=acct["id"], rows=[("bad@dest.com", "A"), ("sup@dest.com", "B")])
        by_email = {o["customer_email"]: o["id"] for o in client.get("/api/orders").json()}
        oid_bad, oid_sup = by_email["bad@dest.com"], by_email["sup@dest.com"]
        with SessionMaker() as db:
            db.get(Order, uuid.UUID(oid_bad)).customer.email = "bad@@dest..com"
            db.add(Suppression(address="sup@dest.com", reason="bounce", detail="test"))
            db.commit()

        base = {"idempotency_key": "fix-and-lift-01", "order_ids": [oid_bad, oid_sup]}
        prev = client.post("/api/emails/bulk-resend", json=dict(base, dry_run=True)).json()
        by_id = {i["order_id"]: i for i in prev["items"]}
        assert by_id[oid_bad]["action"] == "skip" and "invalid" in by_id[oid_bad]["issues"]
        assert by_id[oid_sup]["action"] == "skip" and "suppressed" in by_id[oid_sup]["issues"]

        # Bad override is rejected per-row, not silently sent.
        prev2 = client.post(
            "/api/emails/bulk-resend",
            json=dict(base, dry_run=True, recipient_overrides={oid_bad: "still bad"}),
        ).json()
        assert {i["order_id"]: i for i in prev2["items"]}[oid_bad]["reason"].startswith("New address rejected")

        res = client.post(
            "/api/emails/bulk-resend",
            json=dict(base, recipient_overrides={oid_bad: "Fixed@Dest.com"}, remove_from_suppression=True),
        )
        assert res.status_code == 200, res.text
        assert sorted(c["rcpt_to"].lower() for c in cap) == sorted(
            ["rcpt to:<fixed@dest.com>", "rcpt to:<sup@dest.com>"]
        )
        with SessionMaker() as db:
            assert db.get(Order, uuid.UUID(oid_bad)).customer.email == "fixed@dest.com"
            assert db.execute(select(Suppression)).scalars().first() is None
    finally:
        srv.shutdown()


def test_bulk_resend_supersedes_queued_and_schedules(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, cap = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("q1@dest.com", "A")])
        _non_eager(monkeypatch)
        client.post("/api/emails/send-batch", json={"idempotency_key": "queued-batch-1", "order_ids": order_ids})
        with SessionMaker() as db:
            old_job = db.execute(select(EmailJob)).scalars().one()
            assert old_job.state == "QUEUED"

        when = datetime.now(timezone.utc) + timedelta(hours=2)
        res = client.post(
            "/api/emails/bulk-resend",
            json={"idempotency_key": "sched-resend-1", "order_ids": order_ids, "scheduled_at": when.isoformat()},
        )
        assert res.status_code == 200, res.text
        assert res.json()["items"][0]["supersedes"] == 1

        with SessionMaker() as db:
            old = db.get(EmailJob, old_job.id)
            assert old.state == "CANCELLED"
            old_rows = db.execute(select(Outbox).where(Outbox.aggregate_id == str(old.id))).scalars().all()
            assert {r.status for r in old_rows} == {"cancelled"}
            new = db.get(EmailJob, uuid.UUID(res.json()["items"][0]["job_id"]))
            assert new.state == "QUEUED" and new.next_attempt_at is not None
            # Not due yet: the sweep sends nothing until the scheduled time.
            assert dispatch_pending_outbox(db, lambda row: None, limit=50) == 0
        assert cap == []

        # A cancelled order is skipped, and an all-skipped resend is refused.
        with SessionMaker() as db:
            o = db.get(Order, uuid.UUID(order_ids[0]))
            o.status = "CANCELLED"
            db.commit()
        bad = client.post("/api/emails/bulk-resend", json={"idempotency_key": "all-skipped-1", "order_ids": order_ids})
        assert bad.status_code == 400 and "Nothing to resend" in bad.json()["detail"]
    finally:
        srv.shutdown()
