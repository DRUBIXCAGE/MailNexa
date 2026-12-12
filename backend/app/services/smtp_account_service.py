from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import datetime, timedelta, timezone

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.modules.queue.queue_settings import load_effective_queue_settings
from app.core.crypto import CryptoConfigurationError, SecretDecryptionError, decrypt_secret, encrypt_secret
from app.models.billing_profile import BillingProfile
from app.models.email_job import EmailJob
from app.models.settings import Settings
from app.models.smtp_account import AccountAuditLog, SmtpAccount, SmtpAccountImportBatch
from app.modules.providers import SmtpTransportAdapter, get_provider_preset
from app.schemas.smtp_accounts import VALID_PROVIDERS
from app.services.smtp_service import SmtpConfig, SmtpTestResult

MASKED_PASSWORD = "••••••"


def _validate_sender_email_syntax(raw_email: str) -> str:
    cleaned = (raw_email or "").strip()
    if not cleaned:
        return "Sender email (from_email) is required."
    if "@" not in cleaned:
        return "Email is missing the @ sign."
    try:
        validate_email(cleaned, check_deliverability=False)
    except EmailNotValidError:
        return "Invalid from_email address."
    return ""


def derive_sender_domain(sender_email: str) -> str:
    return sender_email.strip().lower().partition("@")[2]


def resolve_account_host(provider: str, smtp_host: str, aws_region: str | None) -> str:
    clean_host = smtp_host.strip()
    if provider == "amazon_ses" and aws_region and aws_region.strip() and not clean_host:
        return f"email-smtp.{aws_region.strip().lower()}.amazonaws.com"
    preset = get_provider_preset(provider)
    return clean_host or preset.default_host


def record_account_audit(
    db: Session,
    *,
    account: SmtpAccount | None,
    account_label: str | None = None,
    action: str,
    detail: str | None = None,
) -> None:
    label = account_label or (f"{account.name} ({account.sender_email})" if account else "SMTP Account")
    db.add(
        AccountAuditLog(
            account_id=account.id if account else None,
            account_label=label[:255],
            action=action,
            detail=detail,
        )
    )


def get_account_usage(db: Session, account_id: uuid.UUID) -> tuple[int, int]:
    """Return (sent_last_minute, sent_today) for hard cap checks & dashboard display."""
    now = datetime.now(timezone.utc)
    one_min_ago = now - timedelta(seconds=60)
    utc_day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    quota_states = ("SENDING", "ACCEPTED", "REJECTED", "FAILED", "BOUNCED", "UNKNOWN")
    sent_last_min = db.execute(
        select(func.count(EmailJob.id)).where(
            EmailJob.smtp_account_id == account_id,
            EmailJob.state.in_(quota_states),
            EmailJob.started_at.is_not(None),
            EmailJob.started_at >= one_min_ago,
        )
    ).scalar_one()
    sent_today = db.execute(
        select(func.count(EmailJob.id)).where(
            EmailJob.smtp_account_id == account_id,
            EmailJob.state.in_(quota_states),
            EmailJob.started_at.is_not(None),
            EmailJob.started_at >= utc_day_start,
        )
    ).scalar_one()
    return int(sent_last_min), int(sent_today)


def get_account_sendout_stats(db: Session, account_id: uuid.UUID) -> tuple[int, int, int]:
    """Return (sent_total, accepted_total, failed_total) across all recorded email jobs."""
    attempt_states = ("SENDING", "RETRYING", "ACCEPTED", "REJECTED", "FAILED", "BOUNCED", "UNKNOWN")
    sent_total = db.execute(
        select(func.count(EmailJob.id)).where(
            EmailJob.smtp_account_id == account_id,
            EmailJob.state.in_(attempt_states),
        )
    ).scalar_one()
    accepted_total = db.execute(
        select(func.count(EmailJob.id)).where(
            EmailJob.smtp_account_id == account_id,
            EmailJob.state == "ACCEPTED",
        )
    ).scalar_one()
    failed_total = db.execute(
        select(func.count(EmailJob.id)).where(
            EmailJob.smtp_account_id == account_id,
            EmailJob.state.in_(("REJECTED", "FAILED", "BOUNCED")),
        )
    ).scalar_one()
    return int(sent_total), int(accepted_total), int(failed_total)


