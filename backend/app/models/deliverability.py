from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SeedMailbox(Base):
    __tablename__ = "seed_mailboxes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True
    )  # GMAIL | OUTLOOK | YAHOO | OTHER
    email_address: Mapped[str] = mapped_column(String(320), nullable=False)
    imap_host: Mapped[str] = mapped_column(String(255), nullable=False)
    imap_port: Mapped[int] = mapped_column(Integer, nullable=False, default=993)
    security_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="SSL_TLS"
    )  # SSL_TLS | STARTTLS | NONE
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    encrypted_password: Mapped[str] = mapped_column(Text, nullable=False, default="")
    spam_folder: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    last_test_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_test_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class BounceMailbox(Base):
    __tablename__ = "bounce_mailbox"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    email_address: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    imap_host: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    imap_port: Mapped[int] = mapped_column(Integer, nullable=False, default=993)
    security_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="SSL_TLS")
    username: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    encrypted_password: Mapped[str] = mapped_column(Text, nullable=False, default="")
    folder: Mapped[str] = mapped_column(String(128), nullable=False, default="INBOX")
    use_verp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    last_poll_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_poll_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class AuthResult(Base):
    __tablename__ = "auth_results"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    dkim_selector: Mapped[str | None] = mapped_column(String(128), nullable=True)

    spf: Mapped[str] = mapped_column(String(32), nullable=False)  # PASS | FAIL | MISSING | ERROR
    dkim: Mapped[str] = mapped_column(String(32), nullable=False)  # PASS | FAIL | MISSING | ERROR
    dmarc: Mapped[str] = mapped_column(String(32), nullable=False)  # PASS | FAIL | MISSING | ERROR

    spf_aligned: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    dkim_aligned: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    alignment: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UNKNOWN"
    )  # ALIGNED | PARTIAL | UNALIGNED | UNKNOWN
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="dns")  # dns | live
    raw: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class InboxTest(Base):
    __tablename__ = "inbox_tests"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    seed_mailbox_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("seed_mailboxes.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    seed_address: Mapped[str] = mapped_column(String(320), nullable=False)
    placement: Mapped[str] = mapped_column(
        String(24), nullable=False
    )  # INBOX | SPAM | NOT_FOUND | ERROR
    folder_found: Mapped[str | None] = mapped_column(String(128), nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    auth_results_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class BlocklistCheck(Base):
    __tablename__ = "blocklist_checks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)  # domain | ip
    target: Mapped[str] = mapped_column(String(255), nullable=False)
    list_name: Mapped[str] = mapped_column(String(128), nullable=False)
    list_zone: Mapped[str] = mapped_column(String(255), nullable=False)
    listed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="NOT_LISTED"
    )  # NOT_LISTED | LISTED | ERROR | SKIPPED
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class DeliverabilitySignal(Base):
    """Stores ARF complaints and external FBL/reputation signals (Google Postmaster / Microsoft SNDS)."""

    __tablename__ = "deliverability_signals"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(
        String(48), nullable=False, index=True
    )  # arf | google_postmaster | microsoft_snds
    signal_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default="complaint"
    )  # complaint | spam_rate | reputation | trap_hits
    domain_or_ip: Mapped[str] = mapped_column(String(255), nullable=False, default="", index=True)
    recipient: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    spam_rate: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reputation: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trap_hits: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RECORDED")
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
