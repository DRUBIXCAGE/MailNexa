"""User management. Superadmin only."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.auth import require_superadmin
from app.core.database import get_db
from app.core.tenancy import owned_models
from app.models.settings import Settings
from app.models.user import CreditLedger, User
from app.modules.queue.queue_settings import release_held_jobs
from app.services.credit_service import OUT_OF_CREDITS, adjust_credits
from app.schemas.auth import CreditAdjustIn, CreditLedgerOut, ResetPasswordIn, UserCreateIn, UserOut, UserUpdateIn
from app.services.auth_service import AuthError, create_user, revoke_user_sessions, set_password

router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(require_superadmin)])


def _get_editable(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The superadmin account can't be changed here. Use 'My account' to change your own password.",
        )
    return user


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db)) -> list[User]:
    return list(db.execute(select(User).order_by(User.role.desc(), User.created_at.asc())).scalars())


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def add_user(
    payload: UserCreateIn,
    db: Session = Depends(get_db),
    admin: User = Depends(require_superadmin),
) -> User:
    try:
        user = create_user(
            db,
            email=payload.email,
            name=payload.name,
            password=payload.password,
            must_change_password=payload.must_change_password,
            created_by=admin,
        )
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    db.refresh(user)
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, payload: UserUpdateIn, db: Session = Depends(get_db)) -> User:
    user = _get_editable(db, user_id)
    if payload.name is not None:
        user.name = payload.name.strip()[:200] or user.name
    if payload.is_active is not None:
        user.is_active = payload.is_active
        if not payload.is_active:
            revoke_user_sessions(db, user.id)
        else:
            user.locked_until = None
            user.failed_login_count = 0
    db.commit()
    db.refresh(user)
    return user


@router.post("/{user_id}/reset-password", response_model=UserOut)
def reset_password(user_id: uuid.UUID, payload: ResetPasswordIn, db: Session = Depends(get_db)) -> User:
    user = _get_editable(db, user_id)
    try:
        set_password(db, user, payload.new_password, must_change=payload.must_change_password)
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    revoke_user_sessions(db, user.id)
    db.commit()
    db.refresh(user)
    return user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    user = _get_editable(db, user_id)
    owned = sum(
        db.execute(select(func.count()).select_from(model).where(model.owner_id == user.id)).scalar_one()
        for model in owned_models()
        if model.__name__ != "Settings"
    )
    if owned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This user has orders, SMTP accounts or other data. Disable the user instead, so the data is kept.",
        )
    db.execute(delete(Settings).where(Settings.owner_id == user.id))
    revoke_user_sessions(db, user.id)
    db.delete(user)
    db.commit()


@router.post("/{user_id}/credits", response_model=UserOut)
def adjust_user_credits(
    user_id: uuid.UUID,
    payload: CreditAdjustIn,
    db: Session = Depends(get_db),
    admin: User = Depends(require_superadmin),
) -> User:
    """Add prepaid credits (positive) or correct a mistake (negative)."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    try:
        adjust_credits(db, user, payload.delta, note=payload.note, by=admin)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    if payload.delta > 0:
        # Mail that was waiting for credits goes out now.
        release_held_jobs(db, (OUT_OF_CREDITS,), owner_id=user.id)
    db.refresh(user)
    return user


@router.get("/{user_id}/credits/ledger", response_model=list[CreditLedgerOut])
def user_credit_ledger(user_id: uuid.UUID, limit: int = 200, db: Session = Depends(get_db)) -> list[CreditLedger]:
    return list(
        db.execute(
            select(CreditLedger)
            .where(CreditLedger.user_id == user_id)
            .order_by(CreditLedger.created_at.desc())
            .limit(max(1, min(limit, 1000)))
        ).scalars()
    )