def load_smtp_config_for_account(db: Session, account: SmtpAccount) -> SmtpConfig:
    app_settings = get_app_settings()
    if not account.smtp_host.strip() or not account.sender_email.strip():
        raise ValueError(f"SMTP account '{account.name}' is missing host or sender email.")
    password = ""
    if account.encrypted_password:
        password = decrypt_secret(account.encrypted_password, app_settings.mailnexa_encryption_key)
    return SmtpConfig(
        host=account.smtp_host.strip(),
        port=account.smtp_port,
        security_mode=account.security_mode,
        username=account.username.strip(),
        password=password,
        sender_name=account.sender_name.strip(),
        sender_email=account.sender_email.strip(),
        timeout_seconds=app_settings.smtp_timeout_seconds,
    )


def create_smtp_account(
    db: Session,
    *,
    name: str,
    provider: str,
    aws_region: str | None,
    smtp_host: str,
    smtp_port: int,
    security_mode: str,
    username: str,
    password: str | None,
    sender_name: str,
    sender_email: str,
    client_key: str = "",
    per_minute_limit: int | None = None,
    daily_limit: int | None = None,
    is_default: bool = False,
    billing_profile_id: uuid.UUID | None = None,
) -> SmtpAccount:
    app_settings = get_app_settings()
    queue_eff = load_effective_queue_settings(db)
    eff_per_min = max(1, per_minute_limit if per_minute_limit is not None else queue_eff.default_per_minute_limit)
    eff_daily = max(1, daily_limit if daily_limit is not None else queue_eff.default_daily_limit)
    resolved_host = resolve_account_host(provider, smtp_host, aws_region)
    if not resolved_host:
        raise ValueError("SMTP host is required (or specify AWS region for Amazon SES).")

    if billing_profile_id is not None:
        bp = db.execute(select(BillingProfile).where(BillingProfile.id == billing_profile_id)).scalar_one_or_none()
        if bp is None:
            raise ValueError("Selected billing profile was not found.")

    enc_pw = ""
    if password:
        enc_pw = encrypt_secret(password, app_settings.mailnexa_encryption_key)

    clean_email = sender_email.strip().lower()
    if is_default:
        for existing in db.execute(select(SmtpAccount).where(SmtpAccount.is_default.is_(True))).scalars():
            existing.is_default = False

    account = SmtpAccount(
        name=name.strip(),
        provider=provider,
        aws_region=aws_region.strip().lower() if aws_region and aws_region.strip() else None,
        smtp_host=resolved_host,
        smtp_port=smtp_port,
        security_mode=security_mode,
        username=username.strip(),
        encrypted_password=enc_pw,
        sender_name=sender_name.strip(),
        sender_email=clean_email,
        sender_domain=derive_sender_domain(clean_email),
        client_key=(client_key or "").strip(),
        per_minute_limit=eff_per_min,
        daily_limit=eff_daily,
        status="ACTIVE",
        is_default=is_default,
        billing_profile_id=billing_profile_id,
    )
    db.add(account)
    db.flush()
    record_account_audit(
        db,
        account=account,
        action="CREATE_ACCOUNT",
        detail=(
            f"Provider={provider}, host={resolved_host}:{smtp_port}, domain={account.sender_domain}, "
            f"client={account.client_key or 'default'}, limits={eff_per_min}/min {eff_daily}/day"
        ),
    )
    db.commit()
    db.refresh(account)
    return account


