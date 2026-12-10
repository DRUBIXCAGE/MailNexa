from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

SecurityMode = Literal["STARTTLS", "SSL_TLS", "NONE"]

VALID_PROVIDERS = {
    "custom_smtp",
    "gmail",
    "google_workspace_relay",
    "amazon_ses",
    "sendgrid",
    "mailgun",
    "postmark",
    "brevo",
    "smtp2go",
    "mailjet",
    "other",
}


class ProviderPresetOut(BaseModel):
    key: str
    label: str
    default_host: str
    default_port: int
    default_security_mode: SecurityMode
    username_hint: str
    hint: str
    requires_region: bool = False
    default_username: str = ""


class SmtpAccountIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    provider: str = Field(default="custom_smtp", max_length=48)
    aws_region: str | None = Field(default=None, max_length=32)
    smtp_host: str = Field(default="", max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    security_mode: SecurityMode = "STARTTLS"
    username: str = Field(default="", max_length=255)
    password: str | None = Field(default=None, max_length=512)
    sender_name: str = Field(default="", max_length=255)
    sender_email: EmailStr
    client_key: str | None = Field(default="", max_length=120)
    per_minute_limit: int | None = Field(default=None, ge=1, le=10000)
    daily_limit: int | None = Field(default=None, ge=1, le=1000000)
    per_day_limit: int | None = Field(default=None, ge=1, le=1000000)
    is_default: bool = False
    billing_profile_id: uuid.UUID | None = None

    @field_validator("provider")
    @classmethod
    def _validate_provider(cls, value: str) -> str:
        low = value.strip().lower()
        if low == "shopify":
            raise ValueError("Shopify is an order source, not an email sender provider.")
        if low not in VALID_PROVIDERS:
            raise ValueError(f"Unsupported SMTP provider '{value}'.")
        return low

    @field_validator("client_key")
    @classmethod
    def _clean_client_key(cls, value: str | None) -> str:
        return (value or "").strip()


class SmtpAccountTestIn(BaseModel):
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    security_mode: SecurityMode | None = None
    username: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, max_length=512)
    sender_name: str | None = Field(default=None, max_length=255)
    sender_email: EmailStr | None = None


class SmtpAccountOut(BaseModel):
    id: uuid.UUID
    name: str
    provider: str
    provider_label: str
    aws_region: str | None = None
    smtp_host: str
    smtp_port: int
    security_mode: SecurityMode
    username: str
    has_password: bool
    masked_password: str
    sender_name: str
    sender_email: str
    sender_domain: str
    client_key: str = ""
    per_minute_limit: int
    daily_limit: int
    per_day_limit: int = 500
    sent_last_minute: int = 0
    sent_today: int = 0
    sent_total: int = 0
    accepted_total: int = 0
    failed_total: int = 0
    status: str
    paused_reason: str | None = None
    cooling_until: datetime | None = None
    cooldown_until: datetime | None = None
    consecutive_failures: int = 0
    is_default: bool = False
    billing_profile_id: uuid.UUID | None = None
    billing_profile_name: str | None = None
    last_test_status: str | None = None
    last_test_message: str | None = None
    last_tested_at: datetime | None = None
    created_at: datetime


class AccountAuditLogOut(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID | None = None
    account_label: str
    action: str
    detail: str | None = None
    created_at: datetime


class SmtpAccountRejectedRowOut(BaseModel):
    row_number: int
    raw_data: dict[str, str]
    errors: list[dict[str, str]]


class SmtpAccountCsvImportOut(BaseModel):
    import_batch_id: uuid.UUID
    filename: str
    imported_count: int
    rejected_count: int
    accounts: list[SmtpAccountOut]
    rejected_preview: list[SmtpAccountRejectedRowOut]
