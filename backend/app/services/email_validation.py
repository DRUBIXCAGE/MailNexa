from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import dns.exception
import dns.resolver
from email_validator import EmailNotValidError, validate_email

from app.core.config import get_app_settings

DISPOSABLE_DOMAINS: frozenset[str] = frozenset(
    {
        "10minutemail.com",
        "10minutemail.net",
        "dispostable.com",
        "fakeinbox.com",
        "getnada.com",
        "guerrillamail.com",
        "guerrillamail.info",
        "guerrillamail.net",
        "guerrillamail.org",
        "maildrop.cc",
        "mailinator.com",
        "mailinator.net",
        "mintemail.com",
        "mohmal.com",
        "sharklasers.com",
        "temp-mail.org",
        "tempmail.com",
        "tempmail.net",
        "throwawaymail.com",
        "trashmail.com",
        "yopmail.com",
        "yopmail.fr",
        "yopmail.net",
    }
)

ROLE_LOCAL_PARTS: frozenset[str] = frozenset(
    {
        "abuse",
        "admin",
        "bounce",
        "bounces",
        "devnull",
        "do-not-reply",
        "donotreply",
        "hostmaster",
        "info",
        "mailer-daemon",
        "no-reply",
        "noreply",
        "null",
        "postmaster",
        "root",
        "sales",
        "spam",
        "support",
        "unsubscribe",
        "webmaster",
    }
)

_MX_CACHE_LOCK = threading.Lock()
_MX_CACHE: dict[str, tuple[float, bool, str]] = {}
_MX_CACHE_TTL_SECONDS = 300.0


@dataclass(frozen=True)
class EmailValidationOutcome:
    valid: bool
    normalized_email: str
    reason: str
    category: str  # valid | syntax | disposable | role | mx


def _check_domain_mx(domain: str) -> tuple[bool, str]:
    norm = domain.strip().lower().rstrip(".")
    now = time.monotonic()
    with _MX_CACHE_LOCK:
        cached = _MX_CACHE.get(norm)
        if cached is not None and (now - cached[0]) < _MX_CACHE_TTL_SECONDS:
            return cached[1], cached[2]

    ok = False
    reason = ""
    try:
        answers = dns.resolver.resolve(norm, "MX", lifetime=4.0)
        hosts = [str(r.exchange).strip().rstrip(".") for r in answers if getattr(r, "exchange", None) is not None]
        # Null MX per RFC 7505 (exchange ".") means domain explicitly accepts no email
        valid_hosts = [h for h in hosts if h and h != "."]
        if valid_hosts:
            ok = True
        else:
            reason = f"Domain '{norm}' does not accept email (null or empty MX record)."
    except dns.resolver.NXDOMAIN:
        reason = f"Email domain '{norm}' does not exist (NXDOMAIN)."
    except (dns.resolver.NoAnswer, dns.resolver.NoNameservers, dns.exception.Timeout, Exception) as exc:
        reason = f"Domain '{norm}' has no reachable MX records ({type(exc).__name__})."

    with _MX_CACHE_LOCK:
        _MX_CACHE[norm] = (now, ok, reason)
    return ok, reason


def validate_recipient_email(
    raw_email: str,
    *,
    check_mx: bool | None = None,
    block_disposable: bool = True,
    block_role: bool | None = None,
) -> EmailValidationOutcome:
    """Validate recipient email: RFC syntax, disposable/role blocklist, and domain MX lookup."""
    cleaned = (raw_email or "").strip()
    if not cleaned:
        return EmailValidationOutcome(False, "", "Customer email is required.", "syntax")
    if "@" not in cleaned:
        return EmailValidationOutcome(False, "", "Email is missing the @ sign.", "syntax")
    local_part, _, domain_part = cleaned.partition("@")
    if not local_part:
        return EmailValidationOutcome(False, "", "Email is missing the name before the @ sign.", "syntax")
    if not domain_part or "." not in domain_part:
        return EmailValidationOutcome(
            False,
            "",
            "Email domain must include a dot (for example, name@example.com).",
            "syntax",
        )

    try:
        info = validate_email(cleaned, check_deliverability=False)
        normalized = info.normalized.lower()
    except EmailNotValidError:
        return EmailValidationOutcome(False, "", "Email address format is invalid.", "syntax")

    norm_local, _, norm_domain = normalized.partition("@")
    base_local = norm_local.split("+", 1)[0]

    if block_disposable and norm_domain in DISPOSABLE_DOMAINS:
        return EmailValidationOutcome(
            False,
            normalized,
            f"Disposable email domain '{norm_domain}' is blocked.",
            "disposable",
        )

    app_settings = get_app_settings()
    do_role = app_settings.email_block_role_addresses if block_role is None else block_role
    if do_role and (norm_local in ROLE_LOCAL_PARTS or base_local in ROLE_LOCAL_PARTS):
        return EmailValidationOutcome(
            False,
            normalized,
            f"Role/system email address '{normalized}' is blocked from bulk invoice sends.",
            "role",
        )

    do_mx = app_settings.email_check_mx if check_mx is None else check_mx
    if do_mx:
        mx_ok, mx_reason = _check_domain_mx(norm_domain)
        if not mx_ok:
            return EmailValidationOutcome(False, normalized, mx_reason, "mx")

    return EmailValidationOutcome(True, normalized, "", "valid")
