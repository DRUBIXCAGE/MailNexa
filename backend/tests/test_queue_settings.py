"""Queue settings: pause/resume keeps mail stored, sending hours, speed and retry overrides."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.config import get_app_settings
from app.models.email_job import EmailJob
from app.models.reliability import Outbox
from app.modules.queue import celery_app as celery_mod
from app.modules.queue import worker_service
from app.modules.queue.outbox import dispatch_pending_outbox
from app.modules.queue.queue_settings import (
    EffectiveQueueSettings,
    compute_backoff,
    send_window_state,
)

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)


def _eff(**kw) -> EffectiveQueueSettings:
    base = dict(
        paused=False, paused_reason=None, paused_at=None, pace_ms=0, default_per_minute_limit=30,
        default_daily_limit=500, max_attempts=4, retry_base_seconds=15, retry_max_seconds=300,
        window_enabled=True, window_start="09:00", window_end="20:00", window_tz="Asia/Kolkata",
    )
    base.update(kw)
    return EffectiveQueueSettings(**base)


def test_send_window_math_including_overnight():
    # 03:30 UTC = 09:00 IST -> open ; 15:00 UTC = 20:30 IST -> closed, reopens 03:30 UTC next day
    assert send_window_state(_eff(), datetime(2026, 12, 12, 3, 30, tzinfo=timezone.utc)) == (True, None)
    is_open, nxt = send_window_state(_eff(), datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc))
    assert not is_open and nxt == datetime(2026, 12, 13, 3, 30, tzinfo=timezone.utc)
    night = _eff(window_start="22:00", window_end="06:00", window_tz="UTC")
    assert send_window_state(night, datetime(2026, 12, 12, 23, 0, tzinfo=timezone.utc))[0] is True
    assert send_window_state(night, datetime(2026, 12, 12, 5, 59, tzinfo=timezone.utc))[0] is True
    closed, nxt2 = send_window_state(night, datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc))
    assert not closed and nxt2 == datetime(2026, 12, 12, 22, 0, tzinfo=timezone.utc)
    assert send_window_state(_eff(window_enabled=False))[0] is True


def test_backoff_uses_configured_base_and_cap():
    eff = _eff(retry_base_seconds=60, retry_max_seconds=200)
    assert compute_backoff(1, eff, 0) == 60
    assert compute_backoff(2, eff, 0) == 120
    assert compute_backoff(5, eff, 0) == 200


def test_pause_holds_queue_and_resume_sends(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, captured = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", is_default=True)
        order_ids = _import_orders(client, smtp_account_id=acct["id"], rows=[("p1@dest.com", "A"), ("p2@dest.com", "B")])

        st = client.post("/api/queue/pause", json={"reason": "checking SMTP"}).json()
        assert st["held"] is True and st["settings"]["paused"] is True
        assert "checking SMTP" in st["hold_reason"]

        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        monkeypatch.setattr(celery_mod.celery_app.conf, "task_always_eager", False)
        get_app_settings.cache_clear()
        r = client.post("/api/emails/send-batch", json={"idempotency_key": "pause-batch-1", "order_ids": order_ids})
        assert r.status_code == 200, r.text

        # Sweep hands nothing out while paused; "Process queued now" also refuses.
        with SessionMaker() as db:
            assert dispatch_pending_outbox(db, lambda row: None, limit=50) == 0
        assert client.post("/api/emails/dispatch-queued").json()["mode"] == "held"

        # A task already in Redis when paused: worker puts it back untouched (no attempt used).
        with SessionMaker() as db:
            row = db.execute(select(Outbox)).scalars().first()
            job_id, purpose = row.payload["job_id"], row.payload["purpose"]
        res = worker_service.execute_email_job(uuid.UUID(job_id), purpose=purpose, session_factory=SessionMaker)
        assert res["status"] == "held"
        assert captured == []
        with SessionMaker() as db:
            job = db.get(EmailJob, uuid.UUID(job_id))
            assert job.state == "QUEUED" and job.attempt_count == 0
            assert job.error_detail.startswith("Queue paused")
            assert client.get("/api/queue/status").json()["queued"] == 2

        st = client.post("/api/queue/resume").json()
        assert st["held"] is False
        with SessionMaker() as db:
            job = db.get(EmailJob, uuid.UUID(job_id))
            assert job.error_detail is None  # released for immediate send

        def _worker(row: Outbox) -> None:
            worker_service.execute_email_job(
                uuid.UUID(row.payload["job_id"]), purpose=row.payload["purpose"], session_factory=SessionMaker
            )

        with SessionMaker() as db:
            assert dispatch_pending_outbox(db, _worker, limit=50) == 2
        assert len(captured) == 2
    finally:
        srv.shutdown()


def test_save_settings_validates_and_applies_limits(test_env):
    client, SessionMaker, _ = test_env
    srv, port, _captured = _start_smtp_server()
    try:
        acct = _create_account(client, name="Main", port=port, from_email="billing@main.com", per_minute_limit=5)
        body = {
            "pace_ms": 2500, "default_per_minute_limit": 12, "default_daily_limit": 900,
            "max_attempts": 6, "retry_base_seconds": 30, "retry_max_seconds": 600,
            "window_enabled": True, "window_start": "9:00", "window_end": "20:30",
            "window_tz": "Asia/Kolkata", "apply_limits_to_all_accounts": True,
        }
        r = client.put("/api/queue/settings", json=body)
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["accounts_updated"] == 1
        assert out["settings"]["pace_ms"] == 2500 and out["settings"]["max_attempts"] == 6
        assert out["settings"]["window_start"] == "09:00"
        acc = [a for a in client.get("/api/smtp-accounts").json() if a["id"] == acct["id"]][0]
        assert acc["per_minute_limit"] == 12

        bad = dict(body, retry_max_seconds=10)
        assert client.put("/api/queue/settings", json=bad).status_code == 422
        assert client.put("/api/queue/settings", json=dict(body, window_tz="Mars/Base")).status_code == 422
        assert client.put("/api/queue/settings", json=dict(body, window_end="25:00")).status_code == 422
    finally:
        srv.shutdown()
