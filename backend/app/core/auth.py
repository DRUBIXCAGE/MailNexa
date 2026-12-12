"""FastAPI dependencies that require a logged-in user (or the superadmin)."""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.tenancy import set_owner_scope
from app.models.user import User, UserSession
from app.services.auth_service import SESSION_COOKIE, resolve_session


def get_session_context(request: Request, db: Session = Depends(get_db)) -> tuple[User, UserSession]:
    found = resolve_session(db, request.cookies.get(SESSION_COOKIE))
    if found is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Please log in.")
    request.state.user = found[0]
    return found


def get_current_user(ctx: tuple[User, UserSession] = Depends(get_session_context)) -> User:
    """Any logged-in user, even one that still has to change a temporary password."""
    return ctx[0]


def require_user(user: User = Depends(get_current_user)) -> User:
    """Logged-in user who may use the app (temporary password already changed)."""
    if user.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="password_change_required",
        )
    return user


def require_superadmin(user: User = Depends(require_user)) -> User:
    if not user.is_superadmin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the superadmin can do this.")
    return user


VIEW_AS_HEADER = "x-mailnexa-view-as"


def owner_scope(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> User:
    """Limit this request's database session to one owner's data.

    Users always see their own data. The superadmin sees their own too, or a chosen user's
    when the app sends the "view as" header (for support); new rows then belong to that user.
    """
    owner = user
    if user.is_superadmin:
        raw = (request.headers.get(VIEW_AS_HEADER) or "").strip()
        if raw:
            try:
                target = db.get(User, uuid.UUID(raw))
            except ValueError:
                target = None
            if target is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The user you are viewing no longer exists.")
            owner = target
    set_owner_scope(db, owner.id, is_superadmin=owner.is_superadmin)
    request.state.owner = owner
    return owner
