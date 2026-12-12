from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.auth import require_superadmin
from app.core.database import get_db
from app.core.tenancy import SUPERADMIN_KEY, unscoped
from app.models.email_job import EmailJob
from app.models.reliability import Outbox
from app.models.smtp_account import SmtpAccount
from app.modules.queue.queue_settings import (
    get_queue_settings_row,
    load_effective_queue_settings,
    queue_hold,
    send_window_state,
)
from app.schemas.queue import QueuePauseIn, QueueSettingsIn, QueueSettingsOut, QueueStatusOut

router = APIRouter(prefix="/api/queue", tags=["queue"])

HOLD_MARKERS = ("Queue paused", "Outside sending hours")


def _status(db: Session, *, accounts_updated: int | None = None) -> QueueStatusOut:
    eff = load_effective_queue_settings(db)
    now = datetime.now(timezone.utc)
    held, _resume_at, reason = queue_hold(db, now, eff=eff)
    window_open, next_open = send_window_state(eff, now)
    # Users see their own mail; the superadmin sees the whole queue.
    if db.info.get(SUPERADMIN_KEY):
        with unscoped(db):
            return _status_counts(db, eff, held, reason, window_open, next_open, now, accounts_updated)
    return _status_counts(db, eff, held, reason, window_open, next_open, now, accounts_updated)


def _status_counts(db, eff, held, reason, window_open, next_open, now, accounts_updated) -> QueueStatusOut:
    counts = dict(
        db.execute(
            select(EmailJob.state, func.count())
            .where(EmailJob.state.in_(("QUEUED", "RETRYING", "SENDING")))
            .group_by(EmailJob.state)
        ).all()
    )
    scheduled = int(
        db.execute(
            select(func.count()).where(
                EmailJob.state == "QUEUED",
                EmailJob.next_attempt_at.is_not(None),
                EmailJob.next_attempt_at > now,
            )
        ).scalar_one()
    )
    return QueueStatusOut(
        settings=QueueSettingsOut(**eff.__dict__),
        held=held,
        hold_reason=reason,
        window_open=window_open,
        next_window_open=next_open,
        queued=int(counts.get("QUEUED", 0)),
        scheduled=scheduled,
        retrying=int(counts.get("RETRYING", 0)),
        sending=int(counts.get("SENDING", 0)),
        accounts_updated=accounts_updated,
    )


@router.get("/status", response_model=QueueStatusOut)
def get_queue_status(db: Session = Depends(get_db)) -> QueueStatusOut:
    return _status(db)


@router.put("/settings", response_model=QueueStatusOut, dependencies=[Depends(require_superadmin)])
def save_queue_settings(payload: QueueSettingsIn, db: Session = Depends(get_db)) -> QueueStatusOut:
    row = get_queue_settings_row(db, create=True)
    data = payload.model_dump()
    apply_all = data.pop("apply_limits_to_all_accounts")
    for key, value in data.items():
        setattr(row, key, value)
    accounts_updated = None
    if apply_all:
        res = db.execute(
            update(SmtpAccount).values(
                per_minute_limit=payload.default_per_minute_limit,
                daily_limit=payload.default_daily_limit,
            )
        )
        accounts_updated = int(res.rowcount or 0)
    db.commit()
    _release_held_jobs(db)
    return _status(db, accounts_updated=accounts_updated)


@router.post("/pause", response_model=QueueStatusOut, dependencies=[Depends(require_superadmin)])
def pause_queue(payload: QueuePauseIn, db: Session = Depends(get_db)) -> QueueStatusOut:
    row = get_queue_settings_row(db, create=True)
    if not row.paused:
        row.paused = True
        row.paused_at = datetime.now(timezone.utc)
    row.paused_reason = (payload.reason or "").strip() or None
    db.commit()
    return _status(db)


@router.post("/resume", response_model=QueueStatusOut, dependencies=[Depends(require_superadmin)])
def resume_queue(db: Session = Depends(get_db)) -> QueueStatusOut:
    row = get_queue_settings_row(db, create=True)
    row.paused = False
    row.paused_reason = None
    row.paused_at = None
    db.commit()
    _release_held_jobs(db)
    return _status(db)


def _release_held_jobs(db: Session) -> int:
    """After resume / settings change: jobs a worker put back because of the hold go out now
    (if the queue is no longer held) instead of waiting for their re-check time."""
    held, _resume_at, _reason = queue_hold(db)
    if held:
        return 0
    now = datetime.now(timezone.utc)
    jobs = list(
        db.execute(
            select(EmailJob).where(
                EmailJob.state == "QUEUED",
                or_(*[EmailJob.error_detail.like(f"{m}%") for m in HOLD_MARKERS]),
            )
        ).scalars()
    )
    if not jobs:
        return 0
    ids = [str(j.id) for j in jobs]
    db.execute(
        update(Outbox)
        .where(Outbox.aggregate_id.in_(ids), Outbox.status == "pending", Outbox.available_at > now)
        .values(available_at=now)
        .execution_options(synchronize_session=False)
    )
    for job in jobs:
        job.next_attempt_at = None
        job.error_detail = None
    db.commit()
    return len(jobs)
