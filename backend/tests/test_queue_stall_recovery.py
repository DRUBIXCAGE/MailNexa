"""Regression tests: queued mail must keep flowing automatically after rate-limit deferrals.

Before the fix, a worker that deferred a job (pool rate limit / pacing) reset its outbox row to
``pending`` but the sweeper that dispatched the row then overwrote it with ``dispatched``.
The job stayed QUEUED forever until someone pressed "Process queued now".
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.email_job import EmailJob
from app.models.reliability import Outbox
from app.modules.queue import celery_app as celery_mod
from app.modules.queue import concurrency as concurrency_mod
from app.modules.queue import worker_service
from app.modules.queue.outbox import dispatch_pending_outbox, recover_stale_outbox
from app.core.config import get_app_settings

from tests.test_concurrency_and_deliverability import (  # noqa: F401  (fixture import)
    _create_account,
    _import_orders,
    _start_smtp_server,
    test_env,
)


def _queue_batch_non_eager(client, monkeypatch, order_ids):
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
    monkeypatch.setattr(celery_mod.celery_app.conf, "task_always_eager", False)
    get_app_settings.cache_clear()
    r = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": f"batch-{uuid.uuid4().hex}", "order_ids": order_ids},
    )
    assert r.status_code == 200, r.text


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def test_deferred_job_outbox_row_is_not_clobbered_by_sweeper(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, captured = _start_smtp_server()
    try:
        acct = _create_account(
            client,
            name="Limited",
            port=port,
            from_email="billing@limited.com",
            per_minute_limit=1,
            daily_limit=100,
            is_default=True,
        )
        order_ids = _import_orders(
            client,
            smtp_account_id=acct["id"],
            rows=[("x1@dest.com", "P1"), ("x2@dest.com", "P2"), ("x3@dest.com", "P3")],
        )
        _queue_batch_non_eager(client, monkeypatch, order_ids)

        # A fast worker finishes each job *before* the sweeper records the dispatch.
        def _fast_worker(row: Outbox) -> None:
            worker_service.execute_email_job(
                uuid.UUID(row.payload["job_id"]),
                purpose=row.payload["purpose"],
                session_factory=SessionMaker,
            )

        with SessionMaker() as db:
            dispatch_pending_outbox(db, _fast_worker, limit=50)

        assert len(captured) == 1  # 1/min limit

        with SessionMaker() as db:
            queued = list(db.execute(select(EmailJob).where(EmailJob.state == "QUEUED")).scalars())
            assert len(queued) == 2
            for job in queued:
                pending = db.execute(
                    select(Outbox).where(
                        Outbox.aggregate_id == str(job.id),
                        Outbox.status == "pending",
                        Outbox.dispatched_at.is_(None),
                    )
                ).scalars().all()
                assert pending, "deferred job lost its pending outbox row (would stall forever)"
                for ob in pending:
                    ob.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()

        # Next minute window: the ordinary sweep alone must deliver the rest, no manual flush.
        for _ in range(2):
            with concurrency_mod._LOCAL_LOCK:
                concurrency_mod._LOCAL_MIN_COUNTS.clear()
            with SessionMaker() as db:
                for ob in db.execute(select(Outbox).where(Outbox.status == "pending")).scalars():
                    ob.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                db.commit()
                dispatch_pending_outbox(db, _fast_worker, limit=1)
        assert len(captured) == 3
    finally:
        srv.shutdown()


def test_orphaned_dispatching_rows_and_lost_tasks_are_recovered(test_env):
    client, SessionMaker, monkeypatch = test_env
    srv, port, captured = _start_smtp_server()
    try:
        acct = _create_account(
            client, name="Main", port=port, from_email="billing@main.com", is_default=True
        )
        order_ids = _import_orders(
            client, smtp_account_id=acct["id"], rows=[("y1@dest.com", "P1"), ("y2@dest.com", "P2")]
        )
        _queue_batch_non_eager(client, monkeypatch, order_ids)

        old = datetime.now(timezone.utc) - timedelta(hours=1)
        with SessionMaker() as db:
            rows = list(db.execute(select(Outbox)).scalars())
            assert len(rows) == 2
            # Row A: sweeper crashed after claiming it (stuck in 'dispatching').
            rows[0].status = "dispatching"
            rows[0].available_at = old
            # Row B: marked dispatched but the Celery message was lost (broker restart).
            rows[1].status = "dispatched"
            rows[1].dispatched_at = old
            rows[1].available_at = old
            for job in db.execute(select(EmailJob)).scalars():
                job.queued_at = old
            db.commit()

        with SessionMaker() as db:
            res = recover_stale_outbox(db, stale_after_seconds=600)
        assert res == {"dispatching_reset": 1, "lost_requeued": 1}

        def _worker(row: Outbox) -> None:
            worker_service.execute_email_job(
                uuid.UUID(row.payload["job_id"]),
                purpose=row.payload["purpose"],
                session_factory=SessionMaker,
            )

        with SessionMaker() as db:
            assert dispatch_pending_outbox(db, _worker, limit=50) == 2
        assert len(captured) == 2

        # Nothing left to recover; recently dispatched rows are never touched.
        with SessionMaker() as db:
            assert recover_stale_outbox(db, stale_after_seconds=600) == {
                "dispatching_reset": 0,
                "lost_requeued": 0,
            }
    finally:
        srv.shutdown()
