from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

from app.modules.queue.queue_settings import parse_hhmm


class QueueSettingsOut(BaseModel):
    paused: bool
    paused_reason: str | None = None
    paused_at: datetime | None = None
    pace_ms: int
    default_per_minute_limit: int
    default_daily_limit: int
    max_attempts: int
    retry_base_seconds: int
    retry_max_seconds: int
    window_enabled: bool
    window_start: str
    window_end: str
    window_tz: str
    auto_fix_emails: bool = True
    contact_telegram: str | None = None
    contact_whatsapp: str | None = None
    credits_note: str | None = None


class QueueSettingsIn(BaseModel):
    pace_ms: int = Field(..., ge=0, le=60000)
    default_per_minute_limit: int = Field(..., ge=1, le=10000)
    default_daily_limit: int = Field(..., ge=1, le=1000000)
    max_attempts: int = Field(..., ge=1, le=10)
    retry_base_seconds: int = Field(..., ge=5, le=3600)
    retry_max_seconds: int = Field(..., ge=5, le=86400)
    window_enabled: bool = False
    window_start: str = "09:00"
    window_end: str = "20:00"
    window_tz: str = "Asia/Kolkata"
    auto_fix_emails: bool = True
    contact_telegram: str | None = Field(default=None, max_length=100)
    contact_whatsapp: str | None = Field(default=None, max_length=30)
    credits_note: str | None = Field(default=None, max_length=1000)
    apply_limits_to_all_accounts: bool = False

    @field_validator("window_start", "window_end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        t = parse_hhmm(v)
        return f"{t.hour:02d}:{t.minute:02d}"

    @field_validator("window_tz")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v.strip())
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone '{v}'.") from exc
        return v.strip()

    @model_validator(mode="after")
    def _retry_range(self) -> "QueueSettingsIn":
        if self.retry_max_seconds < self.retry_base_seconds:
            raise ValueError("Maximum retry wait must be at least the first retry wait.")
        return self


class QueuePauseIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class QueueStatusOut(BaseModel):
    settings: QueueSettingsOut
    held: bool
    hold_reason: str | None = None
    window_open: bool
    next_window_open: datetime | None = None
    queued: int
    scheduled: int
    retrying: int
    sending: int
    accounts_updated: int | None = None
