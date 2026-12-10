from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import configure_app_logging, get_app_settings

configure_app_logging()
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
    task_default_queue="celery",
    task_create_missing_queues=True,
    task_acks_late=True,
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    task_always_eager=bool(settings.celery_task_always_eager),
    beat_schedule={
        "sweep-outbox-leases-and-temp": {
            "task": "mailnexa.sweep_outbox_and_leases",
            "schedule": 15.0,
        },
        "daily-reconciliation-report": {
            "task": "mailnexa.run_daily_reconciliation",
            "schedule": crontab(hour=0, minute=15),
        },
        "refresh-domain-auth-cache": {
            "task": "mailnexa.refresh_domain_auth_cache",
            "schedule": 3600.0,
        },
    },
)
