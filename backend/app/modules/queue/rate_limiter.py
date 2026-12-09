from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.reliability import RateLimit

DEFAULT_CONNECTION_CONFIG = {"tokens_per_minute": 60, "burst": 10}
DEFAULT_DOMAIN_CONFIG = {"tokens_per_minute": 30, "burst": 8}
PROVIDER_DOMAIN_DEFAULTS: dict[str, dict[str, int]] = {
    "gmail.com": {"tokens_per_minute": 20, "burst": 5},
    "googlemail.com": {"tokens_per_minute": 20, "burst": 5},
    "outlook.com": {"tokens_per_minute": 20, "burst": 5},
    "hotmail.com": {"tokens_per_minute": 20, "burst": 5},
    "live.com": {"tokens_per_minute": 20, "burst": 5},
    "yahoo.com": {"tokens_per_minute": 15, "burst": 4},
}


def _get_or_create_bucket(
    db: Session,
    *,
    scope: str,
    key: str,
    default_config: dict[str, int],
) -> RateLimit:
    row = (
        db.execute(
            select(RateLimit)
            .where(RateLimit.scope == scope, RateLimit.key == key)
            .with_for_update()
        )
        .scalar_one_or_none()
    )
    if row is not None:
        return row

    try:
        with db.begin_nested():
            row = RateLimit(
                scope=scope,
                key=key,
                config=default_config,
                tokens=Decimal(str(default_config["burst"])),
                last_refill_at=datetime.now(timezone.utc),
            )
            db.add(row)
            db.flush()
            return row
    except IntegrityError:
        return (
            db.execute(
                select(RateLimit)
                .where(RateLimit.scope == scope, RateLimit.key == key)
                .with_for_update()
            )
            .scalar_one()
        )


def _consume_from_bucket(bucket: RateLimit, now: datetime) -> tuple[bool, float]:
    cfg = bucket.config or {}
    rate_per_min = max(1, int(cfg.get("tokens_per_minute", 30)))
    burst = max(1, int(cfg.get("burst", 5)))

    last_refill = bucket.last_refill_at
    if last_refill.tzinfo is None:
        last_refill = last_refill.replace(tzinfo=timezone.utc)

    elapsed = max(0.0, (now - last_refill).total_seconds())
    refill_per_sec = Decimal(rate_per_min) / Decimal("60")
    replenished = Decimal(str(bucket.tokens)) + (Decimal(str(elapsed)) * refill_per_sec)
    current_tokens = min(Decimal(burst), replenished)

    bucket.last_refill_at = now
    if current_tokens >= Decimal("1"):
        bucket.tokens = (current_tokens - Decimal("1")).quantize(Decimal("0.0001"))
        return True, 0.0

    bucket.tokens = current_tokens.quantize(Decimal("0.0001"))
    missing = Decimal("1") - current_tokens
    wait_seconds = float(missing / refill_per_sec)
    return False, max(1.0, round(wait_seconds, 2))


def acquire_send_tokens(db: Session, recipient_email: str) -> tuple[bool, float]:
    """Check & consume one token from both SMTP connection bucket and recipient domain bucket."""
    domain = recipient_email.strip().lower().partition("@")[2] or "default"
    now = datetime.now(timezone.utc)

    conn_bucket = _get_or_create_bucket(
        db,
        scope="connection",
        key="smtp_default",
        default_config=DEFAULT_CONNECTION_CONFIG,
    )
    conn_ok, conn_wait = _consume_from_bucket(conn_bucket, now)
    if not conn_ok:
        db.flush()
        return False, conn_wait

    # Check if an explicit 'default' domain config exists when domain-specific doesn't
    domain_default_cfg = PROVIDER_DOMAIN_DEFAULTS.get(domain, DEFAULT_DOMAIN_CONFIG)
    if domain not in PROVIDER_DOMAIN_DEFAULTS:
        custom_default = db.execute(
            select(RateLimit).where(RateLimit.scope == "domain", RateLimit.key == "default")
        ).scalar_one_or_none()
        if custom_default and custom_default.config:
            domain_default_cfg = custom_default.config

    dom_bucket = _get_or_create_bucket(
        db,
        scope="domain",
        key=domain,
        default_config=domain_default_cfg,
    )
    dom_ok, dom_wait = _consume_from_bucket(dom_bucket, now)
    if not dom_ok:
        # Refund connection token since domain throttled
        conn_bucket.tokens = conn_bucket.tokens + Decimal("1")
        db.flush()
        return False, dom_wait

    db.flush()
    return True, 0.0


def upsert_rate_limit(
    db: Session,
    *,
    scope: str,
    key: str,
    tokens_per_minute: int,
    burst: int,
) -> RateLimit:
    clean_key = key.strip().lower()
    row = (
        db.execute(
            select(RateLimit)
            .where(RateLimit.scope == scope, RateLimit.key == clean_key)
            .with_for_update()
        )
        .scalar_one_or_none()
    )
    cfg = {"tokens_per_minute": max(1, tokens_per_minute), "burst": max(1, burst)}
    if row is None:
        row = RateLimit(
            scope=scope,
            key=clean_key,
            config=cfg,
            tokens=Decimal(str(cfg["burst"])),
            last_refill_at=datetime.now(timezone.utc),
        )
        db.add(row)
    else:
        row.config = cfg
        row.tokens = min(Decimal(str(row.tokens)), Decimal(str(cfg["burst"])))
    db.commit()
    db.refresh(row)
    return row
