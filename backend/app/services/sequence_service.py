from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.tenancy import OWNER_KEY, SUPERADMIN_KEY

from app.models.sequence import Sequence


def current_period_year() -> str:
    return str(datetime.now(timezone.utc).year)


def next_sequence_value(db: Session, scope: str, period: str | None = None) -> int:
    """Return the next concurrency-safe integer for (scope, period) using row-level locking."""
    resolved_period = period or current_period_year()
    dialect_name = db.bind.dialect.name if db.bind is not None else ""

    if dialect_name == "postgresql":
        stmt = (
            pg_insert(Sequence)
            .values(scope=scope, period=resolved_period, last_value=0)
            .on_conflict_do_nothing(index_elements=["scope", "period"])
        )
        db.execute(stmt)
        seq = db.execute(
            select(Sequence)
            .where(Sequence.scope == scope, Sequence.period == resolved_period)
            .with_for_update()
        ).scalar_one()
    else:
        seq = db.execute(
            select(Sequence)
            .where(Sequence.scope == scope, Sequence.period == resolved_period)
            .with_for_update()
        ).scalar_one_or_none()
        if seq is None:
            try:
                with db.begin_nested():
                    seq = Sequence(scope=scope, period=resolved_period, last_value=0)
                    db.add(seq)
                    db.flush()
            except IntegrityError:
                seq = db.execute(
                    select(Sequence)
                    .where(Sequence.scope == scope, Sequence.period == resolved_period)
                    .with_for_update()
                ).scalar_one()

    seq.last_value += 1
    db.flush()
    return seq.last_value


def _owner_scope(db: Session, base: str) -> str:
    """Each user numbers their own orders/invoices; the superadmin keeps the original counters."""
    owner = db.info.get(OWNER_KEY)
    if owner is None or db.info.get(SUPERADMIN_KEY):
        return base
    return f"{base}:{owner}"


def next_order_number(db: Session, period: str | None = None) -> str:
    resolved_period = period or current_period_year()
    value = next_sequence_value(db, scope=_owner_scope(db, "order"), period=resolved_period)
    return f"ORD-{resolved_period}-{value:06d}"


def next_invoice_number(db: Session, period: str | None = None) -> str:
    resolved_period = period or current_period_year()
    value = next_sequence_value(db, scope=_owner_scope(db, "invoice"), period=resolved_period)
    return f"INV-{resolved_period}-{value:06d}"