def update_smtp_account(
    db: Session,
    account: SmtpAccount,
    *,
    name: str,
    provider: str,
    aws_region: str | None,
    smtp_host: str,
    smtp_port: int,
    security_mode: str,
    username: str,
    password: str | None,
    sender_name: str,
    sender_email: str,
    client_key: str = "",
    per_minute_limit: int | None = None,
    daily_limit: int | None = None,
    is_default: bool = False,
    billing_profile_id: uuid.UUID | None = None,
) -> SmtpAccount:
    app_settings = get_app_settings()
    queue_eff = load_effective_queue_settings(db)
    eff_per_min = max(1, per_minute_limit if per_minute_limit is not None else queue_eff.default_per_minute_limit)
    eff_daily = max(1, daily_limit if daily_limit is not None else queue_eff.default_daily_limit)
    resolved_host = resolve_account_host(provider, smtp_host, aws_region)
    if not resolved_host:
        raise ValueError("SMTP host is required (or specify AWS region for Amazon SES).")

    if billing_profile_id is not None:
        bp = db.execute(select(BillingProfile).where(BillingProfile.id == billing_profile_id)).scalar_one_or_none()
        if bp is None:
            raise ValueError("Selected billing profile was not found.")

    clean_email = sender_email.strip().lower()
    if is_default and not account.is_default:
        for existing in db.execute(select(SmtpAccount).where(SmtpAccount.is_default.is_(True))).scalars():
            existing.is_default = False

    account.name = name.strip()
    account.provider = provider
    account.aws_region = aws_region.strip().lower() if aws_region and aws_region.strip() else None
    account.smtp_host = resolved_host
    account.smtp_port = smtp_port
    account.security_mode = security_mode
    account.username = username.strip()
    if password is not None and password != "":
        account.encrypted_password = encrypt_secret(password, app_settings.mailnexa_encryption_key)
    account.sender_name = sender_name.strip()
    account.sender_email = clean_email
    account.sender_domain = derive_sender_domain(clean_email)
    account.client_key = (client_key or "").strip()
    account.per_minute_limit = eff_per_min
    account.daily_limit = eff_daily
    account.is_default = is_default
    account.billing_profile_id = billing_profile_id

    record_account_audit(
        db,
        account=account,
        action="UPDATE_ACCOUNT",
        detail=(
            f"Provider={provider}, host={resolved_host}:{smtp_port}, domain={account.sender_domain}, "
            f"client={account.client_key or 'default'}, limits={eff_per_min}/min {eff_daily}/day"
        ),
    )
    db.commit()
    db.refresh(account)
    return account


def delete_smtp_account(db: Session, account: SmtpAccount) -> None:
    label = f"{account.name} ({account.sender_email})"
    record_account_audit(
        db,
        account=None,
        account_label=label,
        action="DELETE_ACCOUNT",
        detail=f"Deleted account {label}",
    )
    db.delete(account)
    db.commit()


def resume_smtp_account(db: Session, account: SmtpAccount) -> SmtpAccount:
    old_status = account.status
    account.status = "ACTIVE"
    account.paused_reason = None
    account.cooling_until = None
    record_account_audit(
        db,
        account=account,
        action="RESUME_ACCOUNT",
        detail=f"Resumed account from {old_status} to ACTIVE",
    )
    db.commit()
    db.refresh(account)
    return account


def test_smtp_account(
    db: Session,
    account: SmtpAccount,
    *,
    smtp_host: str | None = None,
    smtp_port: int | None = None,
    security_mode: str | None = None,
    username: str | None = None,
    password: str | None = None,
    sender_name: str | None = None,
    sender_email: str | None = None,
) -> tuple[SmtpTestResult, datetime]:
    app_settings = get_app_settings()
    pw = ""
    if password:
        pw = password
    elif account.encrypted_password:
        pw = decrypt_secret(account.encrypted_password, app_settings.mailnexa_encryption_key)

    cfg = SmtpConfig(
        host=(smtp_host if smtp_host is not None else account.smtp_host).strip(),
        port=smtp_port if smtp_port is not None else account.smtp_port,
        security_mode=security_mode if security_mode is not None else account.security_mode,
        username=(username if username is not None else account.username).strip(),
        password=pw,
        sender_name=(sender_name if sender_name is not None else account.sender_name).strip(),
        sender_email=str(sender_email if sender_email is not None else account.sender_email).strip(),
        timeout_seconds=app_settings.smtp_timeout_seconds,
    )
    result = SmtpTransportAdapter().test_connection(cfg)
    tested_at = datetime.now(timezone.utc)
    account.last_test_status = "SUCCESS" if result.success else "FAILED"
    account.last_test_message = result.message
    account.last_tested_at = tested_at
    if result.success and account.status == "PAUSED":
        account.status = "ACTIVE"
        account.paused_reason = None
    record_account_audit(
        db,
        account=account,
        action="TEST_ACCOUNT",
        detail=f"{account.last_test_status}: {result.message[:300]}",
    )
    db.commit()
    db.refresh(account)
    return result, tested_at


