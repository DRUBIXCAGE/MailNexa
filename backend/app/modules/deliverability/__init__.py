"""Stage 2 deliverability package (SPF/DKIM/DMARC, IMAP bounce capture, seed inbox, blocklist, risk)."""

from app.modules.deliverability.auth_check import (
    parse_authentication_results,
    run_dns_auth_check,
    run_live_auth_check,
)
from app.modules.deliverability.blocklist import run_blocklist_checks
from app.modules.deliverability.bounce_capture import (
    classify_bounce_type,
    match_and_apply_bounce,
    parse_dsn_message,
    poll_bounce_mailbox,
)
from app.modules.deliverability.imap_client import ImapConfig, test_imap_connection
from app.modules.deliverability.risk_scorer import (
    RISK_DISCLAIMER,
    RiskAssessment,
    RiskSignal,
    assess_deliverability_risk,
)
from app.modules.deliverability.seed_inbox import run_seed_inbox_placement_test

__all__ = [
    "ImapConfig",
    "RISK_DISCLAIMER",
    "RiskAssessment",
    "RiskSignal",
    "assess_deliverability_risk",
    "classify_bounce_type",
    "match_and_apply_bounce",
    "parse_authentication_results",
    "parse_dsn_message",
    "poll_bounce_mailbox",
    "run_blocklist_checks",
    "run_dns_auth_check",
    "run_live_auth_check",
    "run_seed_inbox_placement_test",
    "test_imap_connection",
]
