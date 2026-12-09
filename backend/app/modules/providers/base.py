from __future__ import annotations

from email.message import EmailMessage
from typing import Protocol

from app.services.smtp_service import (
    SmtpConfig,
    SmtpSendResult,
    SmtpTestResult,
    send_email_via_smtp,
    test_smtp_connection,
)


class MailTransportAdapter(Protocol):
    """Transport adapter seam for SMTP now and HTTP provider APIs (SES/SendGrid/Postmark) later."""

    def test_connection(self, cfg: SmtpConfig) -> SmtpTestResult: ...

    def send_message(
        self,
        cfg: SmtpConfig,
        message: EmailMessage,
        message_id: str,
        *,
        envelope_from: str | None = None,
    ) -> SmtpSendResult: ...


class SmtpTransportAdapter:
    """Standard SMTP transport adapter used for all SMTP-backed providers in Stage 3."""

    def test_connection(self, cfg: SmtpConfig) -> SmtpTestResult:
        return test_smtp_connection(cfg)

    def send_message(
        self,
        cfg: SmtpConfig,
        message: EmailMessage,
        message_id: str,
        *,
        envelope_from: str | None = None,
    ) -> SmtpSendResult:
        return send_email_via_smtp(cfg, message, message_id, envelope_from=envelope_from)
