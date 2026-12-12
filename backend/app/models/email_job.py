from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SendBatch(Base):
    __tablename__ = "send_batches"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    total_jobs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invoice_output_override: Mapped[str | None] = mapped_column(String(24), nullable=True)
    use_active_template: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # Bulk resend: per-batch subject override and explicit cross-domain SMTP re-route permission.
    custom_subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    allow_cross_domain: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    smtp_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("smtp_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    jobs: Mapped[list["EmailJob"]] = relationship("EmailJob", back_populates="batch")


class EmailJob(Base):
    __tablename__ = "email_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("send_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    smtp_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("smtp_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_key: Mapped[str] = mapped_column(String(120), nullable=False, default="", index=True)
    sending_domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    is_test_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    recipient: Mapped[str] = mapped_column(String(320), nullable=False, index=True)

    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="QUEUED", index=True
    )  # QUEUED | SENDING | RETRYING | ACCEPTED | REJECTED | FAILED | BOUNCED | SUPPRESSED | INVALID | UNKNOWN | CANCELLED
    smtp_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    smtp_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    envelope_token: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    unsubscribe_token: Mapped[str | None] = mapped_column(String(96), nullable=True, unique=True, index=True)
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("template_versions.id", ondelete="SET NULL"), nullable=True
    )
    template_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    output_format: Mapped[str | None] = mapped_column(String(24), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    smtp_handoff_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    bounce_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # HARD | SOFT
    bounce_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bounce_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    bounced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    batch: Mapped["SendBatch | None"] = relationship("SendBatch", back_populates="jobs")
    order: Mapped["Order | None"] = relationship("Order", back_populates="email_jobs")
    invoice: Mapped["Invoice | None"] = relationship("Invoice", back_populates="email_jobs")
    smtp_account: Mapped["SmtpAccount | None"] = relationship("SmtpAccount")
