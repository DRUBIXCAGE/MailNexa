from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.models.email_job import EmailJob
from app.models.reliability import (
    DeadLetter,
    Outbox,
    RateLimit,
    ReconciliationReport,
    Suppression,
    SuppressionAuditLog,
)
from app.modules.queue.outbox import dispatch_pending_outbox
from app.modules.queue.rate_limiter import upsert_rate_limit
from app.modules.queue.reconciliation import generate_reconciliation_report
from app.modules.queue.suppression import add_suppression, remove_suppression
from app.modules.queue.worker_service import (
    cancel_dead_letter,
    resolve_unknown_job,
    retry_dead_letter,
    sweep_expired_leases,
)
from app.services.send_service import dispatch_batch_outbox_smart, flush_stuck_queued_jobs
from app.schemas.reliability import (
    AutomationJobOut,
    AutomationOverviewOut,
    DeadLetterOut,
    RateLimitIn,
    RateLimitOut,
    ReconciliationReportOut,
    ResolveUnknownIn,
    SuppressionAuditOut,
    SuppressionIn,
    SuppressionOut,
    SuppressionPageOut,
)

router = APIRouter(prefix="/api/automation", tags=["automation"])


def _to_job_out(job: EmailJob) -> AutomationJobOut:
    return AutomationJobOut(
        id=job.id,
        order_number=job.order.order_number if job.order else None,
        recipient=job.recipient,
        state=job.state,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        next_attempt_at=job.next_attempt_at,
        lease_until=job.lease_until,
        error_detail=job.error_detail,
        queued_at=job.queued_at,
        started_at=job.started_at,
    )


@router.get("/overview", response_model=AutomationOverviewOut)
def get_automation_overview(db: Session = Depends(get_db)) -> AutomationOverviewOut:
    in_flight = list(
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order))
            .where(EmailJob.state.in_(("QUEUED", "SENDING")))
            .order_by(EmailJob.queued_at.asc())
        )
        .unique()
        .scalars()
    )
    retrying = list(
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order))
            .where(EmailJob.state == "RETRYING")
            .order_by(EmailJob.next_attempt_at.asc())
        )
        .unique()
        .scalars()
    )
    unknowns = list(
        db.execute(
            select(EmailJob)
            .options(joinedload(EmailJob.order))
            .where(EmailJob.state == "UNKNOWN")
            .order_by(EmailJob.queued_at.desc())
        )
        .unique()
        .scalars()
    )

    dl_rows = list(
        db.execute(select(DeadLetter).order_by(DeadLetter.created_at.desc()).limit(50)).scalars()
    )
    dl_job_ids = [d.job_id for d in dl_rows]
    jobs_map: dict[uuid.UUID, EmailJob] = {}
    if dl_job_ids:
        jobs_list = list(
            db.execute(
                select(EmailJob).options(joinedload(EmailJob.order)).where(EmailJob.id.in_(dl_job_ids))
            )
            .unique()
            .scalars()
        )
        jobs_map = {j.id: j for j in jobs_list}

    dead_letters_out = []
    open_dl_count = 0
    for dl in dl_rows:
        if dl.resolved_at is None:
            open_dl_count += 1
        j = jobs_map.get(dl.job_id)
        dead_letters_out.append(
            DeadLetterOut(
                id=dl.id,
                job_id=dl.job_id,
                order_number=j.order.order_number if j and j.order else None,
                recipient=j.recipient if j else "unknown",
                last_error=dl.last_error,
                attempts=dl.attempts,
                resolution=dl.resolution,
                resolved_at=dl.resolved_at,
                created_at=dl.created_at,
            )
        )

    undispatched = db.execute(
        select(func.count(Outbox.id)).where(
            Outbox.status == "pending",
            Outbox.dispatched_at.is_(None),
        )
    ).scalar_one()

    rate_rows = list(
        db.execute(select(RateLimit).order_by(RateLimit.scope.asc(), RateLimit.key.asc())).scalars()
    )

    return AutomationOverviewOut(
        in_flight_count=len(in_flight),
        retrying_count=len(retrying),
        unknown_count=len(unknowns),
        open_dead_letter_count=open_dl_count,
        undispatched_outbox_count=undispatched,
        in_flight_jobs=[_to_job_out(j) for j in in_flight],
        retrying_jobs=[_to_job_out(j) for j in retrying],
        unknown_jobs=[_to_job_out(j) for j in unknowns],
        dead_letters=dead_letters_out,
        rate_limits=[
            RateLimitOut(
                id=r.id,
                scope=r.scope,
                key=r.key,
                tokens_per_minute=int((r.config or {}).get("tokens_per_minute", 30)),
                burst=int((r.config or {}).get("burst", 5)),
                tokens=r.tokens,
                updated_at=r.updated_at,
            )
            for r in rate_rows
        ],
    )


