"""FastAPI dependencies that require a logged-in user (or the superadmin)."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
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
