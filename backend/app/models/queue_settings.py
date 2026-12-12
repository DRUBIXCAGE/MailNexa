from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class QueueSettings(Base):
    """Single-row, UI-editable queue controls. NULL numeric values fall back to the .env defaults."""

    __tablename__ = "queue_settings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Pause / resume: while paused nothing is handed to the SMTP worker; queued mail stays stored.
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Send speed
    pace_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_per_minute_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_daily_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Retries
    max_attempts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_base_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_max_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Sending hours (local wall-clock window, may wrap past midnight e.g. 22:00-06:00)
    window_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    window_start: Mapped[str] = mapped_column(String(5), nullable=False, default="09:00")
    window_end: Mapped[str] = mapped_column(String(5), nullable=False, default="20:00")
    window_tz: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")

    # Fix obvious recipient typos (".con" -> ".com", "gmial.com" -> "gmail.com") before sending
    auto_fix_emails: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Shown to users when they need more credits (no online payment; superadmin tops up by hand)
    contact_telegram: Mapped[str | None] = mapped_column(String(100), nullable=True)
    contact_whatsapp: Mapped[str | None] = mapped_column(String(30), nullable=True)
    credits_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
