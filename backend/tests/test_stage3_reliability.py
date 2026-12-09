from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_app_settings
from app.core.crypto import encrypt_secret
from app.core.database import Base
import app.models  # noqa: F401
from app.models.customer import Customer
from app.models.email_job import EmailJob
from app.models.invoice import Invoice
from app.models.order import Order, OrderItem
from app.models.reliability import DeadLetter, Outbox, SuppressionAuditLog
from app.models.settings import Settings
from app.modules.queue import worker_service
from app.modules.queue.rate_limiter import acquire_send_tokens, upsert_rate_limit
from app.modules.queue.reconciliation import generate_reconciliation_report
from app.modules.queue.suppression import add_suppression, is_suppressed, remove_suppression
from app.services.smtp_service import SmtpSendResult


@pytest.fixture()
def stage3_db(tmp_path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "stage3.db"
    engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    key = Fernet.generate_key().decode("utf-8")
    temp_dir = tmp_path / "tmp_inv"
    temp_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MAILNEXA_ENCRYPTION_KEY", key)
    monkeypatch.setenv("TEMP_INVOICE_DIR", str(temp_dir))
    get_app_settings.cache_clear()

    with TestSession() as db:
        db.add(
            Settings(
                smtp_host="smtp.example.com",
                smtp_port=587,
                security_mode="STARTTLS",
                username="mailer",
                encrypted_password=encrypt_secret("pw", key),
                sender_name="MailNexa",
                sender_email="billing@example.com",
            )
        )
        db.commit()

    try:
        yield TestSession
    finally:
        get_app_settings.cache_clear()
        engine.dispose()


def _create_job(db, email: str, order_num: str, inv_num: str, *, max_attempts: int = 3) -> EmailJob:
    cust = db.execute(select(Customer).where(Customer.email == email)).scalar_one_or_none()
    if cust is None:
        cust = Customer(id=uuid.uuid4(), name="Customer", email=email)
        db.add(cust)
        db.flush()
    order = Order(
        id=uuid.uuid4(),
        order_number=order_num,
        customer_id=cust.id,
        currency="USD",
        subtotal=Decimal("25.00"),
        tax=Decimal("0.00"),
        discount=Decimal("0.00"),
        shipping=Decimal("0.00"),
        grand_total=Decimal("25.00"),
        status="QUEUED",
        items=[
            OrderItem(
                id=uuid.uuid4(),
                product_name="Service",
                quantity=Decimal("1"),
                unit_price=Decimal("25.00"),
                line_total=Decimal("25.00"),
                position=0,
            )
        ],
    )
    db.add(order)
    db.flush()
    inv = Invoice(
        id=uuid.uuid4(),
        invoice_number=inv_num,
        order_id=order.id,
        currency="USD",
        subtotal=Decimal("25.00"),
        tax=Decimal("0.00"),
        discount=Decimal("0.00"),
        shipping=Decimal("0.00"),
        grand_total=Decimal("25.00"),
        generation_status="READY",
        send_status="QUEUED",
    )
    db.add(inv)
    db.flush()
    job = EmailJob(
        id=uuid.uuid4(),
        order_id=order.id,
        invoice_id=inv.id,
        recipient=email,
        state="QUEUED",
        max_attempts=max_attempts,
    )
    db.add(job)
    db.commit()
    return job


def test_idempotency_and_suppression_audit(stage3_db, monkeypatch: pytest.MonkeyPatch) -> None:
    TestSession = stage3_db
    with TestSession() as db:
        job = _create_job(db, "good@example.com", "ORD-2026-000001", "INV-2026-000001")
        sup_job = _create_job(db, "blocked@example.com", "ORD-2026-000002", "INV-2026-000002")
        add_suppression(db, address="blocked@example.com", reason="complaint", actor="owner", detail="Marked spam")
        db.commit()

    calls = 0

    def fake_smtp(cfg, msg, message_id, *, envelope_from=None):
        nonlocal calls
        calls += 1
        return SmtpSendResult(state="ACCEPTED", smtp_code=250, smtp_response="250 OK", message_id=message_id)

    monkeypatch.setattr(worker_service, "send_email_via_smtp", fake_smtp)

    # First execution succeeds
    r1 = worker_service.execute_email_job(job.id, purpose="send_attempt_1", session_factory=TestSession)
    assert r1["status"] == "accepted"
    assert calls == 1

    # Replaying the exact same (job_id, purpose) or terminal job does nothing
    r2 = worker_service.execute_email_job(job.id, purpose="send_attempt_1", session_factory=TestSession)
    assert r2["status"] in ("duplicate_skipped", "terminal_skip")
    assert calls == 1

    # Suppressed recipient is skipped without calling SMTP
    r3 = worker_service.execute_email_job(sup_job.id, purpose="send_attempt_1", session_factory=TestSession)
    assert r3["status"] == "suppressed"
    assert calls == 1

    # Removing suppression records audit log
    with TestSession() as db:
        assert is_suppressed(db, "blocked@example.com") is not None
        assert remove_suppression(db, address="blocked@example.com", actor="owner") is True
        db.commit()
        logs = list(db.execute(select(SuppressionAuditLog)).scalars())
        assert [l.action for l in logs] == ["ADDED", "REMOVED"]


def test_transient_retry_and_permanent_dead_letter(stage3_db, monkeypatch: pytest.MonkeyPatch) -> None:
    TestSession = stage3_db
    with TestSession() as db:
        temp_job = _create_job(db, "temp@example.com", "ORD-2026-000003", "INV-2026-000003", max_attempts=2)
        perm_job = _create_job(db, "bad@example.com", "ORD-2026-000004", "INV-2026-000004", max_attempts=3)

    # 1. Transient 421 error retries then dead-letters when max_attempts exhausted
    monkeypatch.setattr(
        worker_service,
        "send_email_via_smtp",
        lambda cfg, msg, mid, envelope_from=None: SmtpSendResult(
            state="REJECTED",
            smtp_code=421,
            smtp_response="421 Try again later",
            message_id=mid,
            error_detail="421 Try again later",
        ),
    )

    res1 = worker_service.execute_email_job(temp_job.id, purpose="attempt_1", session_factory=TestSession)
    assert res1["status"] == "retrying"
    res2 = worker_service.execute_email_job(temp_job.id, purpose="attempt_2", session_factory=TestSession)
    assert res2["status"] == "dead_letter"

    # 2. Permanent 550 fails fast (no retry) and auto-suppresses
    monkeypatch.setattr(
        worker_service,
        "send_email_via_smtp",
        lambda cfg, msg, mid, envelope_from=None: SmtpSendResult(
            state="REJECTED",
            smtp_code=550,
            smtp_response="550 5.1.1 User unknown",
            message_id=mid,
            error_detail="550 5.1.1 User unknown",
        ),
    )
    res_perm = worker_service.execute_email_job(perm_job.id, purpose="attempt_1", session_factory=TestSession)
    assert res_perm["status"] == "dead_letter"

    with TestSession() as db:
        dl = db.execute(select(DeadLetter).where(DeadLetter.job_id == perm_job.id)).scalar_one()
        assert dl.attempts == 1
        assert is_suppressed(db, "bad@example.com") is not None


def test_lease_sweeper_unknown_vs_safe_requeue(stage3_db) -> None:
    TestSession = stage3_db
    with TestSession() as db:
        j_before = _create_job(db, "a@example.com", "ORD-2026-000005", "INV-2026-000005")
        j_after = _create_job(db, "b@example.com", "ORD-2026-000006", "INV-2026-000006")
        expired_ts = datetime.now(timezone.utc) - timedelta(minutes=5)

        j_before.state = "SENDING"
        j_before.lease_until = expired_ts
        j_before.smtp_handoff_started_at = None

        j_after.state = "SENDING"
        j_after.lease_until = expired_ts
        j_after.smtp_handoff_started_at = expired_ts - timedelta(seconds=10)
        db.commit()

        sweep_res = worker_service.sweep_expired_leases(db)
        assert sweep_res["requeued"] == 1
        assert sweep_res["marked_unknown"] == 1

        db.refresh(j_before)
        db.refresh(j_after)
        assert j_before.state == "QUEUED"
        assert j_after.state == "UNKNOWN"
        outbox_rows = list(db.execute(select(Outbox).where(Outbox.aggregate_id == str(j_before.id))).scalars())
        assert len(outbox_rows) == 1
        # Must NEVER enqueue outbox resend for UNKNOWN
        unknown_outbox = list(db.execute(select(Outbox).where(Outbox.aggregate_id == str(j_after.id))).scalars())
        assert len(unknown_outbox) == 0


def test_token_bucket_rate_limiter_and_reconciliation(stage3_db) -> None:
    TestSession = stage3_db
    with TestSession() as db:
        upsert_rate_limit(db, scope="domain", key="gmail.com", tokens_per_minute=2, burst=2)
        ok1, _ = acquire_send_tokens(db, "u1@gmail.com")
        ok2, _ = acquire_send_tokens(db, "u2@gmail.com")
        ok3, wait3 = acquire_send_tokens(db, "u3@gmail.com")
        db.commit()
        assert ok1 is True and ok2 is True
        assert ok3 is False and wait3 >= 1.0

        j1 = _create_job(db, "u1@gmail.com", "ORD-2026-000007", "INV-2026-000007")
        j1.state = "ACCEPTED"
        j2 = _create_job(db, "u2@gmail.com", "ORD-2026-000008", "INV-2026-000008")
        j2.state = "UNKNOWN"
        db.commit()

        report = generate_reconciliation_report(db)
        assert report.total_orders == 2
        assert report.accepted_count == 1
        assert report.unknown_count == 1
