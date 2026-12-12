from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.crypto import CryptoConfigurationError, SecretDecryptionError
from app.api.listing import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, day_end, day_start, resolve_tz, set_total_header
from app.core.database import get_db
from app.models.email_job import EmailJob
from app.models.order import Order
from app.models.smtp_account import SmtpAccount
from app.schemas.emails import (
    BulkResendIn,
    BulkResendItemOut,
    BulkResendOut,
    DispatchQueuedOut,
    EmailJobOut,
    ResendHistoryIn,
    SendBatchIn,
    SendBatchOut,
    SendTestEmailIn,
)
from app.services.bulk_resend_service import bulk_resend
from app.services.send_service import (
    SmtpNotConfiguredError,
    create_send_batch,
    dispatch_batch_outbox_smart,
    flush_stuck_queued_jobs,
    resend_from_history,
    send_test_email_to_self,
)

router = APIRouter(prefix="/api/emails", tags=["emails"])


def _to_job_out(job: EmailJob) -> EmailJobOut:
    acct = job.smtp_account
    return EmailJobOut(
        id=job.id,
        batch_id=job.batch_id,
        order_id=job.order_id,
        order_number=job.order.order_number if job.order else None,
        order_status=job.order.status if job.order else None,
        invoice_number=job.invoice.invoice_number if job.invoice else None,
        smtp_account_id=acct.id if acct else job.smtp_account_id,
        smtp_account_name=acct.name if acct else None,
        smtp_provider=acct.provider if acct else None,
        sender_email=acct.sender_email if acct else None,
        is_test_email=job.is_test_email,
        recipient=job.recipient,
        state=job.state,
        smtp_code=job.smtp_code,
        smtp_response=job.smtp_response,
        message_id=job.message_id,
        envelope_token=job.envelope_token,
        template_version_id=job.template_version_id,
        template_label=job.template_label,
        output_format=job.output_format,
        error_detail=job.error_detail,
        bounce_type=job.bounce_type,
        bounce_code=job.bounce_code,
        bounce_detail=job.bounce_detail,
        bounced_at=job.bounced_at,
        queued_at=job.queued_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
    )


def _query_filtered_history(
    db: Session,
    *,
    status_filter: str | None = None,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    smtp_account_id: uuid.UUID | None = None,
    provider: str | None = None,
    tz: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    with_total: bool = False,
) -> list[EmailJob] | tuple[list[EmailJob], int]:
    zone = resolve_tz(tz)
    stmt = (
        select(EmailJob)
        .outerjoin(Order, EmailJob.order_id == Order.id)
        .outerjoin(SmtpAccount, EmailJob.smtp_account_id == SmtpAccount.id)
    )

    if status_filter and status_filter.strip():
        st = status_filter.strip().upper()
        if st == "FAILED":
            stmt = stmt.where(EmailJob.state.in_(("FAILED", "REJECTED")))
        else:
            stmt = stmt.where(EmailJob.state == st)

    if search and search.strip():
        pat = f"%{search.strip()}%"
        stmt = stmt.where(or_(EmailJob.recipient.ilike(pat), Order.order_number.ilike(pat)))

    if date_from is not None:
        stmt = stmt.where(EmailJob.queued_at >= day_start(date_from, zone))

    if date_to is not None:
        stmt = stmt.where(EmailJob.queued_at <= day_end(date_to, zone))

    if smtp_account_id is not None:
        stmt = stmt.where(EmailJob.smtp_account_id == smtp_account_id)

    if provider and provider.strip():
        stmt = stmt.where(SmtpAccount.provider == provider.strip().lower())

    total = 0
    if with_total:
        total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())

    page = (
        stmt.options(
            selectinload(EmailJob.order),
            selectinload(EmailJob.invoice),
            selectinload(EmailJob.smtp_account),
        )
        .order_by(EmailJob.queued_at.desc(), EmailJob.id.desc())
        .offset(offset)
    )
    if limit is not None:
        page = page.limit(limit)
    jobs = list(db.execute(page).scalars())
    return (jobs, total) if with_total else jobs


