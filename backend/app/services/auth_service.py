"""Users, password hashing and login sessions.

Passwords: scrypt (stdlib) with a per-password random salt.
Sessions: random 256-bit token in an httpOnly cookie; only its sha256 is stored.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.models.user import ROLE_SUPERADMIN, ROLE_USER, User, UserSession

logger = logging.getLogger(__name__)

SESSION_COOKIE = "mailnexa_session"
MIN_PASSWORD_LENGTH = 10
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _SCRYPT_LEN = 2**14, 8, 1, 64
_SESSION_REFRESH_EVERY = timedelta(minutes=10)


class AuthError(ValueError):
    """A login/user-management problem that is safe to show to the person."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
        dklen=_SCRYPT_LEN, maxmem=64 * 1024 * 1024,
    )
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
            dklen=len(expected), maxmem=64 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


_DUMMY_HASH = hash_password(secrets.token_hex(16))


def password_problem(password: str, *, email: str = "") -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > 256:
        return "Password is too long (max 256 characters)."
    if password.strip() != password:
        return "Password cannot start or end with a space."
    if email and password.lower() == email.lower():
        return "Password cannot be the same as the email address."
    if len(set(password)) < 4:
        return "Password is too simple."
    return None


def normalize_login_email(raw: str) -> str:
    try:
        return validate_email((raw or "").strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise AuthError(f"Invalid email address: {exc}") from exc


# ---------------------------------------------------------------- sessions

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: Session, user: User, *, ip: str | None, user_agent: str | None) -> str:
    settings = get_app_settings()
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=_token_hash(token),
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=settings.session_ttl_hours),
            ip_address=(ip or "")[:64] or None,
            user_agent=(user_agent or "")[:300] or None,
        )
    )
    # Housekeeping: drop this user's expired sessions.
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at < now))
    return token


def resolve_session(db: Session, token: str | None) -> tuple[User, UserSession] | None:
    if not token or len(token) > 200:
        return None
    sess = db.execute(select(UserSession).where(UserSession.token_hash == _token_hash(token))).scalar_one_or_none()
    if sess is None:
        return None
    now = _utcnow()
    if _aware(sess.expires_at) <= now:
        db.delete(sess)
        db.commit()
        return None
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        return None
    # Sliding expiry while the person keeps using the app (written at most every 10 minutes).
    if now - _aware(sess.last_seen_at) >= _SESSION_REFRESH_EVERY:
        sess.last_seen_at = now
        sess.expires_at = now + timedelta(hours=get_app_settings().session_ttl_hours)
        db.commit()
    return user, sess


def revoke_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


def revoke_user_sessions(db: Session, user_id: uuid.UUID, *, keep_session_id: uuid.UUID | None = None) -> None:
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if keep_session_id is not None:
        stmt = stmt.where(UserSession.id != keep_session_id)
    db.execute(stmt)


# ---------------------------------------------------------------- login

def authenticate(db: Session, email: str, password: str) -> User:
    """Return the user or raise AuthError with a generic message."""
    settings = get_app_settings()
    generic = "Incorrect email or password."
    try:
        norm = normalize_login_email(email)
    except AuthError:
        verify_password(password, _DUMMY_HASH)
        raise AuthError(generic)

    user = db.execute(select(User).where(User.email == norm)).scalar_one_or_none()
    if user is None:
        verify_password(password, _DUMMY_HASH)  # keep timing similar for unknown emails
        raise AuthError(generic)

    now = _utcnow()
    locked_until = _aware(user.locked_until)
    if locked_until is not None and locked_until > now:
        minutes = max(1, int((locked_until - now).total_seconds() // 60) + 1)
        raise AuthError(f"Too many wrong passwords. Try again in {minutes} minute(s).")

    if not verify_password(password, user.password_hash):
        user.failed_login_count = (user.failed_login_count or 0) + 1
        if user.failed_login_count >= settings.login_max_failures:
            user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
            user.failed_login_count = 0
            logger.warning("login_locked user_id=%s minutes=%s", user.id, settings.login_lock_minutes)
        db.commit()
        raise AuthError(generic)

    if not user.is_active:
        raise AuthError("This account is disabled. Ask the administrator to enable it.")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    return user


# ---------------------------------------------------------------- users

def get_superadmin(db: Session) -> User | None:
    return db.execute(select(User).where(User.role == ROLE_SUPERADMIN)).scalar_one_or_none()


def create_user(
    db: Session,
    *,
    email: str,
    name: str,
    password: str,
    role: str = ROLE_USER,
    must_change_password: bool = True,
    created_by: User | None = None,
) -> User:
    norm = normalize_login_email(email)
    problem = password_problem(password, email=norm)
    if problem:
        raise AuthError(problem)
    if role not in (ROLE_USER, ROLE_SUPERADMIN):
        raise AuthError("Unknown role.")
    if role == ROLE_SUPERADMIN and get_superadmin(db) is not None:
        raise AuthError("A superadmin already exists. There can only be one.")
    if db.execute(select(func.count()).select_from(User).where(User.email == norm)).scalar_one():
        raise AuthError("A user with this email already exists.")
    user = User(
        email=norm,
        name=(name or "").strip()[:200] or norm.split("@", 1)[0],
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        must_change_password=must_change_password,
        created_by_id=created_by.id if created_by else None,
    )
    db.add(user)
    db.flush()
    return user


def set_password(db: Session, user: User, new_password: str, *, must_change: bool) -> None:
    problem = password_problem(new_password, email=user.email)
    if problem:
        raise AuthError(problem)
    user.password_hash = hash_password(new_password)
    user.must_change_password = must_change
    user.failed_login_count = 0
    user.locked_until = None


def ensure_superadmin_from_env(db: Session) -> str:
    """Create the single superadmin from SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD if none exists.

    Never overwrites an existing superadmin. Returns a short status word for logging.
    """
    existing_admin = get_superadmin(db)
    if existing_admin is not None:
        claim_unowned_rows(db, existing_admin.id)
        return "exists"
    settings = get_app_settings()
    email, password = settings.superadmin_email.strip(), settings.superadmin_password
    if not email or not password:
        logger.warning(
            "No superadmin yet. Set SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD in .env and restart the backend."
        )
        return "missing_env"
    try:
        existing = db.execute(select(User).where(User.email == normalize_login_email(email))).scalar_one_or_none()
        if existing is not None:
            existing.role = ROLE_SUPERADMIN
            existing.is_active = True
            db.commit()
            claim_unowned_rows(db, existing.id)
            logger.info("superadmin_promoted user_id=%s", existing.id)
            return "promoted"
        create_user(
            db, email=email, name=settings.superadmin_name, password=password,
            role=ROLE_SUPERADMIN, must_change_password=False,
        )
        db.commit()
    except AuthError as exc:
        db.rollback()
        logger.error("Superadmin from .env was not created: %s", exc)
        return "invalid_env"
    admin = get_superadmin(db)
    if admin is not None:
        claim_unowned_rows(db, admin.id)
    logger.info("superadmin_created email=%s", normalize_login_email(email))
    return "created"


def claim_unowned_rows(db: Session, owner_id: uuid.UUID) -> int:
    """Give rows without an owner (data from before the login system) to the superadmin."""
    from sqlalchemy import update

    from app.core.tenancy import owned_models

    total = 0
    for model in owned_models():
        res = db.execute(update(model).where(model.owner_id.is_(None)).values(owner_id=owner_id))
        total += res.rowcount or 0
    db.commit()
    if total:
        logger.info("claimed_unowned_rows owner_id=%s rows=%s", owner_id, total)
    return total
