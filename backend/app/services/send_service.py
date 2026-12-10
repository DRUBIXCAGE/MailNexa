from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_app_settings
from app.core.crypto import CryptoConfigurationError, SecretDecryptionError, decrypt_secret
from app.core.database import SessionLocal
from app.models.deliverability import BounceMailbox
from app.models.email_job import EmailJob, SendBatch
from app.models.import_batch import ImportBatch
from app.models.invoice import Invoice
from app.models.order import Order
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.models.templates import TemplateFont
from app.modules.queue.outbox import dispatch_pending_outbox, enqueue_outbox_event
from app.modules.templates.html_engine import (
    TemplateRenderError,
    business_profile_from_settings,
    render_pdf_first_page_png,
)
from app.modules.templates.renderer import render_invoice_pdf_to_temp_for_order, resolve_render_target
from app.services.invoice_pdf_service import (
    cleanup_job_temp_dir,
    sweep_stale_temp_invoices,
)
from app.services.order_service import record_order_audit
from app.services.smtp_account_service import load_smtp_config_for_account
from app.services.smtp_service import (
    SmtpConfig,
    build_invoice_email_message,
    build_test_email_message,
    send_email_via_smtp,
)

ELIGIBLE_SEND_STATUSES = ("PENDING",)


class SmtpNotConfiguredError(RuntimeError):
    """Raised when sending is attempted before SMTP settings are configured."""


def load_smtp_config(db: Session, smtp_account_id: uuid.UUID | None = None) -> SmtpConfig:
    app_settings = get_app_settings()
    if smtp_account_id is not None:
        acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == smtp_account_id)).scalar_one_or_none()
        if acct is None:
            raise SmtpNotConfiguredError("Assigned SMTP account was not found.")
        return load_smtp_config_for_account(db, acct)

    # Prefer default SmtpAccount if configured, or single SmtpAccount, else legacy Settings row
    acct = db.execute(select(SmtpAccount).where(SmtpAccount.is_default.is_(True))).scalar_one_or_none()
    if acct is None:
        all_accts = list(db.execute(select(SmtpAccount).order_by(SmtpAccount.created_at.asc())).scalars())
        if len(all_accts) == 1:
            acct = all_accts[0]
    if acct is not None and acct.smtp_host.strip() and acct.sender_email.strip():
        return load_smtp_config_for_account(db, acct)

    record = db.execute(select(Settings)).scalar_one_or_none()
    if record is None or not record.smtp_host.strip() or not record.sender_email.strip():
        raise SmtpNotConfiguredError(
            "SMTP settings are incomplete. Please configure at least one SMTP account first."
        )

    password = ""
    if record.encrypted_password:
        password = decrypt_secret(record.encrypted_password, app_settings.mailnexa_encryption_key)

    return SmtpConfig(
        host=record.smtp_host.strip(),
        port=record.smtp_port,
        security_mode=record.security_mode,
        username=record.username.strip(),
        password=password,
        sender_name=record.sender_name.strip(),
        sender_email=record.sender_email.strip(),
        timeout_seconds=app_settings.smtp_timeout_seconds,
    )