@router.get("/history", response_model=list[EmailJobOut])
def get_email_history(
    response: Response,
    status_filter: str | None = None,
    status: str | None = None,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    smtp_account_id: uuid.UUID | None = None,
    provider: str | None = None,
    tz: str | None = None,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> list[EmailJobOut]:
    jobs, total = _query_filtered_history(
        db,
        status_filter=status_filter or status,
        search=search,
        date_from=date_from,
        date_to=date_to,
        smtp_account_id=smtp_account_id,
        provider=provider,
        tz=tz,
        limit=limit,
        offset=offset,
        with_total=True,
    )
    set_total_header(response, total)
    return [_to_job_out(job) for job in jobs]


@router.get("/history/export.csv")
def export_email_history_csv(
    status_filter: str | None = None,
    status: str | None = None,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    smtp_account_id: uuid.UUID | None = None,
    provider: str | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    jobs = _query_filtered_history(
        db,
        status_filter=status_filter or status,
        search=search,
        date_from=date_from,
        date_to=date_to,
        smtp_account_id=smtp_account_id,
        provider=provider,
        tz=tz,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "job_id",
            "recipient",
            "order_number",
            "invoice_number",
            "smtp_account",
            "smtp_provider",
            "sender_email",
            "template_label",
            "output_format",
            "state",
            "smtp_code",
            "smtp_response",
            "error_detail",
            "bounce_type",
            "bounce_code",
            "timestamp",
        ]
    )
    for j in jobs:
        acct = j.smtp_account
        ts = j.bounced_at or j.completed_at or j.started_at or j.queued_at
        writer.writerow(
            [
                str(j.id),
                j.recipient,
                "Test email" if j.is_test_email else (j.order.order_number if j.order else ""),
                j.invoice.invoice_number if j.invoice else "",
                acct.name if acct else "",
                acct.provider if acct else "",
                acct.sender_email if acct else "",
                j.template_label or "",
                j.output_format or "",
                j.state,
                j.smtp_code if j.smtp_code is not None else "",
                j.smtp_response or "",
                j.error_detail or "",
                j.bounce_type or "",
                j.bounce_code or "",
                ts.isoformat() if ts else "",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="mailnexa_email_history.csv"'},
    )


@router.post("/dispatch-queued", response_model=DispatchQueuedOut)
def dispatch_queued_emails(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> DispatchQueuedOut:
    res = flush_stuck_queued_jobs(db, background_tasks=background_tasks, limit=100)
    return DispatchQueuedOut(**res)


@router.post("/{job_id}/resend", response_model=EmailJobOut)
def resend_email_history_item(
    job_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    payload: ResendHistoryIn | None = None,
    db: Session = Depends(get_db),
) -> EmailJobOut:
    try:
        new_job = resend_from_history(
            db,
            job_id=job_id,
            idempotency_key=payload.idempotency_key if payload else None,
        )
    except (SmtpNotConfiguredError, CryptoConfigurationError, SecretDecryptionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    dispatch_batch_outbox_smart(db, background_tasks=background_tasks, limit=20)

    refreshed = (
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order), joinedload(EmailJob.invoice), joinedload(EmailJob.smtp_account))
            .where(EmailJob.id == new_job.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_job_out(refreshed)


@router.post("/send-batch", response_model=SendBatchOut)
def send_invoice_batch(
    payload: SendBatchIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> SendBatchOut:
    try:
        batch, already_submitted = create_send_batch(
            db,
            idempotency_key=payload.idempotency_key,
            order_ids=payload.order_ids,
            invoice_output_override=payload.invoice_output,
            use_active_template=payload.use_active_template,
            override_auth_gate=payload.override_auth_gate,
        )
    except SmtpNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except (CryptoConfigurationError, SecretDecryptionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not already_submitted:
        dispatch_batch_outbox_smart(db, background_tasks=background_tasks, limit=100)

    jobs = list(
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order), joinedload(EmailJob.invoice), joinedload(EmailJob.smtp_account))
            .where(EmailJob.batch_id == batch.id)
            .order_by(EmailJob.queued_at.asc())
        )
        .unique()
        .scalars()
    )

    return SendBatchOut(
        batch_id=batch.id,
        idempotency_key=batch.idempotency_key,
        already_submitted=already_submitted,
        total_jobs=batch.total_jobs,
        jobs=[_to_job_out(j) for j in jobs],
    )


@router.post("/bulk-resend", response_model=BulkResendOut)
def bulk_resend_emails(
    payload: BulkResendIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> BulkResendOut:
    """Preview (dry_run) or queue a bulk resend for selected history rows and/or orders."""
    try:
        res = bulk_resend(
            db,
            idempotency_key=payload.idempotency_key,
            job_ids=payload.job_ids,
            order_ids=payload.order_ids,
            smtp_account_id=payload.smtp_account_id,
            invoice_output=payload.invoice_output,
            use_active_template=payload.use_active_template,
            custom_subject=payload.custom_subject,
            scheduled_at=payload.scheduled_at,
            recipient_overrides=payload.recipient_overrides,
            remove_from_suppression=payload.remove_from_suppression,
            dry_run=payload.dry_run,
        )
    except (SmtpNotConfiguredError, CryptoConfigurationError, SecretDecryptionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not res.dry_run and not res.already_submitted:
        dispatch_batch_outbox_smart(db, background_tasks=background_tasks, limit=100)
    items = [
        BulkResendItemOut(
            order_id=i.order_id,
            order_number=i.order_number,
            recipient=i.recipient,
            current_state=i.current_state,
            action=i.action,
            reason=i.reason,
            issues=i.issues,
            supersedes=len(i.supersedes_job_ids),
            new_recipient=i.new_recipient,
            job_id=i.job_id,
        )
        for i in res.items
    ]
    return BulkResendOut(
        dry_run=res.dry_run,
        already_submitted=res.already_submitted,
        batch_id=res.batch_id,
        total_selected=len(items),
        will_send=res.will_send,
        skipped=len(items) - res.will_send,
        items=items,
    )


@router.post("/send-test", response_model=EmailJobOut)
def send_test_email(
    payload: SendTestEmailIn | None = None,
    db: Session = Depends(get_db),
) -> EmailJobOut:
    recipient = str(payload.recipient) if payload and payload.recipient else None
    acct_id = payload.smtp_account_id if payload else None
    try:
        job = send_test_email_to_self(db, recipient_override=recipient, smtp_account_id=acct_id)
    except (SmtpNotConfiguredError, CryptoConfigurationError, SecretDecryptionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    refreshed = (
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order), joinedload(EmailJob.invoice), joinedload(EmailJob.smtp_account))
            .where(EmailJob.id == job.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_job_out(refreshed)
