from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.models.reliability import Outbox


def enqueue_outbox_event(
    db: Session,
    *,
    aggregate: str,
    aggregate_id: str,
    event_type: str,
    idempotency_key: str,
    payload: dict,
) -> Outbox:
    """Write an outbox row inside the caller's DB transaction (idempotent on key)."""
    existing = db.execute(
        select(Outbox).where(
            Outbox.aggregate_id == aggregate_id,
            Outbox.event_type == event_type,
            Outbox.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    row = Outbox(
        aggregate=aggregate,
        aggregate_id=aggregate_id,
        event=event_type,
        event_type=event_type,
        idempotency_key=idempotency_key,
        payload=payload,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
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
) -> int:
    """Claim undispatched outbox events, release DB locks, then send wake-ups."""
    dialect_name = db.bind.dialect.name if db.bind is not None else ""
    stmt = (
        select(Outbox)
        .where(Outbox.dispatched_at.is_(None))
        .order_by(Outbox.created_at.asc())
        .limit(limit)
    )
    if dialect_name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
    else:
        stmt = stmt.with_for_update()

    rows = list(db.execute(stmt).scalars())
    if not rows:
        return 0

    now = datetime.now(timezone.utc)
    eager_mode = get_app_settings().celery_task_always_eager
    claimed: list[Outbox] = []
    for row in rows:
        dispatch_after_raw = (row.payload or {}).get("dispatch_after")
        if eager_mode and dispatch_after_raw:
            try:
                due_at = datetime.fromisoformat(str(dispatch_after_raw))
                if due_at.tzinfo is None:
                    due_at = due_at.replace(tzinfo=timezone.utc)
                if now < due_at:
                    continue
            except ValueError:
                pass
        row.dispatched_at = now
        claimed.append(row)
    if not claimed:
        db.rollback()
        return 0
    db.commit()

    dispatched = 0
    failed_ids = []
    for row in claimed:
        try:
            dispatcher(row)
            dispatched += 1
        except Exception:
            failed_ids.append(row.id)

    if failed_ids:
        for row in db.execute(select(Outbox).where(Outbox.id.in_(failed_ids))).scalars():
            row.dispatched_at = None
        db.commit()

    return dispatched
