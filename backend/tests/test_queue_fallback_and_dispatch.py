from __future__ import annotations

import smtplib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import selectinload, sessionmaker

from app.core.config import get_app_settings
from app.core.database import Base, get_db
import app.models  # noqa: F401
from app.main import app as fastapi_app
from app.models.email_job import EmailJob
from app.models.invoice import Invoice
from app.models.order import Order
from app.models.reliability import Outbox
from app.modules.queue import tasks as queue_tasks
from app.modules.queue import worker_service
from app.modules.queue.outbox import enqueue_outbox_event
from app.services import send_service, smtp_service


@pytest.fixture()
def outbox_env(tmp_path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "outbox_chain.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = override_get_db

    key = Fernet.generate_key().decode("utf-8")
    temp_dir = tmp_path / "tmp_invoices"
    tpl_dir = tmp_path / "templates"
    temp_dir.mkdir(parents=True, exist_ok=True)
    tpl_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", key)
    monkeypatch.setenv("TEMP_INVOICE_DIR", str(temp_dir))
    monkeypatch.setenv("TEMPLATE_STORAGE_DIR", str(tpl_dir))
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:59999/0")
    get_app_settings.cache_clear()

    monkeypatch.setattr(queue_tasks, "SessionLocal", TestSession)
    monkeypatch.setattr(worker_service, "SessionLocal", TestSession)
    monkeypatch.setattr(send_service, "SessionLocal", TestSession)
    monkeypatch.setattr(queue_tasks.celery_app.conf, "task_always_eager", False)

    try:
        with TestClient(fastapi_app) as client:
            yield client, TestSession
    finally:
        fastapi_app.dependency_overrides.clear()
        get_app_settings.cache_clear()
        engine.dispose()


def _create_order_via_api(client: TestClient, acct_id: str, email: str) -> None:
    csv_bytes = (
        f"customer_name,customer_email,product_name,quantity,unit_price\n"
        f"Jane Doe,{email},Consulting,1,100.00\n"
    ).encode("utf-8")
    up = client.post(
        "/api/imports/upload",
        data={"smtp_account_id": acct_id},
        files={"file": ("orders.csv", csv_bytes, "text/csv")},
    )
    assert up.status_code == 200, up.text
    batch_id = up.json()["batch_id"]
    val = client.post(f"/api/imports/{batch_id}/validate", json={"column_mapping": up.json()["suggested_mapping"]})
    assert val.status_code == 200, val.text
    com = client.post(f"/api/imports/{batch_id}/commit", json={"smtp_account_id": acct_id})
    assert com.status_code == 200, com.text


def test_postgres_for_update_statements_have_no_outer_join_locks() -> None:
    pg = postgresql.dialect()

    job_stmt = select(EmailJob).where(EmailJob.id == uuid.uuid4()).with_for_update(of=EmailJob)
    job_sql = str(job_stmt.compile(dialect=pg))
    assert "LEFT OUTER JOIN" not in job_sql
    assert "FOR UPDATE OF email_jobs" in job_sql

    lease_stmt = (
        select(EmailJob)
        .options(selectinload(EmailJob.invoice), selectinload(EmailJob.order))
        .where(EmailJob.state == "SENDING")
        .with_for_update(of=EmailJob)
    )
    lease_sql = str(lease_stmt.compile(dialect=pg))
    assert "LEFT OUTER JOIN" not in lease_sql
    assert "FOR UPDATE OF email_jobs" in lease_sql

    order_stmt = (
        select(Order)
        .join(Invoice, Invoice.order_id == Order.id)
        .options(selectinload(Order.customer), selectinload(Order.invoice))
        .where(Order.status != "CANCELLED")
        .with_for_update(of=Order)
    )
    order_sql = str(order_stmt.compile(dialect=pg))
    assert "LEFT OUTER JOIN" not in order_sql
    assert "FOR UPDATE OF orders" in order_sql

    outbox_stmt = (
        select(Outbox)
        .where(Outbox.status == "pending", Outbox.dispatched_at.is_(None))
        .with_for_update(of=Outbox, skip_locked=True)
    )
    outbox_sql = str(outbox_stmt.compile(dialect=pg))
    assert "LEFT OUTER JOIN" not in outbox_sql
    assert "FOR UPDATE OF outbox SKIP LOCKED" in outbox_sql


def test_outbox_to_sweep_to_send_chain_and_utc_selection_and_manual_fallback(
    outbox_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, TestSession = outbox_env
    sent_recipients: list[str] = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=20):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            return (250, b"OK")

        def starttls(self, context=None):
            return (220, b"Ready")

        def login(self, user, pw):
            return (235, b"Auth OK")

        def noop(self):
            return (250, b"OK")

    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(
        worker_service,
        "send_email_via_smtp",
        lambda cfg, msg, mid, *, envelope_from=None: (
            sent_recipients.append(msg["To"])
            or smtp_service.SmtpSendResult(
                state="ACCEPTED",
                smtp_code=250,
                smtp_response="250 2.0.0 Accepted",
                message_id=mid,
            )
        ),
    )

    acct = client.post(
        "/api/smtp-accounts",
        json={
            "name": "US Billing SMTP",
            "provider": "custom_smtp",
            "smtp_host": "localhost",
            "smtp_port": 587,
            "security_mode": "STARTTLS",
            "username": "mailer@usstore.com",
            "password": "secret",
            "sender_name": "US Store",
            "sender_email": "billing@usstore.com",
            "is_default": True,
        },
    )
    assert acct.status_code in (200, 201), acct.text
    acct_id = acct.json()["id"]

    # Default non-eager config + default 'celery' queue
    assert queue_tasks.celery_app.conf.task_always_eager is False
    assert queue_tasks.celery_app.conf.task_default_queue == "celery"
    assert not queue_tasks.celery_app.conf.task_routes

    # 1. Send invoices writes Outbox with status='pending', dispatched_at=NULL, attempts=0 (does not pre-stamp)
    _create_order_via_api(client, acct_id, "sweep1@example.com")
    send_res = client.post(
        "/api/emails/send-batch",
        json={"idempotency_key": f"prod-{uuid.uuid4().hex[:8]}"},
    )
    assert send_res.status_code == 200, send_res.text
    job1_id = send_res.json()["jobs"][0]["id"]

    with TestSession() as db:
        row1 = db.execute(select(Outbox).where(Outbox.aggregate_id == job1_id)).scalar_one()
        assert row1.status == "pending"
        assert row1.dispatched_at is None
        assert row1.attempts == 0
        assert row1.available_at is not None

        # Future-due row (+5 mins IST -> UTC) must NOT be dispatched early
        ist = timezone(timedelta(hours=5, minutes=30))
        future_ist = datetime.now(ist) + timedelta(minutes=5)
        enqueue_outbox_event(
            db,
            aggregate="email_job",
            aggregate_id="future-dummy-job",
            event_type="send_invoice",
            idempotency_key="future_1",
            payload={"job_id": str(uuid.uuid4()), "purpose": "future_1"},
            available_at=future_ist,
        )
        db.commit()

    ov = client.get("/api/automation/overview")
    assert ov.status_code == 200
    assert ov.json()["undispatched_outbox_count"] == 2

    # 2. If enqueue raises during sweep, dispatched_at MUST remain NULL so the next sweep retries
    def fail_delay(job_id: str, purpose: str = "send_attempt_1"):
        raise ConnectionError("Broker temporarily unreachable")

    monkeypatch.setattr(queue_tasks.send_email_job_task, "delay", fail_delay)
    failed_sweep = queue_tasks.sweep_outbox_and_leases_task()
    assert failed_sweep["dispatched"] == 0

    with TestSession() as db:
        row_after_fail = db.execute(select(Outbox).where(Outbox.aggregate_id == job1_id)).scalar_one()
        assert row_after_fail.status == "pending"
        assert row_after_fail.dispatched_at is None
        assert row_after_fail.attempts == 1

    # 3. Once broker succeeds, sweep calls send_email_job_task.delay(...) and sets dispatched_at = now()
    dispatched_to_celery: list[tuple[str, str]] = []

    def fake_delay(job_id: str, purpose: str = "send_attempt_1"):
        dispatched_to_celery.append((job_id, purpose))

    monkeypatch.setattr(queue_tasks.send_email_job_task, "delay", fake_delay)
    sweep_res = queue_tasks.sweep_outbox_and_leases_task()
    assert sweep_res["dispatched"] == 1
    assert dispatched_to_celery == [(job1_id, "send_attempt_1")]

    with TestSession() as db:
        r1 = db.execute(select(Outbox).where(Outbox.aggregate_id == job1_id)).scalar_one()
        assert r1.status == "dispatched"
        assert r1.dispatched_at is not None
        assert r1.attempts == 2
        r_future = db.execute(select(Outbox).where(Outbox.aggregate_id == "future-dummy-job")).scalar_one()
        assert r_future.status == "pending"
        assert r_future.dispatched_at is None
        db.delete(r_future)
        db.commit()

    # Worker runs the received send_email_job_task
    task_res = queue_tasks.send_email_job_task(job1_id, "send_attempt_1")
    assert task_res["status"] == "accepted"
    assert sent_recipients == ["sweep1@example.com"]

    with TestSession() as db:
        j1 = db.execute(select(EmailJob).where(EmailJob.id == uuid.UUID(job1_id))).scalar_one()
        assert j1.state == "ACCEPTED"

    # 4. Manual Process queued now recovers a stuck QUEUED job safely via background fallback if broker is down
    monkeypatch.setattr(queue_tasks.send_email_job_task, "delay", fail_delay)
    monkeypatch.setattr(
        queue_tasks.send_email_job_task,
        "apply_async",
        lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("Broker offline")),
    )

    resend = client.post(
        f"/api/emails/{job1_id}/resend",
        json={"idempotency_key": f"resend-{uuid.uuid4().hex[:8]}"},
    )
    assert resend.status_code == 200
    stuck_id = resend.json()["id"]

    flush = client.post("/api/emails/dispatch-queued")
    assert flush.status_code == 200, flush.text
    assert flush.json()["queued_found"] == 1
    assert flush.json()["dispatched"] == 1
    assert flush.json()["mode"] == "background_fallback"
    assert len(sent_recipients) == 2

    with TestSession() as db:
        j2 = db.execute(select(EmailJob).where(EmailJob.id == uuid.UUID(stuck_id))).scalar_one()
        assert j2.state == "ACCEPTED"
