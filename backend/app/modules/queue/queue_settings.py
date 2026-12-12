"""UI-editable queue controls: pause/resume, send speed, retries and sending hours.

Values stored in ``queue_settings`` override the .env defaults at runtime (no restart needed).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.models.queue_settings import QueueSettings

logger = logging.getLogger(__name__)

DEFAULT_RETRY_BASE_SECONDS = 15
DEFAULT_RETRY_MAX_SECONDS = 300
PAUSED_RECHECK_SECONDS = 60


@dataclass(frozen=True)
class EffectiveQueueSettings:
    paused: bool
    paused_reason: str | None
    paused_at: datetime | None
    pace_ms: int
    default_per_minute_limit: int
    default_daily_limit: int
    max_attempts: int
    retry_base_seconds: int
    retry_max_seconds: int
    window_enabled: bool
    window_start: str
    window_end: str
    window_tz: str
    auto_fix_emails: bool = True
    contact_telegram: str | None = None
    contact_whatsapp: str | None = None
    credits_note: str | None = None


def parse_hhmm(value: str) -> time:
    hh, mm = value.strip().split(":", 1)
    h, m = int(hh), int(mm)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"Invalid time '{value}', expected HH:MM.")
    return time(h, m)


def resolve_zone(name: str | None) -> ZoneInfo | timezone:
    try:
        return ZoneInfo((name or "").strip() or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def get_queue_settings_row(db: Session, *, create: bool = False) -> QueueSettings | None:
    row = db.execute(select(QueueSettings).limit(1)).scalar_one_or_none()
    if row is None and create:
        row = QueueSettings()
        db.add(row)
        db.flush()
    return row


def load_effective_queue_settings(db: Session) -> EffectiveQueueSettings:
    env = get_app_settings()
    row = get_queue_settings_row(db)

    def pick(attr: str, fallback: int) -> int:
        val = getattr(row, attr, None) if row is not None else None
        return int(val) if val is not None else int(fallback)

    return EffectiveQueueSettings(
        paused=bool(row.paused) if row is not None else False,
        paused_reason=row.paused_reason if row is not None else None,
        paused_at=row.paused_at if row is not None else None,
        pace_ms=pick("pace_ms", env.smtp_pace_ms),
        default_per_minute_limit=pick("default_per_minute_limit", env.default_per_minute_limit),
        default_daily_limit=pick("default_daily_limit", env.default_daily_limit),
        max_attempts=pick("max_attempts", env.default_max_attempts),
        retry_base_seconds=pick("retry_base_seconds", DEFAULT_RETRY_BASE_SECONDS),
        retry_max_seconds=pick("retry_max_seconds", DEFAULT_RETRY_MAX_SECONDS),
        window_enabled=bool(row.window_enabled) if row is not None else False,
        window_start=row.window_start if row is not None else "09:00",
        window_end=row.window_end if row is not None else "20:00",
        window_tz=row.window_tz if row is not None else "Asia/Kolkata",
        auto_fix_emails=bool(row.auto_fix_emails) if row is not None and row.auto_fix_emails is not None else True,
        contact_telegram=row.contact_telegram if row is not None else None,
        contact_whatsapp=row.contact_whatsapp if row is not None else None,
        credits_note=row.credits_note if row is not None else None,
    )


def send_window_state(
    eff: EffectiveQueueSettings, now_utc: datetime | None = None
) -> tuple[bool, datetime | None]:
    """Return (is_open, next_open_utc). next_open_utc is None while the window is open or disabled."""
    if not eff.window_enabled:
        return True, None
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    zone = resolve_zone(eff.window_tz)
    try:
        start, end = parse_hhmm(eff.window_start), parse_hhmm(eff.window_end)
    except ValueError:
        return True, None
    if start == end:  # 24h window
        return True, None

    local = now.astimezone(zone)
    t = local.time().replace(second=0, microsecond=0)
    if start < end:
        is_open = start <= t < end
    else:  # wraps past midnight, e.g. 22:00-06:00
        is_open = t >= start or t < end
    if is_open:
        return True, None

    candidate = datetime.combine(local.date(), start, tzinfo=zone)
    if candidate <= local:
        candidate = datetime.combine(local.date() + timedelta(days=1), start, tzinfo=zone)
    return False, candidate.astimezone(timezone.utc)


def queue_hold(
    db: Session, now_utc: datetime | None = None, eff: EffectiveQueueSettings | None = None
) -> tuple[bool, datetime | None, str | None]:
    """Is the queue on hold right now? Returns (held, resume_at_utc, reason)."""
    eff = eff or load_effective_queue_settings(db)
    now = now_utc or datetime.now(timezone.utc)
    if eff.paused:
        return True, now + timedelta(seconds=PAUSED_RECHECK_SECONDS), (
            "Queue paused" + (f": {eff.paused_reason}" if eff.paused_reason else "") + ". Resume it in Queue settings."
        )
    is_open, next_open = send_window_state(eff, now)
    if not is_open:
        return True, next_open, (
            f"Outside sending hours ({eff.window_start}-{eff.window_end} {eff.window_tz}); "
            f"waits until {next_open.isoformat() if next_open else 'the window opens'}."
        )
    return False, None, None


def compute_backoff(attempt_number: int, eff: EffectiveQueueSettings, jitter: float) -> float:
    base = min(float(eff.retry_max_seconds), float(eff.retry_base_seconds) * (2 ** max(0, attempt_number - 1)))
    return round(base + jitter, 2)


def release_held_jobs(db: Session, markers: tuple[str, ...], *, owner_id=None) -> int:
    """Jobs a worker put back (paused queue, sending hours, no credits) go out now instead of
    waiting for their re-check time. Optionally only one owner's jobs."""
    from sqlalchemy import or_, update

    from app.models.email_job import EmailJob
    from app.models.reliability import Outbox

    now = datetime.now(timezone.utc)
    stmt = select(EmailJob).where(
        EmailJob.state == "QUEUED",
        or_(*[EmailJob.error_detail.like(f"{m}%") for m in markers]),
    )
    if owner_id is not None:
        stmt = stmt.where(EmailJob.owner_id == owner_id)
    jobs = list(db.execute(stmt).scalars())
    if not jobs:
        return 0
    ids = [str(j.id) for j in jobs]
    db.execute(
        update(Outbox)
        .where(Outbox.aggregate_id.in_(ids), Outbox.status == "pending", Outbox.available_at > now)
        .values(available_at=now)
        .execution_options(synchronize_session=False)
    )
    for job in jobs:
        job.next_attempt_at = None
        job.error_detail = None
    db.commit()
    return len(jobs)
