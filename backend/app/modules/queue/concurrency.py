from __future__ import annotations

import logging
import random
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator

import redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.models.smtp_account import AccountAuditLog, SmtpAccount

logger = logging.getLogger(__name__)

# Atomic minute + day check-and-increment Lua script for Redis.
# KEYS[1] = rl:{account_id}:min:{epoch_minute}
# KEYS[2] = rl:{account_id}:day:{yyyy-mm-dd}
# ARGV[1] = per_minute_limit
# ARGV[2] = daily_limit
# Returns: {allowed (1|0), reason_code ('ok'|'minute'|'day')}
_TOKEN_BUCKET_LUA = """
local min_key = KEYS[1]
local day_key = KEYS[2]
local min_limit = tonumber(ARGV[1])
local day_limit = tonumber(ARGV[2])

local min_val = tonumber(redis.call('GET', min_key) or '0')
if min_val >= min_limit then
    return {0, 'minute'}
end

local day_val = tonumber(redis.call('GET', day_key) or '0')
if day_val >= day_limit then
    return {0, 'day'}
end

local new_min = redis.call('INCR', min_key)
if new_min == 1 then
    redis.call('EXPIRE', min_key, 60)
end

local new_day = redis.call('INCR', day_key)
if new_day == 1 then
    redis.call('EXPIRE', day_key, 86400)
end

return {1, 'ok'}
"""

_RELEASE_SEM_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

# In-process thread-safe fallbacks used only when Redis is unavailable (e.g. unit tests without Redis).
_LOCAL_LOCK = threading.Lock()
_LOCAL_MIN_COUNTS: dict[str, int] = {}
_LOCAL_DAY_COUNTS: dict[str, int] = {}
_LOCAL_PACE_UNTIL: dict[str, float] = {}
_LOCAL_CB_FAILURES: dict[str, int] = {}
_LOCAL_CB_OPEN_UNTIL: dict[str, datetime] = {}

_LOCAL_RENDER_SEM_LOCK = threading.Lock()
_LOCAL_RENDER_SEMS: dict[int, threading.BoundedSemaphore] = {}


def reset_local_concurrency_state() -> None:
    """Clear in-process fallback state (primarily for isolated tests)."""
    with _LOCAL_LOCK:
        _LOCAL_MIN_COUNTS.clear()
        _LOCAL_DAY_COUNTS.clear()
        _LOCAL_PACE_UNTIL.clear()
        _LOCAL_CB_FAILURES.clear()
        _LOCAL_CB_OPEN_UNTIL.clear()


def _get_redis_client() -> redis.Redis | None:
    app_settings = get_app_settings()
    try:
        client = redis.Redis.from_url(
            app_settings.redis_url,
            socket_connect_timeout=0.35,
            socket_timeout=0.5,
            decode_responses=True,
        )
        client.ping()
        return client
    except Exception:
        return None


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def try_acquire_token_bucket(
    account_id: uuid.UUID,
    *,
    per_minute_limit: int,
    daily_limit: int,
    now_utc: datetime | None = None,
    redis_client: redis.Redis | None = None,
) -> tuple[bool, datetime | None, str | None]:
    """Atomically check and increment minute + day counters in Redis (with local fallback).

    Returns (allowed, reset_at_utc_if_blocked, block_reason).
    """
    now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    epoch_min = int(now.timestamp() // 60)
    day_str = now.strftime("%Y-%m-%d")
    min_key = f"rl:{account_id}:min:{epoch_min}"
    day_key = f"rl:{account_id}:day:{day_str}"

    next_min_reset = datetime.fromtimestamp((epoch_min + 1) * 60 + 1, tz=timezone.utc)
    next_day_reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)

    client = redis_client if redis_client is not None else _get_redis_client()
    if client is not None:
        try:
            res = client.eval(_TOKEN_BUCKET_LUA, 2, min_key, day_key, int(per_minute_limit), int(daily_limit))
            allowed = int(res[0]) == 1
            code = str(res[1])
            if allowed:
                return True, None, None
            if code == "day":
                return False, next_day_reset, f"Daily limit reached ({daily_limit}/day). Deferred to next UTC day."
            return False, next_min_reset, f"Per-minute limit reached ({per_minute_limit}/min). Deferred to next minute window."
        except Exception:
            if redis_client is not None:
                raise
        finally:
            if redis_client is None:
                try:
                    client.close()
                except Exception:
                    pass

    # In-process fallback when Redis is offline
    with _LOCAL_LOCK:
        # Prune stale local minute buckets
        for k in list(_LOCAL_MIN_COUNTS.keys()):
            if not k.endswith(f":{epoch_min}"):
                _LOCAL_MIN_COUNTS.pop(k, None)
        cur_min = _LOCAL_MIN_COUNTS.get(min_key, 0)
        if cur_min >= per_minute_limit:
            return False, next_min_reset, f"Per-minute limit reached ({per_minute_limit}/min). Deferred to next minute window."
        cur_day = _LOCAL_DAY_COUNTS.get(day_key, 0)
        if cur_day >= daily_limit:
            return False, next_day_reset, f"Daily limit reached ({daily_limit}/day). Deferred to next UTC day."
        _LOCAL_MIN_COUNTS[min_key] = cur_min + 1
        _LOCAL_DAY_COUNTS[day_key] = cur_day + 1
        return True, None, None


