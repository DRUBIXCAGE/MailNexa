from __future__ import annotations

import logging
import random
import secrets
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.config import get_app_settings
from app.core.crypto import CryptoConfigurationError, SecretDecryptionError
from app.core.database import SessionLocal
from app.core.tenancy import set_owner_scope
from app.models.deliverability import BounceMailbox
from app.models.email_job import EmailJob
from app.models.import_batch import ImportBatch
from app.models.reliability import DeadLetter, JobIdempotency, Outbox
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.models.templates import InvoiceTemplate, TemplateFont, TemplateVersion
from app.modules.queue.concurrency import (
    acquire_render_slot,
    record_account_failure,
    record_account_success,
    select_account_from_pool,
)
from app.modules.queue.outbox import dispatch_pending_outbox, enqueue_outbox_event
from app.modules.queue.queue_settings import compute_backoff, load_effective_queue_settings, queue_hold
from app.modules.queue.rate_limiter import acquire_send_tokens
from app.modules.queue.suppression import add_suppression, is_suppressed
from app.modules.templates.html_engine import (
    TemplateRenderError,
    render_pdf_first_page_png,
    resolve_business_profile,
)
from app.modules.templates.renderer import render_invoice_pdf_to_temp_for_order, resolve_render_target
from app.services.credit_service import OUT_OF_CREDITS, contact_hint, credit_status
from app.services.email_autocorrect import suggest_email_correction
from app.services.email_validation import validate_recipient_email
from app.services.invoice_pdf_service import cleanup_job_temp_dir, sweep_stale_temp_invoices
from app.services.order_service import rebind_order_email, record_order_audit
from app.services.send_service import load_smtp_config
from app.services.smtp_account_service import (
    load_smtp_config_for_account,
    pause_account_on_smtp_error,
)
from app.services.smtp_service import build_invoice_email_message, send_email_via_smtp

PERMANENT_REJECT_CODES = {550, 551, 553, 554}

logger = logging.getLogger(__name__)


def claim_job_idempotency(db: Session, job_id: uuid.UUID, purpose: str) -> bool:
    """Return True if this (job_id, purpose) is claimed for the first time, False if replayed."""
    try:
        with db.begin_nested():
            db.add(JobIdempotency(job_id=job_id, purpose=purpose))
            db.flush()
        return True
    except IntegrityError:
        return False


def compute_backoff_seconds(attempt_number: int) -> float:
    base = min(300.0, 15.0 * (2 ** max(0, attempt_number - 1)))
    jitter = random.uniform(1.0, 10.0)
    return round(base + jitter, 2)


def is_permanent_smtp_error(smtp_code: int | None, state: str, error_detail: str | None) -> bool:
    if smtp_code is not None and 500 <= smtp_code < 600:
        return True
    if state == "REJECTED" and smtp_code is None:
        return True
    low = (error_detail or "").lower()
    if any(
        tok in low
        for tok in (
            "user unknown",
            "no such user",
            "invalid address",
            "550 ",
            "553 ",
            "tls is required",
            "smtp_require_tls",
            "starttls/ssl",
        )
    ):
        return True
    return False


def _upsert_dead_letter(db: Session, job: EmailJob, error_text: str) -> None:
    existing = db.execute(select(DeadLetter).where(DeadLetter.job_id == job.id)).scalar_one_or_none()
    if existing is None:
        db.add(
            DeadLetter(
                job_id=job.id,
                last_error=error_text[:2000],
                attempts=job.attempt_count,
                resolution=None,
                resolved_at=None,
            )
        )
    else:
        existing.last_error = error_text[:2000]
        existing.attempts = job.attempt_count
        existing.resolution = None
        existing.resolved_at = None


def _get_active_template_version(db: Session) -> TemplateVersion | None:
    tpl = db.execute(
        select(InvoiceTemplate).where(InvoiceTemplate.is_active.is_(True))
    ).scalar_one_or_none()
    if tpl is None or tpl.active_version_id is None:
        return None
    return (
        db.execute(
            select(TemplateVersion)
            .options(joinedload(TemplateVersion.field_mappings))
            .where(TemplateVersion.id == tpl.active_version_id)
        )
        .unique()
        .scalar_one_or_none()
    )


