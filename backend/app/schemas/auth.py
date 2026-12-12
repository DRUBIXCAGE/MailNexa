from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., max_length=256)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: Literal["superadmin", "user"]
    is_active: bool
    must_change_password: bool
    last_login_at: datetime | None = None
    created_at: datetime
    locked_until: datetime | None = None
    credit_balance: int = 0

    model_config = {"from_attributes": True}


class AuthStatusOut(BaseModel):
    setup_required: bool


class ChangePasswordIn(BaseModel):
    current_password: str = Field(..., max_length=256)
    new_password: str = Field(..., max_length=256)


class UserCreateIn(BaseModel):
    email: str = Field(..., max_length=320)
    name: str = Field(default="", max_length=200)
    password: str = Field(..., max_length=256)
    must_change_password: bool = True


class UserUpdateIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class ResetPasswordIn(BaseModel):
    new_password: str = Field(..., max_length=256)
    must_change_password: bool = True


class CreditAdjustIn(BaseModel):
    delta: int = Field(..., ge=-10_000_000, le=10_000_000)
    note: str = Field(default="", max_length=500)


class CreditLedgerOut(BaseModel):
    id: uuid.UUID
    delta: int
    balance_after: int
    kind: Literal["topup", "deduct", "send"]
    note: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class CreditStatusOut(BaseModel):
    unlimited: bool
    balance: int
    reserved: int
    available: int
    contact_telegram: str | None = None
    contact_whatsapp: str | None = None
    credits_note: str | None = None
