from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Boolean, DateTime, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BillingProfile(Base):
    """US-formatted company billing profile that can be edited and connected to SMTP accounts."""

    __tablename__ = "billing_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    profile_name: Mapped[str] = mapped_column(String(120), nullable=False)
    business_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    business_email: Mapped[str] = mapped_column(String(320), nullable=False, default="")
    business_phone: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    business_address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tax_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")  # Federal EIN / Tax ID

    payment_method: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    bank_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    bank_account_number: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    routing_number: Mapped[str] = mapped_column(String(64), nullable=False, default="")  # ABA Routing Number
    swift_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    payment_link: Mapped[str] = mapped_column(String(255), nullable=False, default="")  # Payment URL / Zelle
    payment_instructions: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_tax_label: Mapped[str] = mapped_column(String(64), nullable=False, default="Tax")

    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    smtp_accounts: Mapped[list["SmtpAccount"]] = relationship(
        "SmtpAccount", back_populates="billing_profile"
    )
    orders: Mapped[list["Order"]] = relationship(
        "Order", back_populates="billing_profile"
    )
