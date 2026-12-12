from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Boolean, DateTime, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Settings(Base):
    __tablename__ = "settings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True, unique=True
    )
    smtp_host: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=587)
    security_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="STARTTLS"
    )  # STARTTLS | SSL_TLS | NONE
    username: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    encrypted_password: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sender_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    sender_email: Mapped[str] = mapped_column(String(320), nullable=False, default="")

    last_test_status: Mapped[str | None] = mapped_column(String(20), nullable=True)  # SUCCESS | FAILED
    last_test_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    default_invoice_output: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pdf_text"
    )  # pdf_text | pdf_image
    custom_email_subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    custom_email_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    embed_invoice_image: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Business Profile / Seller Payment Details (used across invoice templates)
    business_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    business_email: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    business_phone: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    business_address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    business_gstin: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    payment_method: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    bank_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    bank_account_number: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    bank_ifsc: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    swift_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    upi_id: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    payment_instructions: Mapped[str] = mapped_column(Text, nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
