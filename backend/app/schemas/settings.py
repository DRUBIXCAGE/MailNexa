from __future__ import annotations

import uuid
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
    business_phone: str = Field(default="", max_length=64)
    business_address: str = Field(default="", max_length=1000)
    business_tax_id: str = Field(default="", max_length=64)
    business_gstin: str = Field(default="", max_length=64)
    payment_method: str = Field(default="", max_length=128)
    bank_name: str = Field(default="", max_length=255)
    bank_account_number: str = Field(default="", max_length=128)
    routing_number: str = Field(default="", max_length=64)
    bank_ifsc: str = Field(default="", max_length=64)
    swift_code: str = Field(default="", max_length=64)
    payment_link: str = Field(default="", max_length=255)
    upi_id: str = Field(default="", max_length=255)
    payment_instructions: str = Field(default="", max_length=2000)


class BusinessProfileIn(BusinessProfileBase):
    pass


class BusinessProfileOut(BusinessProfileBase):
    pass


class BillingProfileIn(BaseModel):
    profile_name: str = Field(default="", max_length=120)
    business_name: str = Field(default="", max_length=255)
    business_email: str = Field(default="", max_length=320)
    business_phone: str = Field(default="", max_length=64)
    business_address: str = Field(default="", max_length=1000)
    tax_id: str = Field(default="", max_length=64)
    payment_method: str = Field(default="", max_length=128)
    bank_name: str = Field(default="", max_length=255)
    bank_account_number: str = Field(default="", max_length=128)
    routing_number: str = Field(default="", max_length=64)
    swift_code: str = Field(default="", max_length=64)
    payment_link: str = Field(default="", max_length=255)
    payment_instructions: str = Field(default="", max_length=2000)
    default_tax_label: str = Field(default="", max_length=64)
    is_default: bool = False
    smtp_account_ids: list[uuid.UUID] | None = None


class BillingProfileOut(BaseModel):
    id: uuid.UUID
    profile_name: str
    business_name: str
    business_email: str
    business_phone: str
    business_address: str
    tax_id: str
    payment_method: str
    bank_name: str
    bank_account_number: str
    routing_number: str
    swift_code: str
    payment_link: str
    payment_instructions: str
    default_tax_label: str
    is_default: bool
    smtp_account_ids: list[uuid.UUID] = Field(default_factory=list)
    connected_smtp_names: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