def sync_legacy_settings_to_default_account(db: Session, record: Settings) -> SmtpAccount | None:
    """Keep legacy single-SMTP PUT /api/settings/smtp in sync with the default SmtpAccount."""
    if not record.smtp_host.strip() or not record.sender_email.strip():
        return None
    clean_email = record.sender_email.strip().lower()
    existing = db.execute(
        select(SmtpAccount).where(SmtpAccount.is_default.is_(True))
    ).scalar_one_or_none()
    if existing is None:
        existing = db.execute(
            select(SmtpAccount).order_by(SmtpAccount.created_at.asc()).limit(1)
        ).scalar_one_or_none()

    if existing is None:
        existing = SmtpAccount(
            name=record.sender_name.strip() or "Primary SMTP",
            provider="custom_smtp",
            smtp_host=record.smtp_host.strip(),
            smtp_port=record.smtp_port,
            security_mode=record.security_mode,
            username=record.username.strip(),
            encrypted_password=record.encrypted_password,
            sender_name=record.sender_name.strip(),
            sender_email=clean_email,
            sender_domain=derive_sender_domain(clean_email),
            is_default=True,
        )
        db.add(existing)
        db.flush()
    else:
        existing.smtp_host = record.smtp_host.strip()
        existing.smtp_port = record.smtp_port
        existing.security_mode = record.security_mode
        existing.username = record.username.strip()
        if record.encrypted_password:
            existing.encrypted_password = record.encrypted_password
        existing.sender_name = record.sender_name.strip()
        existing.sender_email = clean_email
        existing.sender_domain = derive_sender_domain(clean_email)
        existing.is_default = True
        existing.last_test_status = record.last_test_status
        existing.last_test_message = record.last_test_message
        existing.last_tested_at = record.last_tested_at
    db.commit()
    db.refresh(existing)
    return existing


def acquire_account_send_slot(db: Session, account_id: uuid.UUID) -> tuple[bool, float, str | None]:
    """Enforce hard per_minute_limit and daily_limit caps under row lock.

    Returns (allowed, wait_seconds, block_reason). Never routes around or borrows from another account.
    """
    account = (
        db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id).with_for_update())
        .scalar_one_or_none()
    )
    if account is None:
        return False, 0.0, "MISSING:Assigned SMTP account no longer exists."

    now = datetime.now(timezone.utc)
    if account.status == "PAUSED":
        return False, 0.0, f"PAUSED:{account.paused_reason or 'Account is paused.'}"

    if account.status == "COOLING" and account.cooling_until is not None:
        cool_until = (
            account.cooling_until
            if account.cooling_until.tzinfo is not None
            else account.cooling_until.replace(tzinfo=timezone.utc)
        )
        if now < cool_until:
            wait_s = max(1.0, round((cool_until - now).total_seconds(), 2))
            return False, wait_s, account.paused_reason or "Account cooling down until quota frees."

    sent_last_min, sent_today = get_account_usage(db, account.id)
    if sent_today >= account.daily_limit:
        next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
        wait_s = max(30.0, round((next_midnight - now).total_seconds(), 2))
        account.status = "COOLING"
        account.cooling_until = next_midnight
        account.paused_reason = f"Daily limit reached ({sent_today}/{account.daily_limit}). Resumes next UTC day."
        db.flush()
        return False, wait_s, account.paused_reason

    if sent_last_min >= account.per_minute_limit:
        one_min_ago = now - timedelta(seconds=60)
        oldest_recent = db.execute(
            select(func.min(EmailJob.started_at)).where(
                EmailJob.smtp_account_id == account.id,
                EmailJob.state.in_(("SENDING", "ACCEPTED", "REJECTED", "FAILED", "BOUNCED", "UNKNOWN")),
                EmailJob.started_at.is_not(None),
                EmailJob.started_at >= one_min_ago,
            )
        ).scalar_one_or_none()
        wait_s = 60.0
        if oldest_recent is not None:
            ref = oldest_recent if oldest_recent.tzinfo is not None else oldest_recent.replace(tzinfo=timezone.utc)
            wait_s = max(2.0, round(61.0 - (now - ref).total_seconds(), 2))
        cool_until = now + timedelta(seconds=wait_s)
        account.status = "COOLING"
        account.cooling_until = cool_until
        account.paused_reason = f"Per-minute limit reached ({sent_last_min}/{account.per_minute_limit})."
        db.flush()
        return False, wait_s, account.paused_reason

    if account.status == "COOLING":
        account.status = "ACTIVE"
        account.cooling_until = None
        account.paused_reason = None
        db.flush()

    return True, 0.0, None


