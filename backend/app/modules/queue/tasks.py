from __future__ import annotations

import uuid

from app.core.config import get_app_settings
from app.core.database import SessionLocal
from app.models.reliability import Outbox
from app.modules.queue.celery_app import celery_app
from app.modules.queue.outbox import dispatch_pending_outbox
from app.modules.queue.reconciliation import generate_reconciliation_report
from app.modules.queue.worker_service import execute_email_job, sweep_expired_leases
from app.services.invoice_pdf_service import sweep_stale_temp_invoices


def dispatch_outbox_record(outbox_row: Outbox) -> None:
    if outbox_row.event_type == "send_invoice":
        payload = outbox_row.payload or {}
        job_id = payload.get("job_id") or outbox_row.aggregate_id
        purpose = payload.get("purpose") or outbox_row.idempotency_key
        countdown = payload.get("countdown")
        app_settings = get_app_settings()
        if countdown and not app_settings.celery_task_always_eager:
            send_email_job_task.apply_async(args=[str(job_id), str(purpose)], countdown=float(countdown))
        else:
            send_email_job_task.apply_async(args=[str(job_id), str(purpose)])


@celery_app.task(name="mailnexa.send_email_job")
def send_email_job_task(job_id: str, purpose: str = "send_attempt_1") -> dict:
    res = execute_email_job(uuid.UUID(job_id), purpose=purpose)
    # After a job executes, dispatch any newly written retry/paced outbox event immediately
    with SessionLocal() as db:
        dispatch_pending_outbox(db, dispatch_outbox_record, limit=50)
    return res


@celery_app.task(name="mailnexa.sweep_outbox_and_leases")
def sweep_outbox_and_leases_task() -> dict:
    app_settings = get_app_settings()
    with SessionLocal() as db:
        lease_res = sweep_expired_leases(db)
        dispatched = dispatch_pending_outbox(db, dispatch_outbox_record, limit=100)
    swept_files = sweep_stale_temp_invoices(
        app_settings.temp_invoice_path,
        max_age_seconds=app_settings.temp_file_max_age_seconds,
        wipe_all=False,
    )
    return {
        "dispatched": dispatched,
        "swept_temp_entries": swept_files,
        **lease_res,
    }


@celery_app.task(name="mailnexa.run_daily_reconciliation")
def run_daily_reconciliation_task() -> dict:
    with SessionLocal() as db:
        report = generate_reconciliation_report(db)
        return {"report_id": str(report.id), "total_orders": report.total_orders}