def try_acquire_account_pace(
    account_id: uuid.UUID,
    *,
    pace_ms: int | None = None,
    now_utc: datetime | None = None,
    redis_client: redis.Redis | None = None,
) -> tuple[bool, datetime | None]:
    """Enforce minimum interval between consecutive sends on an account via Redis SET NX PX."""
    resolved_pace = get_app_settings().smtp_pace_ms if pace_ms is None else pace_ms
    if resolved_pace <= 0:
        return True, None

    now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    pace_key = f"pace:{account_id}"
    client = redis_client if redis_client is not None else _get_redis_client()
    if client is not None:
        try:
            acquired = bool(client.set(pace_key, "1", nx=True, px=int(resolved_pace)))
            if acquired:
                return True, None
            pttl = client.pttl(pace_key)
            wait_ms = max(50, int(pttl) if isinstance(pttl, int) and pttl > 0 else int(resolved_pace))
            return False, now + timedelta(milliseconds=wait_ms)
        except Exception:
            if redis_client is not None:
                raise
        finally:
            if redis_client is None:
                try:
                    client.close()
                except Exception:
                    pass

    now_mono = time.monotonic()
    with _LOCAL_LOCK:
        until = _LOCAL_PACE_UNTIL.get(pace_key, 0.0)
        if now_mono < until:
            wait_ms = max(50, int((until - now_mono) * 1000))
            return False, now + timedelta(milliseconds=wait_ms)
        _LOCAL_PACE_UNTIL[pace_key] = now_mono + (resolved_pace / 1000.0)
        return True, None


def is_circuit_open(
    account: SmtpAccount,
    *,
    now_utc: datetime | None = None,
    redis_client: redis.Redis | None = None,
) -> tuple[bool, datetime | None]:
    now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    cd = _ensure_utc(getattr(account, "cooldown_until", None))
    if cd is not None and now < cd:
        return True, cd

    key = f"cb_open:{account.id}"
    client = redis_client if redis_client is not None else _get_redis_client()
    if client is not None:
        try:
            ttl = client.ttl(key)
            if isinstance(ttl, int) and ttl > 0:
                return True, now + timedelta(seconds=ttl)
        except Exception:
            pass
        finally:
            if redis_client is None:
                try:
                    client.close()
                except Exception:
                    pass
    else:
        with _LOCAL_LOCK:
            local_cd = _LOCAL_CB_OPEN_UNTIL.get(str(account.id))
            if local_cd is not None and now < local_cd:
                return True, local_cd

    return False, None