@router.post("/sweep")
def run_lease_and_outbox_sweep(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    lease_res = sweep_expired_leases(db)
    flush_res = flush_stuck_queued_jobs(db, background_tasks=background_tasks, limit=100)
    return {"dispatched": flush_res["dispatched"], "mode": flush_res["mode"], **lease_res}


@router.post("/dead-letters/{dead_letter_id}/retry")
def retry_dead_letter_endpoint(
    dead_letter_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    try:
        job = retry_dead_letter(db, dead_letter_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    dispatch_batch_outbox_smart(db, background_tasks=background_tasks, limit=20)
    return {"job_id": str(job.id), "state": job.state}


@router.post("/dead-letters/{dead_letter_id}/cancel")
def cancel_dead_letter_endpoint(dead_letter_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    try:
        job = cancel_dead_letter(db, dead_letter_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"job_id": str(job.id), "state": job.state}


@router.post("/unknown/{job_id}/resolve")
def resolve_unknown_endpoint(
    job_id: uuid.UUID,
    payload: ResolveUnknownIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    try:
        job = resolve_unknown_job(db, job_id, payload.decision)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if payload.decision == "RESEND":
        dispatch_batch_outbox_smart(db, background_tasks=background_tasks, limit=20)
    return {"job_id": str(job.id), "state": job.state}


@router.put("/rate-limits", response_model=RateLimitOut)
def save_rate_limit(payload: RateLimitIn, db: Session = Depends(get_db)) -> RateLimitOut:
    row = upsert_rate_limit(
        db,
        scope=payload.scope,
        key=payload.key,
        tokens_per_minute=payload.tokens_per_minute,
        burst=payload.burst,
    )
    return RateLimitOut(
        id=row.id,
        scope=row.scope,
        key=row.key,
        tokens_per_minute=int((row.config or {}).get("tokens_per_minute", 30)),
        burst=int((row.config or {}).get("burst", 5)),
        tokens=row.tokens,
        updated_at=row.updated_at,
    )


@router.get("/suppressions", response_model=SuppressionPageOut)
def list_suppressions(db: Session = Depends(get_db)) -> SuppressionPageOut:
    entries = list(db.execute(select(Suppression).order_by(Suppression.created_at.desc())).scalars())
    logs = list(
        db.execute(
            select(SuppressionAuditLog).order_by(SuppressionAuditLog.created_at.desc()).limit(100)
        ).scalars()
    )
    return SuppressionPageOut(
        entries=[
            SuppressionOut(
                id=e.id,
                address=e.address,
                reason=e.reason,
                detail=e.detail,
                created_by=e.created_by,
                created_at=e.created_at,
            )
            for e in entries
        ],
        audit_logs=[
            SuppressionAuditOut(
                id=l.id,
                address=l.address,
                action=l.action,
                reason=l.reason,
                actor=l.actor,
                detail=l.detail,
                created_at=l.created_at,
            )
            for l in logs
        ],
    )


@router.post("/suppressions", response_model=SuppressionOut, status_code=status.HTTP_201_CREATED)
def add_suppression_endpoint(payload: SuppressionIn, db: Session = Depends(get_db)) -> SuppressionOut:
    entry, _created = add_suppression(
        db,
        address=str(payload.address),
        reason=payload.reason,
        actor="owner",
        detail=payload.detail,
    )
    db.commit()
    db.refresh(entry)
    return SuppressionOut(
        id=entry.id,
        address=entry.address,
        reason=entry.reason,
        detail=entry.detail,
        created_by=entry.created_by,
        created_at=entry.created_at,
    )


@router.delete("/suppressions/{suppression_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_suppression_endpoint(suppression_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    row = db.execute(select(Suppression).where(Suppression.id == suppression_id)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Suppression entry not found.")
    remove_suppression(db, address=row.address, actor="owner", detail="Removed via dashboard override")
    db.commit()


@router.get("/reconciliation", response_model=list[ReconciliationReportOut])
def list_reconciliation_reports(db: Session = Depends(get_db)) -> list[ReconciliationReportOut]:
    reports = list(
        db.execute(
            select(ReconciliationReport).order_by(ReconciliationReport.created_at.desc()).limit(30)
        ).scalars()
    )
    return [
        ReconciliationReportOut(
            id=r.id,
            report_date=r.report_date,
            total_orders=r.total_orders,
            sent_count=r.sent_count,
            accepted_count=r.accepted_count,
            bounced_count=r.bounced_count,
            suppressed_count=r.suppressed_count,
            failed_count=r.failed_count,
            pending_count=r.pending_count,
            cancelled_count=r.cancelled_count,
            unknown_count=r.unknown_count,
            stuck_count=r.stuck_count,
            dead_letter_count=r.dead_letter_count,
            missing_invoice_count=r.missing_invoice_count,
            details_json=r.details_json,
            created_at=r.created_at,
        )
        for r in reports
    ]


@router.post("/reconcile", response_model=ReconciliationReportOut)
def run_reconciliation_now(db: Session = Depends(get_db)) -> ReconciliationReportOut:
    r = generate_reconciliation_report(db)
    return ReconciliationReportOut(
        id=r.id,
        report_date=r.report_date,
        total_orders=r.total_orders,
        sent_count=r.sent_count,
        accepted_count=r.accepted_count,
        bounced_count=r.bounced_count,
        suppressed_count=r.suppressed_count,
        failed_count=r.failed_count,
        pending_count=r.pending_count,
        cancelled_count=r.cancelled_count,
        unknown_count=r.unknown_count,
        stuck_count=r.stuck_count,
        dead_letter_count=r.dead_letter_count,
        missing_invoice_count=r.missing_invoice_count,
        details_json=r.details_json,
        created_at=r.created_at,
    )
