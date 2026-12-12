from app.models.billing_profile import BillingProfile
from app.models.customer import Customer
from app.models.deliverability import (
    AuthResult,
    BlocklistCheck,
    BounceMailbox,
    DeliverabilitySignal,
    InboxTest,
    SeedMailbox,
)
from app.models.email_job import EmailJob, SendBatch
from app.models.import_batch import ImportBatch, ImportRow
from app.models.invoice import Invoice
from app.models.order import Order, OrderAuditLog, OrderItem
from app.models.reliability import (
    DeadLetter,
    JobIdempotency,
    Outbox,
    RateLimit,
    ReconciliationReport,
    Suppression,
    SuppressionAuditLog,
)
from app.models.queue_settings import QueueSettings
from app.models.sequence import Sequence
from app.models.settings import Settings
from app.models.smtp_account import AccountAuditLog, SmtpAccount, SmtpAccountImportBatch
from app.models.user import CreditLedger, User, UserSession
from app.models.templates import (
    InvoiceTemplate,
    TemplateFieldMapping,
    TemplateFont,
    TemplateVersion,
)

__all__ = [
    "AuthResult",
    "BillingProfile",
    "BlocklistCheck",
    "BounceMailbox",
    "Customer",
    "DeadLetter",
    "DeliverabilitySignal",
    "EmailJob",
    "ImportBatch",
    "ImportRow",
    "InboxTest",
    "Invoice",
    "InvoiceTemplate",
    "JobIdempotency",
    "Order",
    "OrderAuditLog",
    "OrderItem",
    "Outbox",
    "QueueSettings",
    "RateLimit",
    "ReconciliationReport",
    "SeedMailbox",
    "SendBatch",
    "Sequence",
    "Settings",
    "SmtpAccount",
    "SmtpAccountImportBatch",
    "AccountAuditLog",
    "Suppression",
    "SuppressionAuditLog",
    "TemplateFieldMapping",
    "TemplateFont",
    "TemplateVersion",
    "CreditLedger",
    "User",
    "UserSession",
]

# Per-user row filtering on every session (see app/core/tenancy.py).
from app.core.tenancy import install as _install_tenancy  # noqa: E402

_install_tenancy()

from app.services.credit_service import install as _install_credits  # noqa: E402

_install_credits()
