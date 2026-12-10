from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

ImapSecurityMode = Literal["SSL_TLS", "STARTTLS", "NONE"]
SeedProvider = Literal["GMAIL", "OUTLOOK", "YAHOO", "OTHER"]


class SeedMailboxIn(BaseModel):
    provider: SeedProvider
    email_address: EmailStr
    imap_host: str = Field(..., min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    security_mode: ImapSecurityMode = "SSL_TLS"
    username: str = Field(..., min_length=1, max_length=255)
    password: str | None = Field(default=None, max_length=512)
    spam_folder: str | None = Field(default=None, max_length=128)
    is_active: bool = True


class SeedMailboxOut(BaseModel):
    id: uuid.UUID
    provider: str
    email_address: str
    imap_host: str
    imap_port: int
    security_mode: ImapSecurityMode
    username: str
    has_password: bool
    spam_folder: str | None = None
    is_active: bool
    last_test_status: str | None = None
    last_test_message: str | None = None
    last_tested_at: datetime | None = None


class BounceMailboxIn(BaseModel):
    email_address: EmailStr
    imap_host: str = Field(..., min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    security_mode: ImapSecurityMode = "SSL_TLS"
    username: str = Field(..., min_length=1, max_length=255)
    password: str | None = Field(default=None, max_length=512)
    folder: str = Field(default="INBOX", min_length=1, max_length=128)
    use_verp: bool = False


class BounceMailboxOut(BaseModel):
    is_configured: bool
    email_address: str
    imap_host: str
    imap_port: int
    security_mode: ImapSecurityMode
    username: str
    has_password: bool
    folder: str
    use_verp: bool
    last_poll_status: str | None = None
    last_poll_message: str | None = None
    last_polled_at: datetime | None = None


class ImapTestOut(BaseModel):
    success: bool
    message: str
    tested_at: datetime


class AuthResultOut(BaseModel):
    id: uuid.UUID
    domain: str
    dkim_selector: str | None = None
    spf: str
    dkim: str
    dmarc: str
    spf_aligned: bool | None = None
    dkim_aligned: bool | None = None
    alignment: str
    source: str
    raw: dict
    created_at: datetime


class BlocklistCheckOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    target_type: str
    target: str
    list_name: str
    list_zone: str
    listed: bool
    status: str
    response_text: str | None = None
    created_at: datetime


class InboxTestOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    seed_mailbox_id: uuid.UUID | None = None
    provider: str
    seed_address: str
    placement: str
    folder_found: str | None = None
    message_id: str | None = None
    auth_results_raw: str | None = None
    error_detail: str | None = None
    created_at: datetime


class RiskSignalOut(BaseModel):
    category: str
    severity: str
    observation: str
    fix: str


class RiskAssessmentOut(BaseModel):
    level: str
    disclaimer: str
    signals: list[RiskSignalOut]
    evaluated_at: datetime


class BouncedJobOut(BaseModel):
    id: uuid.UUID
    order_number: str | None = None
    recipient: str
    bounce_type: str | None = None
    bounce_code: str | None = None
    bounce_detail: str | None = None
    bounced_at: datetime | None = None


class RunChecksIn(BaseModel):
    dkim_selector: str | None = Field(default=None, max_length=128)
    run_live_auth: bool = True
    ip_override: str | None = Field(default=None, max_length=64)


class RunInboxTestIn(BaseModel):
    wait_seconds: int = Field(default=20, ge=3, le=60)


class BouncePollOut(BaseModel):
    scanned: int
    matched: int
    matched_job_ids: list[str]
    polled_at: datetime


class DomainAuthGateItemOut(BaseModel):
    domain: str
    passed: bool
    override_allowed: bool
    spf_status: str
    dkim_status: str
    dmarc_status: str
    alignment_status: str
    source: str | None = None
    stale: bool = False
    checked_at: datetime | None = None
    reasons: list[str]
    recommended_fix: str | None = None


class AuthGateCheckOut(BaseModel):
    auth_gate_enabled: bool
    override_allowed: bool
    all_passed: bool
    domains: list[DomainAuthGateItemOut]


class ArfComplaintIn(BaseModel):
    raw_report: str | None = None
    feedback_type: str = Field(default="abuse", max_length=64)
    recipient: str | None = Field(default=None, max_length=320)
    recipients: list[str] = Field(default_factory=list)
    domain: str | None = Field(default=None, max_length=255)
    reporting_mta: str | None = Field(default=None, max_length=255)
    source_ip: str | None = Field(default=None, max_length=64)
    summary: str | None = Field(default=None, max_length=1000)


class FblSignalIn(BaseModel):
    provider: str = Field(default="google_postmaster", max_length=64)
    domain: str = Field(..., min_length=1, max_length=255)
    signal_type: str = Field(default="spam_rate", max_length=64)
    severity: str = Field(default="WARN", max_length=20)
    spam_rate: float | None = None
    recipient: str | None = Field(default=None, max_length=320)
    recipients: list[str] = Field(default_factory=list)
    summary: str | None = Field(default=None, max_length=1000)
    raw_payload: dict | None = None


class DeliverabilitySignalOut(BaseModel):
    id: uuid.UUID
    provider: str
    domain: str
    signal_type: str
    recipient: str | None = None
    severity: str
    summary: str | None = None
    raw_payload: dict
    created_at: datetime


class HookIngestOut(BaseModel):
    suppressed_addresses: list[str]
    signal: DeliverabilitySignalOut


class DeliverabilitySummaryOut(BaseModel):
    domain: str | None = None
    smtp_host: str | None = None
    risk: RiskAssessmentOut
    preferred_auth: AuthResultOut | None = None
    latest_dns_auth: AuthResultOut | None = None
    latest_live_auth: AuthResultOut | None = None
    blocklists: list[BlocklistCheckOut]
    inbox_tests: list[InboxTestOut]
    recent_bounces: list[BouncedJobOut]
    seed_mailboxes: list[SeedMailboxOut]
    bounce_mailbox: BounceMailboxOut