def create_send_batch(
    db: Session,
    *,
    idempotency_key: str,
    order_ids: list[uuid.UUID] | None = None,
    invoice_output_override: str | None = None,
    use_active_template: bool | None = None,
) -> tuple[SendBatch, bool]:
    """Create an idempotent batch of QUEUED email jobs for eligible orders.

    Returns (batch, already_submitted).
    """
    existing = db.execute(
        select(SendBatch).where(SendBatch.idempotency_key == idempotency_key)
    ).scalar_one_or_none()
    if existing is not None:
        return existing, True

    # Validate SMTP readiness (either specific order bindings or default SMTP config)
    default_or_single_acct = db.execute(
        select(SmtpAccount).where(SmtpAccount.is_default.is_(True))
    ).scalar_one_or_none()
    all_accts = list(db.execute(select(SmtpAccount).order_by(SmtpAccount.created_at.asc())).scalars())
    if default_or_single_acct is None and len(all_accts) == 1:
        default_or_single_acct = all_accts[0]
    acct_map = {a.id: a for a in all_accts}

    query = (
        select(Order)
        .join(Invoice, Invoice.order_id == Order.id)
        .options(joinedload(Order.customer), joinedload(Order.invoice))
        .where(
            Invoice.send_status.in_(ELIGIBLE_SEND_STATUSES),
            Order.status != "CANCELLED",
        )
        .order_by(Order.created_at.asc())
        .with_for_update(of=(Order, Invoice))
    )
    if order_ids is not None:
        if not order_ids:
            raise ValueError("No orders selected to send.")
        query = query.where(Order.id.in_(order_ids))

    eligible_orders = list(db.execute(query).unique().scalars().all())
    if not eligible_orders:
        raise ValueError("No eligible orders waiting to be sent.")

    # Resolve & validate strict SMTP account + domain alignment per order before queueing
    resolved_acct_ids: list[uuid.UUID | None] = []
    for order in eligible_orders:
        order_acct_id = order.smtp_account_id or (default_or_single_acct.id if default_or_single_acct else None)
        if order_acct_id is None and len(all_accts) > 1:
            raise ValueError(
                f"Order {order.order_number} has no assigned SMTP account. Assign one before sending."
            )
        if order_acct_id is None:
            load_smtp_config(db)
        else:
            order_acct = acct_map.get(order_acct_id)
            if order_acct is None:
                raise ValueError(f"Assigned SMTP account for order {order.order_number} no longer exists.")
            if order.import_batch_id is not None:
                imp_batch = db.execute(
                    select(ImportBatch).where(ImportBatch.id == order.import_batch_id)
                ).scalar_one_or_none()
                if imp_batch and imp_batch.smtp_account_id:
                    batch_acct = acct_map.get(imp_batch.smtp_account_id)
                    if batch_acct and batch_acct.sender_domain != order_acct.sender_domain:
                        raise ValueError(
                            f"Domain mismatch on {order.order_number}: order sender domain "
                            f"'{order_acct.sender_domain}' does not match batch domain '{batch_acct.sender_domain}'."
                        )
        resolved_acct_ids.append(order_acct_id)

    distinct_accts = {aid for aid in resolved_acct_ids if aid is not None}
    batch_acct_id = next(iter(distinct_accts)) if len(distinct_accts) == 1 else None

    batch = SendBatch(
        idempotency_key=idempotency_key,
        total_jobs=len(eligible_orders),
        invoice_output_override=invoice_output_override,
        use_active_template=use_active_template,
        smtp_account_id=batch_acct_id,
    )
    db.add(batch)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.execute(
            select(SendBatch).where(SendBatch.idempotency_key == idempotency_key)
        ).scalar_one()
        return existing, True

    created_jobs: list[EmailJob] = []
    for order, acct_id in zip(eligible_orders, resolved_acct_ids):
        assert order.invoice is not None
        order.invoice.send_status = "QUEUED"
        order.status = "QUEUED"
        if order.smtp_account_id is None and acct_id is not None:
            order.smtp_account_id = acct_id
        job = EmailJob(
            batch_id=batch.id,
            order_id=order.id,
            invoice_id=order.invoice.id,
            smtp_account_id=acct_id,
            is_test_email=False,
            recipient=order.customer.email,
            envelope_token=f"mn-{uuid.uuid4().hex[:16]}",
            max_attempts=get_app_settings().default_max_attempts,
            state="QUEUED",
        )
        db.add(job)
        db.flush()
        enqueue_outbox_event(
            db,
            aggregate="email_job",
            aggregate_id=str(job.id),
            event_type="send_invoice",
            idempotency_key="send_attempt_1",
            payload={"job_id": str(job.id), "purpose": "send_attempt_1"},
        )
        created_jobs.append(job)

    db.commit()
    db.refresh(batch)
    return batch, False


