from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SmtpAccount(Base):
    """Saved SMTP sender account bound to stores/batches with encrypted credentials and hard caps."""

    __tablename__ = "smtp_accounts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(48), nullable=False, default="custom_smtp")
    aws_region: Mapped[str | None] = mapped_column(String(32), nullable=True)

    smtp_host: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=587)
    security_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="STARTTLS"
    )  # STARTTLS | SSL_TLS | NONE
    username: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    encrypted_password: Mapped[str] = mapped_column(Text, nullable=False, default="")

    client_key: Mapped[str] = mapped_column(String(120), nullable=False, default="", index=True)
    sender_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    sender_email: Mapped[str] = mapped_column(String(320), nullable=False)
    sender_domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)

    per_minute_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    daily_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=500)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ACTIVE", index=True
    )  # ACTIVE | COOLING | PAUSED
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cooling_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    billing_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("billing_profiles.id", ondelete="SET NULL"), nullable=True, index=True
    )

    last_test_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_test_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    billing_profile: Mapped["BillingProfile | None"] = relationship(
        "BillingProfile", back_populates="smtp_accounts"
    )
    audit_logs: Mapped[list["AccountAuditLog"]] = relationship(
        "AccountAuditLog",
        back_populates="account",
        cascade="all, delete-orphan",
        order_by="AccountAuditLog.created_at.desc()",
    )


class AccountAuditLog(Base):
    """Audit trail for SMTP account creations, edits, pauses, resumes, and CSV imports."""

    __tablename__ = "account_audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("smtp_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_label: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    account: Mapped["SmtpAccount | None"] = relationship("SmtpAccount", back_populates="audit_logs")


class SmtpAccountImportBatch(Base):
    """Tracks CSV uploads of SMTP accounts so rejected rows can be downloaded with error reasons."""

    __tablename__ = "smtp_account_import_batches"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    headers_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    imported_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_rows_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
