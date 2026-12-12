from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class SendBatchIn(BaseModel):
    idempotency_key: str = Field(..., min_length=8, max_length=128)
    order_ids: list[uuid.UUID] | None = None
    invoice_output: Literal["pdf_text", "pdf_image"] | None = None
    use_active_template: bool | None = None
    override_auth_gate: bool = False


class EmailJobOut(BaseModel):
    id: uuid.UUID
    batch_id: uuid.UUID | None = None
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    order_status: str | None = None
    invoice_number: str | None = None
    smtp_account_id: uuid.UUID | None = None
    smtp_account_name: str | None = None
    smtp_provider: str | None = None
    sender_email: str | None = None
    is_test_email: bool = False
    recipient: str
    state: str
    smtp_code: int | None = None
    smtp_response: str | None = None
    message_id: str | None = None
    envelope_token: str | None = None
    template_version_id: uuid.UUID | None = None
    template_label: str | None = None
    output_format: str | None = None
    error_detail: str | None = None
    bounce_type: str | None = None
    bounce_code: str | None = None
    bounce_detail: str | None = None
    bounced_at: datetime | None = None
    queued_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class SendBatchOut(BaseModel):
    batch_id: uuid.UUID
    idempotency_key: str
    already_submitted: bool
    total_jobs: int
    jobs: list[EmailJobOut]


class SendTestEmailIn(BaseModel):
    recipient: EmailStr | None = None
    smtp_account_id: uuid.UUID | None = None


class ResendHistoryIn(BaseModel):
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class DispatchQueuedOut(BaseModel):
    queued_found: int
    dispatched: int
    mode: str
    detail: str


class SmtpAccountSendoutOut(BaseModel):
    id: uuid.UUID
    name: str
    provider_label: str
    sender_email: str
    sender_domain: str
    status: str
    per_minute_limit: int
    daily_limit: int
    sent_last_minute: int = 0
    sent_today: int = 0
    sent_total: int = 0
    accepted_total: int = 0
    failed_total: int = 0


class DashboardSummaryOut(BaseModel):
    total_orders: int
    ready_to_send: int
    in_progress: int
    accepted_emails: int
    rejected_or_failed_emails: int
    cancelled_orders: int = 0
    smtp_configured: bool
    smtp_host: str
    smtp_port: int
    security_mode: str
    sender_email: str
    last_test_status: str | None = None
    last_test_message: str | None = None
    last_tested_at: datetime | None = None
    renderer_available: bool = True
    renderer_html_pdf_ok: bool = True
    renderer_pdf_image_ok: bool = True
    renderer_engine: str = "playwright-chromium"
    renderer_detail: str = ""
    renderer_checked_at: datetime | None = None
    api_status: str = "up"
    worker_status: str = "up"
    worker_detail: str = ""
    redis_status: str = "up"
    redis_detail: str = ""
    smtp_sendouts: list[SmtpAccountSendoutOut] = Field(default_factory=list)


class BulkResendIn(BaseModel):
    idempotency_key: str = Field(..., min_length=8, max_length=128)
    job_ids: list[uuid.UUID] | None = None
    order_ids: list[uuid.UUID] | None = None
    smtp_account_id: uuid.UUID | None = None  # None = keep each order's account
    invoice_output: Literal["pdf_text", "pdf_image"] | None = None  # None = keep
    use_active_template: bool | None = None  # None = keep each order's preference
    custom_subject: str | None = Field(default=None, max_length=500)
    scheduled_at: datetime | None = None  # None/past = send now
    recipient_overrides: dict[uuid.UUID, str] | None = None  # order_id -> corrected email
    remove_from_suppression: bool = False
    dry_run: bool = False


class BulkResendItemOut(BaseModel):
    order_id: uuid.UUID | None = None
    order_number: str | None = None
    recipient: str
    current_state: str
    action: Literal["send", "skip"]
    reason: str | None = None
    issues: list[str] = []
    supersedes: int = 0
    new_recipient: str | None = None
    job_id: uuid.UUID | None = None


class BulkResendOut(BaseModel):
    dry_run: bool
    already_submitted: bool
    batch_id: uuid.UUID | None = None
    total_selected: int
    will_send: int
    skipped: int
    items: list[BulkResendItemOut]
