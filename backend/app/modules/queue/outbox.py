from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import select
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
    claimed_ids: list = []
    for row in rows:
        row.status = "dispatching"
        row.attempts = (row.attempts or 0) + 1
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

    if succeeded_ids:
        done_utc = datetime.now(timezone.utc)
        for row in db.execute(select(Outbox).where(Outbox.id.in_(succeeded_ids))).scalars():
            row.status = "dispatched"
            row.dispatched_at = done_utc

    if failed_ids:
        retry_at = datetime.now(timezone.utc)
        for row in db.execute(select(Outbox).where(Outbox.id.in_(failed_ids))).scalars():
            row.status = "pending"
            row.dispatched_at = None
            row.available_at = retry_at

    if succeeded_ids or failed_ids:
        db.commit()

    logger.info(
        "outbox_sweep_result selected=%d dispatched=%d failed=%d",
        len(claimed_rows),
        dispatched,
        len(failed_ids),
    )
    return dispatched
