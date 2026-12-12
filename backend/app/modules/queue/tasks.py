from __future__ import annotations

import logging
import uuid

from app.core.config import get_app_settings
from app.core.database import SessionLocal
from app.models.reliability import Outbox
from app.modules.deliverability.auth_check import refresh_all_domain_auth_caches
from app.modules.queue.celery_app import celery_app
from app.modules.queue.outbox import dispatch_pending_outbox, recover_stale_outbox
from app.modules.queue.reconciliation import generate_reconciliation_report
from app.modules.queue.worker_service import execute_email_job, sweep_expired_leases
from app.services.invoice_pdf_service import sweep_stale_temp_invoices

logger = logging.getLogger(__name__)


def dispatch_outbox_record(outbox_row: Outbox) -> None:
    if outbox_row.event_type == "send_invoice":
        payload = outbox_row.payload or {}
        job_id = str(payload.get("job_id") or outbox_row.aggregate_id)
        purpose = str(payload.get("purpose") or outbox_row.idempotency_key)
        app_settings = get_app_settings()
        eager = app_settings.celery_task_always_eager or bool(celery_app.conf.task_always_eager)
        logger.info(
            "outbox_enqueue_send_task outbox_id=%s job_id=%s purpose=%s queue=celery eager=%s",
            outbox_row.id,
            job_id,
            purpose,
            eager,
        )
        if eager:
            send_email_job_task.apply_async(args=[job_id, purpose])
        else:
            send_email_job_task.delay(job_id, purpose)


@celery_app.task(name="mailnexa.send_email_job")
def send_email_job_task(job_id: str, purpose: str = "send_attempt_1") -> dict:
    logger.info("send_task_received job_id=%s purpose=%s", job_id, purpose)
    res = execute_email_job(uuid.UUID(job_id), purpose=purpose)
    logger.info("send_task_completed job_id=%s purpose=%s outcome=%s", job_id, purpose, res)
    # After a job executes, dispatch any newly written immediately-due outbox event
    with SessionLocal() as db:
        dispatch_pending_outbox(db, dispatch_outbox_record, limit=50)
    return res


@celery_app.task(name="mailnexa.sweep_outbox_and_leases")
def sweep_outbox_and_leases_task() -> dict:
    app_settings = get_app_settings()
    with SessionLocal() as db:
        lease_res = sweep_expired_leases(db)
        recovered = recover_stale_outbox(db, stale_after_seconds=app_settings.outbox_stale_seconds)
        dispatched = dispatch_pending_outbox(db, dispatch_outbox_record, limit=100)
    swept_files = sweep_stale_temp_invoices(
        app_settings.temp_invoice_path,
        max_age_seconds=app_settings.temp_file_max_age_seconds,
        wipe_all=False,
    )
    logger.info(
        "sweep_outbox_and_leases dispatched=%d marked_unknown=%d requeued=%d swept_temp_entries=%d",
        dispatched,
        lease_res["marked_unknown"],
        lease_res["requeued"],
        swept_files,
    )
    return {
        "dispatched": dispatched,
        "swept_temp_entries": swept_files,
        **lease_res,
        **recovered,
    }


@celery_app.task(name="mailnexa.run_daily_reconciliation")
def run_daily_reconciliation_task() -> dict:
    with SessionLocal() as db:
        report = generate_reconciliation_report(db)
        return {"report_id": str(report.id), "total_orders": report.total_orders}


@celery_app.task(name="mailnexa.refresh_domain_auth_cache")
def refresh_domain_auth_cache_task() -> dict:
    """Scheduled task refreshing cached DNS SPF/DKIM/DMARC records for sending domains."""
    with SessionLocal() as db:
        res = refresh_all_domain_auth_caches(db)
        logger.info("refresh_domain_auth_cache result=%s", res)
        return res