def dispatch_batch_outbox(db: Session) -> int:
    """Wake up Celery workers for pending outbox rows (best-effort; beat sweeps if broker down)."""
    from app.modules.queue.tasks import dispatch_outbox_record

    return dispatch_pending_outbox(db, dispatch_outbox_record, limit=100)


def process_send_batch(batch_id: uuid.UUID) -> None:
    """Process all QUEUED jobs in a batch inline in a background thread."""
    app_settings = get_app_settings()
    base_temp_dir = app_settings.temp_invoice_path

    with SessionLocal() as db:
        job_ids = list(
            db.execute(
                select(EmailJob.id)
                .where(EmailJob.batch_id == batch_id, EmailJob.state == "QUEUED")
                .order_by(EmailJob.queued_at.asc())
            ).scalars()
        )

    for job_id in job_ids:
        _process_single_job(job_id, base_temp_dir=base_temp_dir)

    sweep_stale_temp_invoices(
        base_temp_dir,
        max_age_seconds=app_settings.temp_file_max_age_seconds,
        wipe_all=False,
    )


def _process_single_job(job_id: uuid.UUID, *, base_temp_dir: Path) -> None:
    job_dir: Path | None = None
    with SessionLocal() as db:
        job = db.execute(
            select(EmailJob)
            .options(
                joinedload(EmailJob.batch),
                joinedload(EmailJob.order).joinedload(Order.customer),
                joinedload(EmailJob.order).joinedload(Order.items),
                joinedload(EmailJob.invoice),
            )
            .where(EmailJob.id == job_id)
        ).unique().scalar_one_or_none()

        if job is None or job.state != "QUEUED":
            return

        job.state = "SENDING"
        job.started_at = datetime.now(timezone.utc)
        if job.invoice is not None:
            job.invoice.send_status = "SENDING"
        db.commit()

        try:
            cfg = load_smtp_config(db)
            if job.order is None or job.invoice is None:
                raise RuntimeError("Email job is missing order or invoice reference.")

            settings_row = db.execute(select(Settings)).scalar_one_or_none()
            default_output = (
                settings_row.default_invoice_output
                if settings_row and settings_row.default_invoice_output
                else get_app_settings().invoice_output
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
            biz_profile = business_profile_from_settings(settings_row)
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
            db.commit()

            inline_png = None
            if settings_row and settings_row.embed_invoice_image:
                inline_png = render_pdf_first_page_png(pdf_bytes, dpi=150)

            if not job.envelope_token:
                job.envelope_token = f"mn-{uuid.uuid4().hex[:16]}"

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
                custom_subject=settings_row.custom_email_subject if settings_row else None,
                custom_html=settings_row.custom_email_html if settings_row else None,
                inline_image_png=inline_png,
                business_profile=biz_profile,
            )
            result = send_email_via_smtp(cfg, msg, message_id, envelope_from=envelope_from)

            job.state = result.state
            job.smtp_code = result.smtp_code
            job.smtp_response = result.smtp_response
            job.message_id = result.message_id
            job.error_detail = result.error_detail
            job.completed_at = datetime.now(timezone.utc)

            job.invoice.send_status = result.state
            if result.state == "ACCEPTED":
                job.invoice.last_sent_at = job.completed_at
                job.order.status = "SENT"
            else:
                job.order.status = "FAILED"

            db.commit()
        except (TemplateRenderError, SmtpNotConfiguredError, CryptoConfigurationError, SecretDecryptionError, Exception) as exc:
            job.state = "FAILED"
            job.error_detail = str(exc)
            job.completed_at = datetime.now(timezone.utc)
            if job.invoice is not None:
                job.invoice.send_status = "FAILED"
                if job.invoice.generation_status == "READY" or isinstance(exc, TemplateRenderError):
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
            db.commit()
        finally:
            cleanup_job_temp_dir(job_dir)


