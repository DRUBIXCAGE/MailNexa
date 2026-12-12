from __future__ import annotations

import time

import redis
from fastapi import APIRouter, Depends

from app.core.auth import require_user
from app.core.config import get_app_settings
from app.modules.queue.celery_app import celery_app
from app.modules.templates.html_engine import check_renderer_health

router = APIRouter(tags=["health"])

_INFRA_CACHE: tuple[float, dict] | None = None


def check_infra_health(*, force: bool = False) -> dict:
    global _INFRA_CACHE
    now = time.monotonic()
    if not force and _INFRA_CACHE is not None and (now - _INFRA_CACHE[0]) < 5.0:
        return _INFRA_CACHE[1]

    app_settings = get_app_settings()

    # Check Redis
    redis_status = "down"
    redis_detail = ""
    try:
        client = redis.Redis.from_url(app_settings.redis_url, socket_connect_timeout=0.35, socket_timeout=0.35)
        try:
            if client.ping():
                redis_status = "up"
                redis_detail = "Redis PING OK"
        finally:
            client.close()
    except Exception as exc:
        if app_settings.celery_task_always_eager:
            redis_status = "down"
            redis_detail = f"Redis unreachable (local inline eager mode active): {exc}"
        else:
            redis_status = "down"
            redis_detail = f"Redis unreachable: {exc}"

    # Check Celery worker
    if app_settings.celery_task_always_eager:
        worker_status = "up"
        worker_detail = "Inline eager worker active (local mode)"
    elif redis_status != "up":
        worker_status = "down"
        worker_detail = "Worker unreachable because Redis broker is down"
    else:
        try:
            replies = celery_app.control.inspect(timeout=0.5).ping() or {}
            if replies:
                worker_status = "up"
                worker_detail = f"{len(replies)} Celery worker(s) active"
            else:
                worker_status = "down"
                worker_detail = "No Celery workers responded to ping"
        except Exception as exc:
            worker_status = "down"
            worker_detail = f"Worker ping failed: {exc}"

    res = {
        "api": {"status": "up", "detail": "FastAPI responding"},
        "redis": {"status": redis_status, "detail": redis_detail},
        "worker": {"status": worker_status, "detail": worker_detail},
    }
    _INFRA_CACHE = (now, res)
    return res


@router.get("/api/health")
def health_check(refresh: bool = False) -> dict:
    infra = check_infra_health(force=refresh)
    renderer = check_renderer_health(force=refresh)
    checked_at = renderer.get("checked_at")
    return {
        "status": "ok",
        **infra,
        "renderer": {
            **renderer,
            "checked_at": checked_at.isoformat() if checked_at else None,
        },
    }


@router.post("/api/health/renderer", dependencies=[Depends(require_user)])
def recheck_renderer_health() -> dict:
    infra = check_infra_health(force=True)
    renderer = check_renderer_health(force=True)
    checked_at = renderer.get("checked_at")
    return {
        **renderer,
        "checked_at": checked_at.isoformat() if checked_at else None,
        **infra,
    }