def _defer_job(
    db: Session,
    job: EmailJob,
    purpose: str,
    retry_dt: datetime,
    reason: str | None,
) -> None:
    """Hand the job back untouched: release its idempotency claim and re-arm the SAME outbox row
    (status pending, available_at=retry_dt) without consuming an attempt."""
    db.execute(
        delete(JobIdempotency).where(
            JobIdempotency.job_id == job.id,
            JobIdempotency.purpose == purpose,
        )
    )
    outbox_row = db.execute(
        select(Outbox).where(
            Outbox.aggregate == "email_job",
            Outbox.aggregate_id == str(job.id),
            Outbox.idempotency_key == purpose,
        )
    ).scalar_one_or_none()
    if outbox_row is not None:
        outbox_row.status = "pending"
        outbox_row.dispatched_at = None
        outbox_row.available_at = retry_dt
    else:
        enqueue_outbox_event(
            db,
            aggregate="email_job",
            aggregate_id=str(job.id),
            event_type="send_invoice",
            idempotency_key=purpose,
            payload={"job_id": str(job.id), "purpose": purpose},
            available_at=retry_dt,
        )
    job.state = "QUEUED"
    job.next_attempt_at = retry_dt
    job.error_detail = reason
    job.lease_owner = None
    job.lease_until = None
    if job.invoice is not None:
        job.invoice.send_status = "QUEUED"


