from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.reliability import Suppression, SuppressionAuditLog


def normalize_email(address: str) -> str:
    return address.strip().lower()


def is_suppressed(db: Session, address: str) -> Suppression | None:
    norm = normalize_email(address)
    if not norm:
        return None
    return db.execute(select(Suppression).where(Suppression.address == norm)).scalar_one_or_none()


def add_suppression(
    db: Session,
    *,
    address: str,
    reason: str,
    actor: str = "system",
    detail: str | None = None,
) -> tuple[Suppression, bool]:
    """Idempotently add an address to suppressions and record an audit log entry."""
    norm = normalize_email(address)
    existing = db.execute(select(Suppression).where(Suppression.address == norm)).scalar_one_or_none()
    if existing is not None:
        return existing, False

    entry = Suppression(
        address=norm,
        reason=reason,
        detail=detail,
        created_by=actor,
    )
    db.add(entry)
    db.add(
        SuppressionAuditLog(
            address=norm,
            action="ADDED",
            reason=reason,
            actor=actor,
            detail=detail,
        )
    )
    db.flush()
    return entry, True


def remove_suppression(
    db: Session,
    *,
    address: str,
    actor: str = "owner",
    detail: str | None = None,
) -> bool:
    norm = normalize_email(address)
    existing = db.execute(select(Suppression).where(Suppression.address == norm)).scalar_one_or_none()
    if existing is None:
        return False

    prior_reason = existing.reason
    db.delete(existing)
    db.add(
        SuppressionAuditLog(
            address=norm,
            action="REMOVED",
            reason=prior_reason,
            actor=actor,
            detail=detail or "Manual override removal",
        )
    )
    db.flush()
    return True