def record_account_failure(
    db: Session,
    account_id: uuid.UUID,
    *,
    reason: str = "",
    redis_client: redis.Redis | None = None,
) -> tuple[bool, datetime | None]:
    """Increment consecutive failure counter; open circuit breaker with exponential backoff at threshold."""
    app_settings = get_app_settings()
    threshold = app_settings.cb_failure_threshold
    now = datetime.now(timezone.utc)
    cb_key = f"cb:{account_id}"

    failures: int | None = None
    client = redis_client if redis_client is not None else _get_redis_client()
    if client is not None:
        try:
            failures = int(client.incr(cb_key))
            client.expire(cb_key, app_settings.cb_max_backoff_seconds * 2)
        except Exception:
            failures = None

    account = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id).with_for_update()).scalar_one_or_none()
    if account is None:
        if client is not None and redis_client is None:
            client.close()
        return False, None

    db_failures = (account.consecutive_failures or 0) + 1
    effective_failures = max(failures or 0, db_failures)
    account.consecutive_failures = effective_failures

    tripped = effective_failures >= threshold
    cooldown_until: datetime | None = None
    if tripped:
        exponent = max(0, effective_failures - threshold)
        backoff_s = min(
            app_settings.cb_max_backoff_seconds,
            app_settings.cb_base_backoff_seconds * (2 ** exponent),
        )
        cooldown_until = now + timedelta(seconds=backoff_s)
        account.cooldown_until = cooldown_until
        account.cooling_until = cooldown_until
        account.status = "COOLING"
        account.paused_reason = (
            f"Circuit breaker open after {effective_failures} consecutive failure(s): "
            f"{(reason or 'SMTP error')[:300]}"
        )
        db.add(
            AccountAuditLog(
                account_id=account.id,
                account_label=f"{account.name} ({account.sender_email})",
                action="CIRCUIT_BREAKER_OPEN",
                detail=f"Failures={effective_failures}, backoff={backoff_s}s, until={cooldown_until.isoformat()}. {reason[:200]}",
            )
        )
        logger.warning(
            "circuit_breaker_tripped account_id=%s domain=%s consecutive_failures=%d backoff_seconds=%d cooldown_until=%s",
            account.id,
            account.sender_domain,
            effective_failures,
            backoff_s,
            cooldown_until.isoformat(),
        )
        if client is not None:
            try:
                client.set(f"cb_open:{account.id}", "1", ex=int(backoff_s))
            except Exception:
                pass
        else:
            with _LOCAL_LOCK:
                _LOCAL_CB_OPEN_UNTIL[str(account.id)] = cooldown_until

    db.flush()
    if client is not None and redis_client is None:
        try:
            client.close()
        except Exception:
            pass
    return tripped, cooldown_until


def record_account_success(
    db: Session,
    account_id: uuid.UUID,
    *,
    redis_client: redis.Redis | None = None,
) -> None:
    """Reset consecutive failure counter and update LRU timestamp after successful SMTP handoff."""
    now = datetime.now(timezone.utc)
    client = redis_client if redis_client is not None else _get_redis_client()
    if client is not None:
        try:
            client.delete(f"cb:{account_id}", f"cb_open:{account_id}")
        except Exception:
            pass
        finally:
            if redis_client is None:
                try:
                    client.close()
                except Exception:
                    pass
    else:
        with _LOCAL_LOCK:
            _LOCAL_CB_FAILURES.pop(str(account_id), None)
            _LOCAL_CB_OPEN_UNTIL.pop(str(account_id), None)

    account = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id).with_for_update()).scalar_one_or_none()
    if account is not None:
        account.consecutive_failures = 0
        account.last_used_at = now
        if account.status == "COOLING":
            account.status = "ACTIVE"
            account.cooldown_until = None
            account.cooling_until = None
            account.paused_reason = None
        else:
            account.cooldown_until = None
        db.flush()


def resolve_sending_pool_candidates(
    db: Session,
    *,
    sending_domain: str,
    client_key: str = "",
    preferred_account_id: uuid.UUID | None = None,
) -> list[SmtpAccount]:
    """Return non-PAUSED SMTP accounts strictly within (client_key, sending_domain), ordered LRU."""
    norm_domain = sending_domain.strip().lower()
    norm_client = (client_key or "").strip()
    stmt = (
        select(SmtpAccount)
        .where(
            SmtpAccount.sender_domain == norm_domain,
            SmtpAccount.status != "PAUSED",
        )
        .order_by(SmtpAccount.last_used_at.asc().nullsfirst(), SmtpAccount.created_at.asc(), SmtpAccount.id.asc())
    )
    if norm_client:
        stmt = stmt.where(SmtpAccount.client_key == norm_client)

    candidates = list(db.execute(stmt).scalars())
    if preferred_account_id is not None and len(candidates) > 1:
        # Keep LRU order, preferring unused accounts first; tie-break preferred first
        candidates.sort(
            key=lambda a: (
                0 if a.last_used_at is None else 1,
                (_ensure_utc(a.last_used_at) or datetime.min.replace(tzinfo=timezone.utc)).timestamp(),
                0 if a.id == preferred_account_id else 1,
                str(a.id),
            )
        )
    return candidates