def execute_email_job(
    job_id: uuid.UUID,
    *,
    purpose: str = "send_attempt_1",
    worker_id: str | None = None,
    session_factory=None,
) -> dict:
    """Execute one email job safely with idempotency, suppression, rate limiting, leases, and retries."""
    app_settings = get_app_settings()
    base_temp_dir = app_settings.temp_invoice_path
    resolved_worker = worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
    make_session = session_factory or SessionLocal
    job_dir: Path | None = None

    with make_session() as db:
        # 1. Idempotency claim: lock ONLY the base EmailJob row (no LEFT OUTER JOINs for PostgreSQL safety)
        job = db.execute(
            select(EmailJob).where(EmailJob.id == job_id).with_for_update(of=EmailJob)
        ).scalar_one_or_none()
        if job is None:
            return {"status": "missing"}
        # From here on this session only sees the job owner's SMTP accounts, templates and settings.
        set_owner_scope(db, job.owner_id)

        if job.state in ("ACCEPTED", "SUPPRESSED", "CANCELLED", "UNKNOWN", "INVALID"):
            return {"status": "terminal_skip", "state": job.state}

        if not claim_job_idempotency(db, job.id, purpose):
            return {"status": "duplicate_skipped", "purpose": purpose}

        # Load related rows separately (no outer-join lock)
        if job.order_id is not None:
            from app.models.order import Order

            db.execute(
                select(Order)
                .options(selectinload(Order.customer), selectinload(Order.items))
                .where(Order.id == job.order_id)
            ).scalar_one_or_none()
        _ = job.invoice
        _ = job.batch

        # 1b. Queue paused / outside sending hours: put the job back untouched (no attempt used).
        queue_eff = load_effective_queue_settings(db)
        held, resume_at, hold_reason = queue_hold(db, eff=queue_eff)
        if held:
            retry_dt = resume_at or (datetime.now(timezone.utc) + timedelta(seconds=60))
            _defer_job(db, job, purpose, retry_dt, hold_reason)
            db.commit()
            logger.info("queue_hold_deferred job_id=%s until=%s reason=%s", job.id, retry_dt.isoformat(), hold_reason)
            return {"status": "held", "available_at": retry_dt.isoformat(), "reason": hold_reason}

        # 1b'. Prepaid credits: with no credits left, the owner's mail waits (no attempt used)
        # until the superadmin tops up, which releases it right away.
        if not job.is_test_email:
            credits = credit_status(db, job.owner_id)
            if not credits.unlimited and credits.balance <= 0:
                retry_dt = datetime.now(timezone.utc) + timedelta(minutes=10)
                _defer_job(db, job, purpose, retry_dt, f"{OUT_OF_CREDITS}: {contact_hint(db)}")
                db.commit()
                logger.info("credits_hold job_id=%s owner_id=%s", job.id, job.owner_id)
                return {"status": "held", "available_at": retry_dt.isoformat(), "reason": OUT_OF_CREDITS}

        # 1c. Fix obvious recipient typos (".con" -> ".com", "gmial.com" -> "gmail.com") before checks
        if queue_eff.auto_fix_emails and job.order is not None and not job.is_test_email:
            fix = suggest_email_correction(job.recipient)
            if fix is not None:
                fixed_verdict = validate_recipient_email(fix.corrected)
                if fixed_verdict.valid and fixed_verdict.normalized_email != job.recipient.strip().lower():
                    old_recipient = job.recipient
                    rebind_order_email(
                        db,
                        job.order,
                        fixed_verdict.normalized_email,
                        reason=f"Auto-corrected before sending ({fix.reason})",
                    )
                    job.recipient = fixed_verdict.normalized_email
                    db.flush()
                    logger.info(
                        "recipient_autocorrected job_id=%s from=%s to=%s reason=%s",
                        job.id, old_recipient, job.recipient, fix.reason,
                    )

        # 2. Automatic suppression check
        sup = is_suppressed(db, job.recipient)
        if sup is not None:
            now = datetime.now(timezone.utc)
            job.state = "SUPPRESSED"
            job.error_detail = f"Suppressed ({sup.reason}): {sup.detail or 'Recipient on suppression list.'}"
            job.completed_at = now
            job.lease_owner = None
            job.lease_until = None
            if job.invoice is not None:
                job.invoice.send_status = "SUPPRESSED"
            if job.order is not None:
                job.order.status = "SUPPRESSED"
            db.commit()
            return {"status": "suppressed"}

        # 2b. Pre-send email hygiene check (B4: RFC syntax + MX + disposable/role blocklist)
        validation = validate_recipient_email(job.recipient)
        if not validation.valid:
            now = datetime.now(timezone.utc)
            job.state = "INVALID"
            job.error_detail = f"Invalid recipient ({validation.category}): {validation.reason}"
            job.completed_at = now
            job.lease_owner = None
            job.lease_until = None
            if job.invoice is not None:
                job.invoice.send_status = "INVALID"
            if job.order is not None:
                job.order.status = "INVALID"
            db.commit()
            logger.info("recipient_validation_blocked job_id=%s recipient=%s reason=%s", job.id, job.recipient, validation.reason)
            return {"status": "invalid", "error": validation.reason}

        # 3. Client/domain sending pool + token-bucket + pacing + circuit breaker (A1-A6)
        preferred_acct_id = job.smtp_account_id or (job.order.smtp_account_id if job.order else None)
        assigned_account: SmtpAccount | None = None
        preferred_acct: SmtpAccount | None = None
        pool_domain = (job.sending_domain or (job.order.sending_domain if job.order else "") or "").strip().lower()
        pool_client_key = (job.client_key or (job.order.client_key if job.order else "") or "").strip()

        if preferred_acct_id is not None:
            preferred_acct = db.execute(
                select(SmtpAccount).where(SmtpAccount.id == preferred_acct_id)
            ).scalar_one_or_none()
            if preferred_acct is None:
                job.state = "FAILED"
                job.error_detail = "Assigned SMTP account no longer exists. Cannot rotate to another account."
                job.completed_at = datetime.now(timezone.utc)
                if job.invoice is not None:
                    job.invoice.send_status = "FAILED"
                if job.order is not None:
                    job.order.status = "FAILED"
                _upsert_dead_letter(db, job, job.error_detail)
                db.commit()
                return {"status": "failed", "error": job.error_detail}

            # Verify strict sender domain alignment with import batch's assigned account
            cross_domain_ok = bool(job.batch is not None and job.batch.allow_cross_domain) or bool(
                job.order is not None and job.order.cross_domain_rerouted
            )
            if job.order and job.order.import_batch_id is not None and not cross_domain_ok:
                imp_batch = db.execute(
                    select(ImportBatch).where(ImportBatch.id == job.order.import_batch_id)
                ).scalar_one_or_none()
                if imp_batch and imp_batch.smtp_account_id:
                    batch_acct = db.execute(
                        select(SmtpAccount).where(SmtpAccount.id == imp_batch.smtp_account_id)
                    ).scalar_one_or_none()
                    if batch_acct and batch_acct.sender_domain != preferred_acct.sender_domain:
                        job.state = "FAILED"
                        job.error_detail = (
                            f"Blocked: SMTP sender domain '{preferred_acct.sender_domain}' does not match "
                            f"import batch domain '{batch_acct.sender_domain}'."
                        )
                        job.completed_at = datetime.now(timezone.utc)
                        if job.invoice is not None:
                            job.invoice.send_status = "FAILED"
                        if job.order is not None:
                            job.order.status = "FAILED"
                        _upsert_dead_letter(db, job, job.error_detail)
                        db.commit()
                        return {"status": "domain_mismatch", "error": job.error_detail}

            if not pool_domain:
                pool_domain = (
                    (preferred_acct.sender_domain or "").strip().lower()
                    or (preferred_acct.sender_email.split("@", 1)[1].strip().lower() if "@" in preferred_acct.sender_email else "")
                )
            if not pool_client_key:
                pool_client_key = (preferred_acct.client_key or "").strip()

        if pool_domain or preferred_acct_id is not None:
            if not pool_domain:
                job.state = "FAILED"
                job.error_detail = "Sending domain is missing for pool selection."
                job.completed_at = datetime.now(timezone.utc)
                if job.invoice is not None:
                    job.invoice.send_status = "FAILED"
                if job.order is not None:
                    job.order.status = "FAILED"
                _upsert_dead_letter(db, job, job.error_detail)
                db.commit()
                return {"status": "failed", "error": job.error_detail}

            selected_acct, retry_at_utc, defer_reason = select_account_from_pool(
                db,
                sending_domain=pool_domain,
                client_key=pool_client_key,
                preferred_account_id=preferred_acct_id,
                now_utc=datetime.now(timezone.utc),
                pace_ms=queue_eff.pace_ms,
            )
            if selected_acct is None:
                retry_dt = retry_at_utc or (datetime.now(timezone.utc) + timedelta(seconds=60))
                # A3 work-conserving deferral: same outbox row, available_at = earliest pool window reset,
                # no attempt_count increment, so other clients' jobs keep flowing meanwhile.
                _defer_job(db, job, purpose, retry_dt, defer_reason)
                if (
                    preferred_acct is not None
                    and preferred_acct.status == "ACTIVE"
                    and defer_reason
                    and ("limit reached" in defer_reason.lower() or "cooling" in defer_reason.lower())
                ):
                    preferred_acct.status = "COOLING"
                    preferred_acct.cooling_until = retry_dt
                    preferred_acct.paused_reason = defer_reason
                db.commit()
                logger.info(
                    "pool_deferred job_id=%s domain=%s available_at=%s reason=%s",
                    job.id,
                    pool_domain,
                    retry_dt.isoformat(),
                    defer_reason,
                )
                return {
                    "status": "deferred",
                    "available_at": retry_dt.isoformat(),
                    "reason": defer_reason,
                }

            # Double-check hard domain guardrail before accepting pool choice
            selected_domain = (
                (selected_acct.sender_domain or "").strip().lower()
                or (selected_acct.sender_email.split("@", 1)[1].strip().lower() if "@" in selected_acct.sender_email else "")
            )
            if selected_domain != pool_domain:
                job.state = "FAILED"
                job.error_detail = (
                    f"Hard guardrail blocked cross-domain send: account domain '{selected_domain}' != job domain '{pool_domain}'."
                )
                job.completed_at = datetime.now(timezone.utc)
                if job.invoice is not None:
                    job.invoice.send_status = "FAILED"
                if job.order is not None:
                    job.order.status = "FAILED"
                _upsert_dead_letter(db, job, job.error_detail)
                db.commit()
                return {"status": "domain_mismatch", "error": job.error_detail}

            assigned_account = selected_acct
            job.smtp_account_id = assigned_account.id
            job.sending_domain = pool_domain
            if pool_client_key:
                job.client_key = pool_client_key

        account_id = assigned_account.id if assigned_account is not None else None

        # 3b. Recipient-domain & connection rate limits
        allowed, wait_seconds = acquire_send_tokens(db, job.recipient)
        if not allowed:
            next_time = datetime.now(timezone.utc) + timedelta(seconds=wait_seconds)
            pace_purpose = f"{purpose}_paced_{uuid.uuid4().hex[:6]}"
            job.state = "QUEUED"
            job.next_attempt_at = next_time
            enqueue_outbox_event(
                db,
                aggregate="email_job",
                aggregate_id=str(job.id),
                event_type="send_invoice",
                idempotency_key=pace_purpose,
                payload={
                    "job_id": str(job.id),
                    "purpose": pace_purpose,
                    "dispatch_after": next_time.isoformat(),
                },
                available_at=next_time,
            )
            db.commit()
            return {"status": "throttled", "countdown": wait_seconds}

        # 4. Acquire worker lease
        now = datetime.now(timezone.utc)
        job.state = "SENDING"
        job.attempt_count += 1
        job.started_at = now
        job.next_attempt_at = None
        job.lease_owner = resolved_worker
        job.lease_until = now + timedelta(seconds=app_settings.worker_lease_seconds)
        if not job.envelope_token:
            job.envelope_token = f"mn-{uuid.uuid4().hex[:16]}"
        if not job.unsubscribe_token:
            job.unsubscribe_token = secrets.token_urlsafe(24)
        if job.invoice is not None:
            job.invoice.send_status = "SENDING"
        db.commit()

        try:
            cfg = (
                load_smtp_config_for_account(db, assigned_account)
                if assigned_account is not None
                else load_smtp_config(db)
            )
            if job.order is None or job.invoice is None:
                raise RuntimeError("Email job is missing order or invoice reference.")

            # Render PDF using identical active-vs-recorded resolution path as preview
            settings_row = db.execute(select(Settings)).scalar_one_or_none()
            default_output = (
                settings_row.default_invoice_output
                if settings_row and settings_row.default_invoice_output
                else app_settings.invoice_output
            )
            batch_output_override = job.batch.invoice_output_override if job.batch else None
            batch_use_active = job.batch.use_active_template if job.batch else None
            custom_fonts = {
                f.family_key: Path(f.storage_path)
                for f in db.execute(select(TemplateFont)).scalars()
                if Path(f.storage_path).exists()
            }
            target = resolve_render_target(
                db,
                job.invoice,
                use_active_template=batch_use_active,
                output_format_override=batch_output_override,
            )
            biz_profile = resolve_business_profile(db, order=job.order, settings_row=settings_row)
            with acquire_render_slot():
                job_dir, pdf_path, pdf_bytes, tpl_ver_id, resolved_output = render_invoice_pdf_to_temp_for_order(
                    job.order,
                    job.invoice,
                    version=target.version,
                    sender_name=cfg.sender_name,
                    sender_email=cfg.sender_email,
                    base_temp_dir=base_temp_dir,
                    job_id=str(job.id),
                    business_profile=biz_profile,
                    output_format_override=target.output_format,
                    default_output_format=default_output,
                    custom_fonts=custom_fonts,
                )
                inline_png = None
                if settings_row and settings_row.embed_invoice_image:
                    inline_png = render_pdf_first_page_png(pdf_bytes, dpi=150)
            job.template_version_id = uuid.UUID(tpl_ver_id) if tpl_ver_id else None
            job.template_label = target.template_label
            job.output_format = resolved_output
            job.invoice.template_version_id = uuid.UUID(tpl_ver_id) if tpl_ver_id else None
            job.invoice.output_format = resolved_output
            job.invoice.generation_status = "GENERATED"
            record_order_audit(
                db,
                order_id=job.order.id,
                action="INVOICE_RENDERED_FOR_SEND",
                field_name="template_and_format",
                old_value=f"{target.recorded_template_label} [{target.recorded_output_format}]",
                new_value=f"{target.template_label} [{resolved_output}]",
                reason="Used active template & format" if target.uses_active_template else "Used order recorded template & format",
            )

            envelope_from: str | None = None
            bounce_cfg = db.execute(select(BounceMailbox)).scalar_one_or_none()
            if bounce_cfg and bounce_cfg.use_verp and "@" in bounce_cfg.email_address:
                local, _, dom = bounce_cfg.email_address.strip().partition("@")
                if local and dom:
                    envelope_from = f"{local}+{job.envelope_token}@{dom}"

            msg, message_id = build_invoice_email_message(
                order=job.order,
                invoice=job.invoice,
                sender_name=cfg.sender_name,
                sender_email=cfg.sender_email,
                pdf_path=pdf_path,
                envelope_token=job.envelope_token,
                unsubscribe_token=job.unsubscribe_token,
                custom_subject=(
                    job.batch.custom_subject
                    if job.batch is not None and job.batch.custom_subject
                    else (settings_row.custom_email_subject if settings_row else None)
                ),
                custom_html=settings_row.custom_email_html if settings_row else None,
                inline_image_png=inline_png,
                business_profile=biz_profile,
            )

            # Mark SMTP hand-off boundary & extend lease before network send
            handoff_time = datetime.now(timezone.utc)
            job.smtp_handoff_started_at = handoff_time
            job.lease_until = handoff_time + timedelta(seconds=app_settings.worker_lease_seconds)
            db.commit()

            result = send_email_via_smtp(cfg, msg, message_id, envelope_from=envelope_from)
            done_at = datetime.now(timezone.utc)
            acct_domain_log = (
                (assigned_account.sender_domain or "").strip().lower()
                if assigned_account is not None
                else (cfg.sender_email.split("@", 1)[1].strip().lower() if "@" in cfg.sender_email else "")
            )
            logger.info(
                "smtp_result job_id=%s account_id=%s account_domain=%s job_domain=%s order=%s recipient=%s state=%s smtp_code=%s smtp_response=%s",
                job.id,
                account_id,
                acct_domain_log,
                job.sending_domain or acct_domain_log,
                job.order.order_number if job.order else None,
                job.recipient,
                result.state,
                result.smtp_code,
                result.smtp_response,
            )

            job.smtp_code = result.smtp_code
            job.smtp_response = result.smtp_response
            job.message_id = result.message_id
            job.error_detail = result.error_detail
            job.lease_owner = None
            job.lease_until = None

            if result.state == "ACCEPTED":
                job.state = "ACCEPTED"
                job.completed_at = done_at
                job.invoice.send_status = "ACCEPTED"
                job.invoice.last_sent_at = done_at
                job.order.status = "SENT"
                if account_id is not None:
                    record_account_success(db, account_id)
                db.commit()
                return {"status": "accepted"}

            if account_id is not None:
                cb_tripped, _ = record_account_failure(
                    db,
                    account_id,
                    reason=result.error_detail or result.smtp_response or f"SMTP {result.smtp_code}",
                )
                paused, pause_mode = pause_account_on_smtp_error(
                    db,
                    account_id,
                    smtp_code=result.smtp_code,
                    smtp_response=result.smtp_response,
                    error_detail=result.error_detail,
                )
                if paused:
                    job.error_detail = (
                        f"{result.error_detail or result.smtp_response or 'SMTP error'} "
                        f"(Account set to {pause_mode})"
                    )
                elif cb_tripped:
                    job.error_detail = (
                        f"{result.error_detail or result.smtp_response or 'SMTP error'} "
                        f"(Circuit breaker opened)"
                    )

            permanent = is_permanent_smtp_error(result.smtp_code, result.state, result.error_detail)
            if permanent:
                job.state = "REJECTED" if result.state == "REJECTED" else "FAILED"
                job.completed_at = done_at
                job.invoice.send_status = job.state
                job.order.status = "FAILED"
                _upsert_dead_letter(db, job, result.error_detail or result.smtp_response or "Permanent SMTP rejection")
                if result.smtp_code in PERMANENT_REJECT_CODES:
                    add_suppression(
                        db,
                        address=job.recipient,
                        reason="hard_bounce",
                        actor="system",
                        detail=f"Auto-suppressed on permanent SMTP {result.smtp_code}: {result.smtp_response or ''}",
                    )
                db.commit()
                return {"status": "dead_letter", "state": job.state}

            # Transient error -> retry with exponential backoff + jitter if attempts remain
            return _handle_transient_failure(
                db,
                job,
                result.error_detail or result.smtp_response or "Transient SMTP error",
            )

        except (TemplateRenderError, CryptoConfigurationError, SecretDecryptionError) as exc:
            # Rendering and configuration errors must fail immediately without fallback or blind retries
            job.state = "FAILED"
            job.error_detail = str(exc)
            job.completed_at = datetime.now(timezone.utc)
            job.lease_owner = None
            job.lease_until = None
            if job.invoice is not None:
                job.invoice.send_status = "FAILED"
                if isinstance(exc, TemplateRenderError):
                    job.invoice.generation_status = "FAILED"
            if job.order is not None:
                job.order.status = "FAILED"
                if isinstance(exc, TemplateRenderError):
                    record_order_audit(
                        db,
                        order_id=job.order.id,
                        action="INVOICE_RENDER_FAILED",
                        field_name="template_and_format",
                        old_value=None,
                        new_value="FAILED",
                        reason=str(exc),
                    )
            _upsert_dead_letter(db, job, str(exc))
            db.commit()
            return {"status": "dead_letter", "error": str(exc)}
        except Exception as exc:
            return _handle_transient_failure(db, job, str(exc))
        finally:
            cleanup_job_temp_dir(job_dir)


