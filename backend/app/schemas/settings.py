from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

SecurityMode = Literal["STARTTLS", "SSL_TLS", "NONE"]


class SmtpSettingsOut(BaseModel):
    smtp_host: str
    smtp_port: int
    security_mode: SecurityMode
    username: str
    has_password: bool
    sender_name: str
    sender_email: str
    is_configured: bool
    last_test_status: str | None = None
    last_test_message: str | None = None
    last_tested_at: datetime | None = None


class SmtpSettingsIn(BaseModel):
    smtp_host: str = Field(..., min_length=1, max_length=255)
    smtp_port: int = Field(..., ge=1, le=65535)
    security_mode: SecurityMode = "STARTTLS"
    username: str = Field(default="", max_length=255)
    password: str | None = Field(default=None, max_length=512)
    sender_name: str = Field(default="", max_length=255)
    sender_email: EmailStr


class SmtpTestIn(BaseModel):
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    security_mode: SecurityMode | None = None
    username: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, max_length=512)
    sender_name: str | None = Field(default=None, max_length=255)
    sender_email: EmailStr | None = None


class SmtpTestOut(BaseModel):
    success: bool
    message: str
    smtp_code: int | None = None
    smtp_response: str | None = None
    tested_at: datetime


class BusinessProfileBase(BaseModel):
    business_name: str = Field(default="", max_length=255)
    business_email: str = Field(default="", max_length=320)
    business_gstin: str = Field(default="", max_length=64)
    payment_method: str = Field(default="", max_length=128)
    bank_name: str = Field(default="", max_length=255)
    bank_account_number: str = Field(default="", max_length=128)
    bank_ifsc: str = Field(default="", max_length=64)
    upi_id: str = Field(default="", max_length=128)
    payment_instructions: str = Field(default="", max_length=2000)


class BusinessProfileIn(BusinessProfileBase):
    pass


class BusinessProfileOut(BusinessProfileBase):
    pass
