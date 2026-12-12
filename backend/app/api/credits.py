"""A user's own prepaid credit balance and history."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.auth import owner_scope
from app.core.database import get_db
from app.models.user import CreditLedger, User
from app.modules.queue.queue_settings import get_queue_settings_row
from app.schemas.auth import CreditLedgerOut, CreditStatusOut
from app.services.credit_service import credit_status

router = APIRouter(prefix="/api/credits", tags=["credits"])


def status_for(db: Session, owner: User) -> CreditStatusOut:
    st = credit_status(db, owner.id)
    row = get_queue_settings_row(db)
    return CreditStatusOut(
        unlimited=st.unlimited,
        balance=st.balance,
        reserved=st.reserved,
        available=st.available,
        contact_telegram=(row.contact_telegram if row else None) or None,
        contact_whatsapp=(row.contact_whatsapp if row else None) or None,
        credits_note=(row.credits_note if row else None) or None,
    )


@router.get("/me", response_model=CreditStatusOut)
def my_credits(owner: User = Depends(owner_scope), db: Session = Depends(get_db)) -> CreditStatusOut:
    return status_for(db, owner)


@router.get("/ledger", response_model=list[CreditLedgerOut])
def my_ledger(
    limit: int = Query(default=100, ge=1, le=1000),
    owner: User = Depends(owner_scope),
    db: Session = Depends(get_db),
) -> list[CreditLedger]:
    return list(
        db.execute(
            select(CreditLedger)
            .where(CreditLedger.user_id == owner.id)
            .order_by(CreditLedger.created_at.desc())
            .limit(limit)
        ).scalars()
    )