def _handle_transient_failure(db: Session, job: EmailJob, error_text: str) -> dict:
    now = datetime.now(timezone.utc)
    job.error_detail = error_text
    job.lease_owner = None
    job.lease_until = None
    job.smtp_handoff_started_at = None

    if job.attempt_count < job.max_attempts:
        delay = compute_backoff(job.attempt_count, load_effective_queue_settings(db), random.uniform(1.0, 10.0))
        next_at = now + timedelta(seconds=delay)
        next_purpose = f"send_attempt_{job.attempt_count + 1}_{uuid.uuid4().hex[:6]}"
        job.state = "RETRYING"
        job.next_attempt_at = next_at
        if job.invoice is not None:
            job.invoice.send_status = "RETRYING"
        enqueue_outbox_event(
            db,
            aggregate="email_job",
            aggregate_id=str(job.id),
            event_type="send_invoice",
            idempotency_key=next_purpose,
            payload={
                "job_id": str(job.id),
                "purpose": next_purpose,
                "dispatch_after": next_at.isoformat(),
            },
            available_at=next_at,
        )
        db.commit()
        return {"status": "retrying", "countdown": delay, "attempt": job.attempt_count}

    job.state = "FAILED"
    job.completed_at = now
    if job.invoice is not None:
        job.invoice.send_status = "FAILED"
    if job.order is not None:
        job.order.status = "FAILED"
    _upsert_dead_letter(db, job, error_text)
    db.commit()
    return {"status": "dead_letter", "attempt": job.attempt_count}