def select_account_from_pool(
    db: Session,
    *,
    sending_domain: str,
    client_key: str = "",
    preferred_account_id: uuid.UUID | None = None,
    now_utc: datetime | None = None,
    redis_client: redis.Redis | None = None,
    pace_ms: int | None = None,
) -> tuple[SmtpAccount | None, datetime | None, str | None]:
    """Select an eligible account from the job's same-domain/client pool checking CB -> pace -> bucket.

    Returns (selected_account, earliest_retry_utc, defer_reason).
    NEVER selects an account on a different domain.
    """
    now = _ensure_utc(now_utc) or datetime.now(timezone.utc)
    app_settings = get_app_settings()
    candidates = resolve_sending_pool_candidates(
        db,
        sending_domain=sending_domain,
        client_key=client_key,
        preferred_account_id=preferred_account_id,
    )
    if not candidates:
        return None, None, f"No active SMTP accounts available for domain '{sending_domain}'."

    earliest_retry: datetime | None = None
    last_reason: str | None = None

    def _track_retry(candidate_dt: datetime | None, reason: str) -> None:
        nonlocal earliest_retry, last_reason
        last_reason = reason
        if candidate_dt is None:
            return
        dt_utc = _ensure_utc(candidate_dt)
        if dt_utc is not None and (earliest_retry is None or dt_utc < earliest_retry):
            earliest_retry = dt_utc

    for acct in candidates:
        # Hard guardrail: never route across sending domains
        if (acct.sender_domain or "").strip().lower() != sending_domain.strip().lower():
            continue

        # 1. Circuit breaker / cooling window
        cb_open, cb_until = is_circuit_open(acct, now_utc=now, redis_client=redis_client)
        if cb_open:
            _track_retry(cb_until, acct.paused_reason or f"Account '{acct.name}' cooling down until {cb_until}.")
            continue

        # 2. Per-account minimum inter-send pace
        paced, pace_until = try_acquire_account_pace(
            acct.id,
            pace_ms=app_settings.smtp_pace_ms if pace_ms is None else pace_ms,
            now_utc=now,
            redis_client=redis_client,
        )
        if not paced:
            _track_retry(pace_until, f"Account '{acct.name}' pacing interval active.")
            continue

        # 3. Atomic minute + day token bucket
        allowed, reset_at, limit_reason = try_acquire_token_bucket(
            acct.id,
            per_minute_limit=acct.per_minute_limit,
            daily_limit=acct.daily_limit,
            now_utc=now,
            redis_client=redis_client,
        )
        if not allowed:
            _track_retry(reset_at, limit_reason or "Account rate limit exhausted.")
            continue

        return acct, None, None

    fallback_dt = earliest_retry or (now + timedelta(seconds=5))
    return None, fallback_dt, last_reason or "All accounts in pool are currently cooling or rate-limited."


@contextmanager
def acquire_render_slot(
    *,
    max_concurrent: int | None = None,
    acquire_timeout_seconds: float = 90.0,
) -> Iterator[None]:
    """Global semaphore capping simultaneous heavy PDF renders (e.g. Chromium 200-DPI) to prevent OOM."""
    limit = max(1, max_concurrent or get_app_settings().render_concurrency)
    client = _get_redis_client()

    if client is not None:
        token = uuid.uuid4().hex
        acquired_key: str | None = None
        deadline = time.monotonic() + max(5.0, acquire_timeout_seconds)
        try:
            while True:
                for slot_idx in range(limit):
                    key = f"render_sem:{slot_idx}"
                    try:
                        if client.set(key, token, nx=True, px=120_000):
                            acquired_key = key
                            break
                    except Exception:
                        acquired_key = None
                        break
                if acquired_key is not None:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out waiting for PDF render concurrency slot (limit={limit})."
                    )
                time.sleep(random.uniform(0.05, 0.15))

            yield
        finally:
            if acquired_key is not None:
                try:
                    client.eval(_RELEASE_SEM_LUA, 1, acquired_key, token)
                except Exception:
                    pass
            try:
                client.close()
            except Exception:
                pass
        return

    with _LOCAL_RENDER_SEM_LOCK:
        sem = _LOCAL_RENDER_SEMS.get(limit)
        if sem is None:
            sem = threading.BoundedSemaphore(limit)
            _LOCAL_RENDER_SEMS[limit] = sem

    ok = sem.acquire(timeout=max(5.0, acquire_timeout_seconds))
    if not ok:
        raise TimeoutError(f"Timed out waiting for local PDF render concurrency slot (limit={limit}).")
    try:
        yield
    finally:
        sem.release()
