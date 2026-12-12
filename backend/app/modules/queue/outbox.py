from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Callable

import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.reliability import Outbox

logger = logging.getLogger(__name__)


def _to_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_available_at(payload: dict, available_at: datetime | None) -> datetime:
    if available_at is not None:
        return _to_utc(available_at)
    raw_after = (payload or {}).get("dispatch_after")
    if raw_after:
        try:
            return _to_utc(datetime.fromisoformat(str(raw_after)))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def enqueue_outbox_event(
    db: Session,
    *,
    aggregate: str,
    aggregate_id: str,
    event_type: str,
    idempotency_key: str,
    payload: dict,
    available_at: datetime | None = None,
) -> Outbox:
    """Write a pending outbox row inside the caller's DB transaction (idempotent on key)."""
    existing = db.execute(
        select(Outbox).where(
            Outbox.aggregate_id == aggregate_id,
            Outbox.event_type == event_type,
            Outbox.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    resolved_available = _resolve_available_at(payload, available_at)
    row = Outbox(
        aggregate=aggregate,
        aggregate_id=aggregate_id,
        event=event_type,
        event_type=event_type,
        idempotency_key=idempotency_key,
        payload=payload,
        status="pending",
        available_at=resolved_available,
        attempts=0,
        dispatched_at=None,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
        logger.info(
            "outbox_row_written outbox_id=%s aggregate=%s aggregate_id=%s event_type=%s status=%s available_at=%s attempts=%d",
            row.id,
            row.aggregate,
            row.aggregate_id,
            row.event_type,
            row.status,
            row.available_at.isoformat(),
            row.attempts,
        )
        return row
    except IntegrityError:
        return db.execute(
            select(Outbox).where(
                Outbox.aggregate_id == aggregate_id,
                Outbox.event_type == event_type,
                Outbox.idempotency_key == idempotency_key,
            )
        ).scalar_one()


def dispatch_pending_outbox(
    db: Session,
    dispatcher: Callable[[Outbox], None],
    *,
    limit: int = 100,
    respect_dispatch_after: bool = False,
) -> int:
    """Claim due pending outbox events (UTC), dispatch them, and mark dispatched only when enqueue succeeds."""
    del respect_dispatch_after  # Enforced directly via UTC Outbox.available_at <= now()
    now_utc = datetime.now(timezone.utc)

    # Paused queue or outside sending hours: hand nothing to workers; rows stay stored as pending.
    from app.modules.queue.queue_settings import queue_hold

    held, _resume_at, hold_reason = queue_hold(db, now_utc)
    if held:
        logger.info("outbox_dispatch_held reason=%s", hold_reason)
        return 0
    dialect_name = db.bind.dialect.name if db.bind is not None else ""
    # In non-eager mode, never stamp dispatched_at during creation; wait for sweep_outbox_and_leases.
    stmt = (
        select(Outbox)
        .where(
            Outbox.status == "pending",
            Outbox.dispatched_at.is_(None),
            Outbox.available_at <= now_utc,
        )
        .order_by(Outbox.available_at.asc(), Outbox.created_at.asc())
        .limit(limit)
    )
    if dialect_name == "postgresql":
        stmt = stmt.with_for_update(of=Outbox, skip_locked=True)
    else:
        stmt = stmt.with_for_update(of=Outbox)

    rows = list(db.execute(stmt).scalars())
    if not rows:
        return 0

    logger.info(
        "outbox_sweep_selected count=%d now_utc=%s",
        len(rows),
        now_utc.isoformat(),
    )

    # Mark rows in-progress without setting dispatched_at yet so DB locks release cleanly.
    # available_at is stamped with the claim time so recover_stale_outbox can detect orphans.
    claimed_ids: list = []
    for row in rows:
        row.status = "dispatching"
        row.attempts = (row.attempts or 0) + 1
        row.available_at = now_utc
        claimed_ids.append(row.id)
    db.commit()

    claimed_rows = list(
        db.execute(
            select(Outbox)
            .where(Outbox.id.in_(claimed_ids))
            .order_by(Outbox.available_at.asc(), Outbox.created_at.asc())
        ).scalars()
    )

    dispatched = 0
    succeeded_ids = []
    failed_ids = []
    for row in claimed_rows:
        try:
            dispatcher(row)
            succeeded_ids.append(row.id)
            dispatched += 1
        except Exception as exc:
            logger.exception(
                "outbox_dispatch_failed outbox_id=%s aggregate_id=%s attempts=%d error=%s",
                row.id,
                row.aggregate_id,
                row.attempts,
                exc,
            )
            failed_ids.append(row.id)

    # Only finalize rows that are still ours ('dispatching'). A worker may already have run the
    # job and handed the SAME row back as 'pending' (pool/rate-limit deferral); overwriting that
    # with 'dispatched' would strand the job in QUEUED forever.
    if succeeded_ids:
        db.execute(
            update(Outbox)
            .where(Outbox.id.in_(succeeded_ids), Outbox.status == "dispatching")
            .values(status="dispatched", dispatched_at=datetime.now(timezone.utc))
            .execution_options(synchronize_session=False)
        )

    if failed_ids:
        db.execute(
            update(Outbox)
            .where(Outbox.id.in_(failed_ids), Outbox.status == "dispatching")
            .values(status="pending", dispatched_at=None, available_at=datetime.now(timezone.utc))
            .execution_options(synchronize_session=False)
        )

    if succeeded_ids or failed_ids:
        db.commit()
        db.expire_all()

    logger.info(
        "outbox_sweep_result selected=%d dispatched=%d failed=%d",
        len(claimed_rows),
        dispatched,
        len(failed_ids),
    )
    return dispatched


_RECOVERABLE_JOB_STATES = ("QUEUED", "RETRYING")


def recover_stale_outbox(db: Session, *, stale_after_seconds: int = 600, limit: int = 500) -> dict:
    """Self-heal the outbox so queued mail never stalls waiting for a manual "Process queued now".

    1. Rows stuck in 'dispatching' (sweeper crashed between claim and finalize) -> 'pending'.
    2. Jobs still QUEUED/RETRYING whose newest outbox row was 'dispatched' long ago, with no
       pending work and no idempotency claim for that purpose (the Celery message was lost) ->
       that row goes back to 'pending'. Re-using the same purpose keeps it double-send safe:
       execute_email_job's (job_id, purpose) claim lets only one execution through.
    """
    from app.models.email_job import EmailJob
    from app.models.reliability import JobIdempotency

    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(seconds=stale_after_seconds)

    dispatching_reset = 0
    for row in db.execute(
        select(Outbox)
        .where(Outbox.status == "dispatching", Outbox.available_at < cutoff)
        .limit(limit)
    ).scalars():
        row.status = "pending"
        row.dispatched_at = None
        row.available_at = now_utc
        dispatching_reset += 1

    lost_requeued = 0
    jobs = list(
        db.execute(
            select(EmailJob.id, EmailJob.next_attempt_at)
            .where(
                EmailJob.state.in_(_RECOVERABLE_JOB_STATES),
                EmailJob.queued_at < cutoff,
            )
            .order_by(EmailJob.queued_at.asc())
            .limit(limit)
        ).all()
    )
    if jobs:
        job_ids = {str(jid): (jid, nxt) for jid, nxt in jobs}
        rows_by_job: dict[str, list[Outbox]] = {}
        for row in db.execute(
            select(Outbox).where(
                Outbox.event_type == "send_invoice",
                Outbox.aggregate_id.in_(list(job_ids.keys())),
            )
        ).scalars():
            rows_by_job.setdefault(row.aggregate_id, []).append(row)

        for agg_id, (job_uuid, next_attempt_at) in job_ids.items():
            nxt = _to_utc(next_attempt_at) if next_attempt_at is not None else None
            if nxt is not None and nxt > cutoff:
                continue  # legitimately scheduled for later
            rows = rows_by_job.get(agg_id, [])
            if any(r.status in ("pending", "dispatching") for r in rows):
                continue  # work already scheduled (or just reset above)
            if not rows:
                purpose = f"auto_recover_{uuid.uuid4().hex[:8]}"
                enqueue_outbox_event(
                    db,
                    aggregate="email_job",
                    aggregate_id=agg_id,
                    event_type="send_invoice",
                    idempotency_key=purpose,
                    payload={"job_id": agg_id, "purpose": purpose},
                    available_at=now_utc,
                )
                lost_requeued += 1
                continue
            latest = max(rows, key=lambda r: _to_utc(r.created_at))
            if latest.status != "dispatched" or latest.dispatched_at is None:
                continue
            if _to_utc(latest.dispatched_at) >= cutoff:
                continue
            purpose = str((latest.payload or {}).get("purpose") or latest.idempotency_key)
            claimed = db.execute(
                select(JobIdempotency.id).where(
                    JobIdempotency.job_id == job_uuid,
                    JobIdempotency.purpose == purpose,
                )
            ).first()
            if claimed is not None:
                continue  # that attempt really ran; a newer row owns the follow-up
            latest.status = "pending"
            latest.dispatched_at = None
            latest.available_at = now_utc
            lost_requeued += 1

    if dispatching_reset or lost_requeued:
        db.commit()
        logger.warning(
            "outbox_recovered dispatching_reset=%d lost_requeued=%d",
            dispatching_reset,
            lost_requeued,
        )
    return {"dispatching_reset": dispatching_reset, "lost_requeued": lost_requeued}