def pause_account_on_smtp_error(
    db: Session,
    account_id: uuid.UUID,
    *,
    smtp_code: int | None,
    smtp_response: str | None,
    error_detail: str | None,
) -> tuple[bool, str]:
    """Pause or cool the account on auth, policy, or provider sending-limit responses."""
    combined = f"{smtp_response or ''} {error_detail or ''}".lower()
    is_auth = smtp_code in (530, 535) or "authentication" in combined or "invalid credentials" in combined
    is_policy = smtp_code == 554 or any(
        tok in combined
        for tok in ("policy", "suspended", "blocked", "account disabled", "sender rejected", "unauthorized")
    )
    is_provider_limit = smtp_code in (421, 452) or any(
        tok in combined
        for tok in ("daily user sending limit", "too many messages", "rate limit", "quota exceeded", "throttl")
    )
    if not (is_auth or is_policy or is_provider_limit):
        return False, ""

    account = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id).with_for_update()).scalar_one_or_none()
    if account is None:
        return False, ""

    reason = (smtp_response or error_detail or f"SMTP {smtp_code}").strip()[:500]
    if is_provider_limit and not (is_auth or is_policy):
        account.status = "COOLING"
        account.cooling_until = datetime.now(timezone.utc) + timedelta(minutes=15)
        account.paused_reason = f"Provider limit response: {reason}"
        record_account_audit(db, account=account, action="COOL_ACCOUNT", detail=account.paused_reason)
        return True, "COOLING"

    account.status = "PAUSED"
    account.cooling_until = None
    account.paused_reason = f"Paused on SMTP auth/policy error: {reason}"
    record_account_audit(db, account=account, action="AUTO_PAUSE_ACCOUNT", detail=account.paused_reason)
    return True, "PAUSED"


def _norm_tls(raw: str) -> str:
    val = (raw or "STARTTLS").strip().upper().replace("-", "_").replace("/", "_")
    if val in ("STARTTLS", "TLS", "1", "TRUE", "YES"):
        return "STARTTLS"
    if val in ("SSL", "SSL_TLS", "SMTPS", "465"):
        return "SSL_TLS"
    if val in ("NONE", "PLAIN", "FALSE", "NO", "0", ""):
        return "NONE"
    return "INVALID"


