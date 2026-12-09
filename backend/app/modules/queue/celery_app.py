from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_app_settings

settings = get_app_settings()

celery_app = Celery(
    "mailnexa",
    broker=settings.redis_url,
    include=["app.modules.queue.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    task_always_eager=settings.celery_task_always_eager,
    beat_schedule={
        "sweep-outbox-leases-and-temp": {
            "task": "mailnexa.sweep_outbox_and_leases",
            "schedule": 15.0,
        },
        "daily-reconciliation-report": {
            "task": "mailnexa.run_daily_reconciliation",
            "schedule": crontab(hour=0, minute=15),
        },
    },
)