def sweep_expired_leases(db: Session) -> dict:
    """Detect crashed workers whose lease expired.

    - If SMTP hand-off had started: mark UNKNOWN and NEVER auto-resend.
    - If SMTP hand-off had NOT started: safely re-queue via outbox.
    """
    now = datetime.now(timezone.utc)
    expired = list(
        db.execute(
            select(EmailJob)
            .options(selectinload(EmailJob.invoice), selectinload(EmailJob.order))
            .where(
                EmailJob.state == "SENDING",
                EmailJob.lease_until.is_not(None),
                EmailJob.lease_until < now,
            )
            .with_for_update(of=EmailJob)
        ).scalars()
    )

    marked_unknown = 0
    requeued = 0

    for job in expired:
        job.lease_owner = None
        job.lease_until = None
        if job.smtp_handoff_started_at is not None:
            job.state = "UNKNOWN"
            job.error_detail = (
                "Worker lease expired after SMTP hand-off began; delivery outcome is uncertain. "
                "Manual review required — MailNexa will not auto-resend."
            )
            if job.invoice is not None:
                job.invoice.send_status = "UNKNOWN"
            if job.order is not None:
                job.order.status = "UNKNOWN"
            marked_unknown += 1
        else:
            recovery_purpose = f"lease_recover_{uuid.uuid4().hex[:8]}"
            job.state = "QUEUED"
            if job.invoice is not None:
                job.invoice.send_status = "QUEUED"
            enqueue_outbox_event(
                db,
                aggregate="email_job",
                aggregate_id=str(job.id),
                event_type="send_invoice",
                idempotency_key=recovery_purpose,
                payload={"job_id": str(job.id), "purpose": recovery_purpose},
            )
            requeued += 1

    if expired:
        db.commit()

    return {"marked_unknown": marked_unknown, "requeued": requeued}