def import_smtp_accounts_from_csv(
    db: Session,
    *,
    filename: str,
    content: bytes,
) -> tuple[SmtpAccountImportBatch, list[SmtpAccount]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("Uploaded SMTP CSV file has no header row.")

    headers = [h.strip() for h in reader.fieldnames if h is not None]
    app_settings = get_app_settings()

    created_accounts: list[SmtpAccount] = []
    rejected_rows: list[dict] = []

    for row_num, raw_row in enumerate(reader, start=1):
        norm_row = {
            (re.sub(r"[^a-z0-9]+", "_", k.strip().lower()).strip("_") if k else ""): (
                v.strip() if v is not None else ""
            )
            for k, v in raw_row.items()
        }
        raw_clean = {str(k.strip()): (v or "") for k, v in raw_row.items() if k is not None}
        errs: list[dict[str, str]] = []

        provider = (norm_row.get("provider") or "custom_smtp").lower()
        aws_region = norm_row.get("aws_region") or norm_row.get("region") or ""
        host = norm_row.get("host") or norm_row.get("smtp_host") or ""
        port_raw = norm_row.get("port") or norm_row.get("smtp_port") or ""
        tls_raw = norm_row.get("tls") or norm_row.get("security_mode") or "STARTTLS"
        username = norm_row.get("username") or norm_row.get("user") or ""
        password = norm_row.get("password") or norm_row.get("pass") or norm_row.get("api_key") or ""
        from_email = norm_row.get("from_email") or norm_row.get("sender_email") or ""
        name = norm_row.get("name") or norm_row.get("account_name") or norm_row.get("from_name") or from_email
        from_name = norm_row.get("from_name") or norm_row.get("sender_name") or name
        client_key = norm_row.get("client_key") or norm_row.get("client") or norm_row.get("store") or ""
        daily_raw = (
            norm_row.get("daily_limit")
            or norm_row.get("per_day_limit")
            or norm_row.get("max_limit")
            or norm_row.get("daily_max")
            or str(app_settings.default_daily_limit)
        )
        per_min_raw = (
            norm_row.get("per_minute_limit")
            or norm_row.get("rpm")
            or norm_row.get("minute_limit")
            or str(app_settings.default_per_minute_limit)
        )

        if not name:
            errs.append({"field": "name", "message": "Account name is required."})
        if provider == "shopify":
            errs.append({"field": "provider", "message": "Shopify is an order source, not an email provider."})
        elif provider not in VALID_PROVIDERS:
            errs.append({"field": "provider", "message": f"Unsupported provider '{provider}'."})

        preset = get_provider_preset(provider if provider in VALID_PROVIDERS else "custom_smtp")
        resolved_host = resolve_account_host(provider, host, aws_region)
        if not resolved_host:
            errs.append({"field": "host", "message": "SMTP host is required (or aws_region for Amazon SES)."})

        port_val = preset.default_port
        if port_raw:
            try:
                port_val = int(port_raw)
                if port_val < 1 or port_val > 65535:
                    errs.append({"field": "port", "message": "Port must be between 1 and 65535."})
            except ValueError:
                errs.append({"field": "port", "message": f"Invalid port '{port_raw}'."})

        sec_mode = _norm_tls(tls_raw)
        if sec_mode == "INVALID":
            errs.append({"field": "tls", "message": f"Unsupported TLS mode '{tls_raw}' (use STARTTLS, SSL_TLS, or NONE)."})

        email_err = _validate_sender_email_syntax(from_email)
        clean_email = ""
        if email_err:
            errs.append({"field": "from_email", "message": email_err})
        else:
            try:
                clean_email = validate_email(from_email, check_deliverability=False).normalized.lower()
            except EmailNotValidError:
                errs.append({"field": "from_email", "message": "Invalid from_email address."})

        try:
            daily_val = int(daily_raw)
            if daily_val < 1:
                raise ValueError()
        except ValueError:
            daily_val = app_settings.default_daily_limit
            errs.append({"field": "daily_limit", "message": f"daily_limit must be a positive integer (got '{daily_raw}')."})

        try:
            per_min_val = int(per_min_raw)
            if per_min_val < 1:
                raise ValueError()
        except ValueError:
            per_min_val = app_settings.default_per_minute_limit
            errs.append({"field": "per_minute_limit", "message": f"per_minute_limit must be a positive integer (got '{per_min_raw}')."})

        if errs:
            rejected_rows.append({"row_number": row_num, "raw_json": raw_clean, "errors_json": errs})
            continue

        # Optional per-row business details & TFN (creates & connects a BillingProfile if any provided)
        bp_name = norm_row.get("business_name") or norm_row.get("company_name") or norm_row.get("company") or ""
        bp_email = norm_row.get("business_email") or norm_row.get("billing_email") or ""
        bp_phone = (
            norm_row.get("tfn")
            or norm_row.get("toll_free")
            or norm_row.get("toll_free_number")
            or norm_row.get("business_phone")
            or norm_row.get("phone")
            or norm_row.get("support_phone")
            or ""
        )
        bp_addr = norm_row.get("business_address") or norm_row.get("company_address") or norm_row.get("address") or ""
        bp_tax_id = (
            norm_row.get("tax_id")
            or norm_row.get("business_ein")
            or norm_row.get("ein")
            or norm_row.get("business_tax_id")
            or norm_row.get("federal_ein")
            or ""
        )
        bp_method = norm_row.get("payment_method") or ""
        bp_bank = norm_row.get("bank_name") or ""
        bp_acct = norm_row.get("bank_account_number") or norm_row.get("bank_account") or ""
        bp_route = norm_row.get("routing_number") or norm_row.get("bank_routing") or ""
        bp_swift = norm_row.get("swift_code") or ""
        bp_link = norm_row.get("payment_link") or norm_row.get("payment_url") or ""
        bp_instr = norm_row.get("payment_instructions") or ""
        bp_tax_lbl = norm_row.get("default_tax_label") or norm_row.get("tax_label") or ""
        bp_label = norm_row.get("billing_profile_name") or norm_row.get("profile_name") or ""

        has_business_details = any(
            [bp_label, bp_name, bp_email, bp_phone, bp_addr, bp_tax_id, bp_method, bp_bank, bp_acct, bp_route, bp_swift, bp_link, bp_instr, bp_tax_lbl]
        )
        linked_bp_id: uuid.UUID | None = None
        if has_business_details:
            bp = BillingProfile(
                profile_name=(bp_label or bp_name or bp_phone or f"{name} Billing")[:120],
                business_name=bp_name,
                business_email=bp_email.lower() if bp_email else "",
                business_phone=bp_phone,
                business_address=bp_addr,
                tax_id=bp_tax_id,
                payment_method=bp_method,
                bank_name=bp_bank,
                bank_account_number=bp_acct,
                routing_number=bp_route,
                swift_code=bp_swift,
                payment_link=bp_link,
                payment_instructions=bp_instr,
                default_tax_label=bp_tax_lbl,
                is_default=False,
            )
            db.add(bp)
            db.flush()
            linked_bp_id = bp.id

        enc_pw = encrypt_secret(password, app_settings.mailnexa_encryption_key) if password else ""
        acct = SmtpAccount(
            name=name,
            provider=provider,
            aws_region=aws_region.lower() or None,
            smtp_host=resolved_host,
            smtp_port=port_val,
            security_mode=sec_mode,
            username=username or preset.default_username,
            encrypted_password=enc_pw,
            sender_name=from_name,
            sender_email=clean_email,
            sender_domain=derive_sender_domain(clean_email),
            client_key=client_key,
            per_minute_limit=per_min_val,
            daily_limit=daily_val,
            status="ACTIVE",
            is_default=False,
            billing_profile_id=linked_bp_id,
        )
        db.add(acct)
        db.flush()
        record_account_audit(
            db,
            account=acct,
            action="CSV_IMPORT_ACCOUNT",
            detail=(
                f"Imported via CSV '{filename}' ({provider}, {acct.sender_domain}, "
                f"client={client_key or 'default'}, limits={per_min_val}/min {daily_val}/day)"
            ),
        )
        created_accounts.append(acct)

    batch = SmtpAccountImportBatch(
        filename=filename or "smtp_accounts.csv",
        headers_json=headers,
        imported_count=len(created_accounts),
        rejected_count=len(rejected_rows),
        rejected_rows_json=rejected_rows,
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)
    for acct in created_accounts:
        db.refresh(acct)
    return batch, created_accounts
