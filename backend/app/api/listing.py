"""Shared helpers for paginated, date-filtered list endpoints (orders, email history)."""

from __future__ import annotations

from datetime import date, datetime, time, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Response

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 1000
TOTAL_COUNT_HEADER = "X-Total-Count"


def resolve_tz(tz_name: str | None) -> tzinfo:
    """Browser IANA timezone (e.g. 'Asia/Kolkata') so 'today' means the user's local day."""
    if tz_name and tz_name.strip():
        try:
            return ZoneInfo(tz_name.strip())
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return timezone.utc


def day_start(d: date, tz: tzinfo) -> datetime:
    return datetime.combine(d, time.min, tzinfo=tz).astimezone(timezone.utc)


def day_end(d: date, tz: tzinfo) -> datetime:
    return datetime.combine(d, time.max, tzinfo=tz).astimezone(timezone.utc)


def set_total_header(response: Response, total: int) -> None:
    response.headers[TOTAL_COUNT_HEADER] = str(total)