def run_outbox_jobs_fallback(
    items: list[tuple[str, str]],
    *,
    session_factory=None,
) -> dict:
    """Execute send_invoice jobs safely in a background thread when Redis/Celery worker is down.

    Uses the exact same PostgreSQL-idempotent execute_email_job path so jobs never double-send.
    """
    app_settings = get_app_settings()
    processed = 0
    for job_id_str, purpose in items:
        try:
            execute_email_job(
                uuid.UUID(job_id_str),
                purpose=purpose or "send_attempt_1",
                session_factory=session_factory,
            )
            processed += 1
        except Exception:
            continue

    sweep_stale_temp_invoices(
        app_settings.temp_invoice_path,
        max_age_seconds=app_settings.temp_file_max_age_seconds,
        wipe_all=False,
    )
    return {"processed": processed}


def retry_dead_letter(db: Session, dead_letter_id: uuid.UUID) -> EmailJob:
    dl = db.execute(select(DeadLetter).where(DeadLetter.id == dead_letter_id)).scalar_one_or_none()
    if dl is None:
        raise ValueError("Dead-letter entry not found.")

    job = db.execute(
        select(EmailJob)
        .options(selectinload(EmailJob.invoice), selectinload(EmailJob.order))
        .where(EmailJob.id == dl.job_id)
        .with_for_update(of=EmailJob)
    ).scalar_one_or_none()
    if job is None:
        raise ValueError("Associated email job not found.")

    now = datetime.now(timezone.utc)
    dl.resolution = "RETRIED"
    dl.resolved_at = now

    purpose = f"manual_retry_{uuid.uuid4().hex[:8]}"
    job.state = "QUEUED"
    job.attempt_count = 0
    job.error_detail = None
    job.next_attempt_at = None
    job.completed_at = None
    job.smtp_handoff_started_at = None
    job.lease_owner = None
    job.lease_until = None
    if job.invoice is not None:
        job.invoice.send_status = "QUEUED"
    if job.order is not None:
        job.order.status = "QUEUED"

    enqueue_outbox_event(
        db,
        aggregate="email_job",
        aggregate_id=str(job.id),
        event_type="send_invoice",
        idempotency_key=purpose,
        payload={"job_id": str(job.id), "purpose": purpose},
    )
    db.commit()
    return job


