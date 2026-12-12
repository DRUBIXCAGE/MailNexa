"""Login, logout, current user and own password change."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, get_session_context
from app.core.config import get_app_settings
from app.core.database import get_db
from app.models.user import User, UserSession
from app.schemas.auth import AuthStatusOut, ChangePasswordIn, LoginIn, UserOut
from app.services.auth_service import (
    SESSION_COOKIE,
    AuthError,
    authenticate,
    create_session,
    get_superadmin,
    revoke_session,
    revoke_user_sessions,
    set_password,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _client_ip(request: Request) -> str | None:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def _set_cookie(response: Response, token: str) -> None:
    settings = get_app_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


@router.get("/status", response_model=AuthStatusOut)
def auth_status(db: Session = Depends(get_db)) -> AuthStatusOut:
    return AuthStatusOut(setup_required=get_superadmin(db) is None)


@router.post("/login", response_model=UserOut)
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> User:
    try:
        user = authenticate(db, payload.email, payload.password)
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    # Replace any session cookie the browser already had.
    revoke_session(db, request.cookies.get(SESSION_COOKIE))
    token = create_session(db, user, ip=_client_ip(request), user_agent=request.headers.get("user-agent"))
    db.commit()
    db.refresh(user)
    _set_cookie(response, token)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> Response:
    revoke_session(db, request.cookies.get(SESSION_COOKIE))
    db.commit()
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user


@router.post("/change-password", response_model=UserOut)
def change_password(
    payload: ChangePasswordIn,
    ctx: tuple[User, UserSession] = Depends(get_session_context),
    db: Session = Depends(get_db),
) -> User:
    user, sess = ctx
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a different password.")
    try:
        set_password(db, user, payload.new_password, must_change=False)
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    # Sign out every other device; keep this one.
    revoke_user_sessions(db, user.id, keep_session_id=sess.id)
    db.commit()
    db.refresh(user)
    return user