def resend_from_history(
    db: Session,
    *,
    job_id: uuid.UUID,
    idempotency_key: str | None = None,
) -> EmailJob:
    """Re-send the SAME order and invoice through its assigned SMTP account without creating a new order."""
    orig = (
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order).joinedload(Order.customer), joinedload(EmailJob.invoice))
            .where(EmailJob.id == job_id)
        )
        .unique()
        .scalar_one_or_none()
    )
    if orig is None:
        raise ValueError("Email history record not found.")
    if orig.is_test_email or orig.order is None or orig.invoice is None:
        raise ValueError("Only order invoice sends can be resent from history.")
    if orig.order.status.upper() == "CANCELLED" or orig.invoice.send_status.upper() == "CANCELLED":
        raise ValueError("Cancelled orders cannot be resent.")

    acct_id = orig.order.smtp_account_id or orig.smtp_account_id
    if acct_id is not None:
        acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == acct_id)).scalar_one_or_none()
        if acct is None:
            raise ValueError("Assigned SMTP account for this order no longer exists.")
        load_smtp_config_for_account(db, acct)
    else:
        load_smtp_config(db)

    idem = idempotency_key or f"resend-{orig.id}-{uuid.uuid4().hex[:8]}"
    existing = db.execute(select(SendBatch).where(SendBatch.idempotency_key == idem)).scalar_one_or_none()
    if existing is not None:
        existing_job = db.execute(
            select(EmailJob).where(EmailJob.batch_id == existing.id).order_by(EmailJob.queued_at.desc())
        ).scalar_one_or_none()
        if existing_job is not None:
            return existing_job

    batch = SendBatch(
        idempotency_key=idem,
        total_jobs=1,
        use_active_template=orig.invoice.use_active_template,
        smtp_account_id=acct_id,
    )
    db.add(batch)
    db.flush()

    orig.invoice.send_status = "QUEUED"
    orig.order.status = "QUEUED"
    new_job = EmailJob(
        batch_id=batch.id,
        order_id=orig.order.id,
        invoice_id=orig.invoice.id,
        smtp_account_id=acct_id,
        is_test_email=False,
        recipient=orig.order.customer.email,
        envelope_token=f"mn-{uuid.uuid4().hex[:16]}",
        max_attempts=get_app_settings().default_max_attempts,
        state="QUEUED",
    )
    db.add(new_job)
    db.flush()
    enqueue_outbox_event(
        db,
        aggregate="email_job",
        aggregate_id=str(new_job.id),
        event_type="send_invoice",
        idempotency_key="send_attempt_1",
        payload={"job_id": str(new_job.id), "purpose": "send_attempt_1"},
    )
    record_order_audit(
        db,
        order_id=orig.order.id,
        action="RESEND_FROM_HISTORY",
        field_name="email_job",
        old_value=str(orig.id),
        new_value=str(new_job.id),
        reason=f"Resent same invoice {orig.invoice.invoice_number} from Email History",
    )
    db.commit()
    db.refresh(new_job)
    return new_job


def send_test_email_to_self(
    db: Session,
    *,
    recipient_override: str | None = None,
    smtp_account_id: uuid.UUID | None = None,
) -> EmailJob:
    cfg = load_smtp_config(db, smtp_account_id=smtp_account_id)
    recipient = (recipient_override or cfg.sender_email).strip().lower()

    job = EmailJob(
        batch_id=None,
        order_id=None,
        invoice_id=None,
        smtp_account_id=smtp_account_id,
        is_test_email=True,
        recipient=recipient,
        state="SENDING",
        started_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    msg, message_id = build_test_email_message(
        sender_name=cfg.sender_name,
        sender_email=cfg.sender_email,
        recipient=recipient,
    )
    result = send_email_via_smtp(cfg, msg, message_id)

    job.state = result.state
    job.smtp_code = result.smtp_code
    job.smtp_response = result.smtp_response
    job.message_id = result.message_id
    job.error_detail = result.error_detail
    job.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    return job