def cancel_dead_letter(db: Session, dead_letter_id: uuid.UUID) -> EmailJob:
    dl = db.execute(select(DeadLetter).where(DeadLetter.id == dead_letter_id)).scalar_one_or_none()
    if dl is None:
        raise ValueError("Dead-letter entry not found.")

    job = db.execute(
        select(EmailJob)
        .options(selectinload(EmailJob.invoice), selectinload(EmailJob.order))
        .where(EmailJob.id == dl.job_id)
        .with_for_update(of=EmailJob)
    ).scalar_one_or_none()
    if job is None:
        raise ValueError("Associated email job not found.")

    now = datetime.now(timezone.utc)
    dl.resolution = "CANCELLED"
    dl.resolved_at = now
    job.state = "CANCELLED"
    job.completed_at = now
    if job.invoice is not None:
        job.invoice.send_status = "CANCELLED"
    if job.order is not None:
        job.order.status = "CANCELLED"
    db.commit()
    return job


def resolve_unknown_job(db: Session, job_id: uuid.UUID, decision: str) -> EmailJob:
    job = db.execute(
        select(EmailJob)
        .options(selectinload(EmailJob.invoice), selectinload(EmailJob.order))
        .where(EmailJob.id == job_id)
        .with_for_update(of=EmailJob)
    ).scalar_one_or_none()
    if job is None or job.state != "UNKNOWN":
        raise ValueError("Email job is not in UNKNOWN state.")

    now = datetime.now(timezone.utc)
    if decision == "MARK_ACCEPTED":
        job.state = "ACCEPTED"
        job.completed_at = now
        job.error_detail = "Manually confirmed as accepted after uncertain submission."
        if job.invoice is not None:
            job.invoice.send_status = "ACCEPTED"
            job.invoice.last_sent_at = now
        if job.order is not None:
            job.order.status = "SENT"
    elif decision == "RESEND":
        purpose = f"manual_unknown_resend_{uuid.uuid4().hex[:8]}"
        job.state = "QUEUED"
        job.attempt_count = 0
        job.error_detail = None
        job.smtp_handoff_started_at = None
        if job.invoice is not None:
            job.invoice.send_status = "QUEUED"
        if job.order is not None:
            job.order.status = "QUEUED"
        enqueue_outbox_event(
            db,
            aggregate="email_job",
            aggregate_id=str(job.id),
            event_type="send_invoice",
            idempotency_key=purpose,
            payload={"job_id": str(job.id), "purpose": purpose},
        )
    else:
        raise ValueError("Decision must be MARK_ACCEPTED or RESEND.")

    db.commit()
    return job
