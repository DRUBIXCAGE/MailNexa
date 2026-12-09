from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class AutomationJobOut(BaseModel):
    id: uuid.UUID
    order_number: str | None = None
    recipient: str
    state: str
    attempt_count: int
    max_attempts: int
    next_attempt_at: datetime | None = None
    lease_until: datetime | None = None
    error_detail: str | None = None
    queued_at: datetime
    started_at: datetime | None = None


class DeadLetterOut(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    order_number: str | None = None
    recipient: str
    last_error: str
    attempts: int
    resolution: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class RateLimitIn(BaseModel):
    scope: Literal["domain", "connection"]
    key: str = Field(..., min_length=1, max_length=255)
    tokens_per_minute: int = Field(..., ge=1, le=6000)
    burst: int = Field(..., ge=1, le=500)


class RateLimitOut(BaseModel):
    id: uuid.UUID
    scope: str
    key: str
    tokens_per_minute: int
    burst: int
    tokens: Decimal
    updated_at: datetime


class AutomationOverviewOut(BaseModel):
    in_flight_count: int
    retrying_count: int
    unknown_count: int
    open_dead_letter_count: int
    undispatched_outbox_count: int
    in_flight_jobs: list[AutomationJobOut]
    retrying_jobs: list[AutomationJobOut]
    unknown_jobs: list[AutomationJobOut]
    dead_letters: list[DeadLetterOut]
    rate_limits: list[RateLimitOut]


class ResolveUnknownIn(BaseModel):
    decision: Literal["MARK_ACCEPTED", "RESEND"]


class SuppressionIn(BaseModel):
    address: EmailStr
    reason: Literal["manual", "complaint", "bounce"] = "manual"
    detail: str | None = Field(default=None, max_length=500)


class SuppressionOut(BaseModel):
    id: uuid.UUID
    address: str
    reason: str
    detail: str | None = None
    created_by: str
    created_at: datetime


class SuppressionAuditOut(BaseModel):
    id: uuid.UUID
    address: str
    action: str
    reason: str
    actor: str
    detail: str | None = None
    created_at: datetime


class SuppressionPageOut(BaseModel):
    entries: list[SuppressionOut]
    audit_logs: list[SuppressionAuditOut]


class ReconciliationReportOut(BaseModel):
    id: uuid.UUID
    report_date: date
    total_orders: int
    sent_count: int
    accepted_count: int
    bounced_count: int
    suppressed_count: int
    failed_count: int
    pending_count: int
    cancelled_count: int = 0
    unknown_count: int
    stuck_count: int
    dead_letter_count: int
    missing_invoice_count: int
    details_json: dict
    created_at: datetime
