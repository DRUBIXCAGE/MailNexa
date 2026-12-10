from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.email_job import EmailJob
from app.models.order import Order
from app.models.reliability import DeadLetter, ReconciliationReport


def generate_reconciliation_report(
    db: Session,
    *,
    report_date: date | None = None,
    stuck_minutes: int = 15,
) -> ReconciliationReport:
    """Verify every order has an invoice and an explained/terminal send state."""
    target_date = report_date or datetime.now(timezone.utc).date()
    now = datetime.now(timezone.utc)
    stuck_cutoff = now - timedelta(minutes=stuck_minutes)

    orders = list(
        db.execute(
            select(Order)
            .options(joinedload(Order.invoice), joinedload(Order.email_jobs))
            .order_by(Order.created_at.asc())
        )
        .unique()
        .scalars()
    )

    unresolved_dead_letters = list(
        db.execute(select(DeadLetter).where(DeadLetter.resolved_at.is_(None))).scalars()
    )
    dead_letter_job_ids = {dl.job_id for dl in unresolved_dead_letters}

    sent_count = 0
    accepted_count = 0
    bounced_count = 0
    suppressed_count = 0
    failed_count = 0
    pending_count = 0
    cancelled_count = 0
    unknown_count = 0
    stuck_count = 0
    missing_invoice_count = 0

    flagged_orders: list[dict] = []

    for order in orders:
        if order.invoice is None:
            missing_invoice_count += 1
            flagged_orders.append(
                {
                    "order_number": order.order_number,
                    "issue": "MISSING_INVOICE",
                    "detail": "Order has no associated invoice metadata record.",
                }
            )
            continue

        latest_job: EmailJob | None = None
        if order.email_jobs:
            latest_job = max(order.email_jobs, key=lambda j: j.queued_at)

        if (order.status or "").upper() == "CANCELLED" or (order.invoice.send_status or "").upper() == "CANCELLED":
            state = "CANCELLED"
        else:
            state = (latest_job.state if latest_job else order.invoice.send_status or "PENDING").upper()

        if state in ("QUEUED", "SENDING", "RETRYING"):
            sent_count += 1
            ref_time = (latest_job.started_at or latest_job.queued_at) if latest_job else order.invoice.updated_at
            if ref_time.tzinfo is None:
                ref_time = ref_time.replace(tzinfo=timezone.utc)
            if state in ("QUEUED", "SENDING") and ref_time < stuck_cutoff:
                stuck_count += 1
                flagged_orders.append(
                    {
                        "order_number": order.order_number,
                        "issue": "STUCK_JOB",
                        "state": state,
                        "detail": f"Job has been in {state} since {ref_time.isoformat()}.",
                    }
                )
        elif state == "ACCEPTED":
            accepted_count += 1
        elif state == "BOUNCED":
            bounced_count += 1
        elif state == "SUPPRESSED":
            suppressed_count += 1
        elif state == "CANCELLED":
            cancelled_count += 1
        elif state in ("FAILED", "REJECTED", "INVALID"):
            failed_count += 1
        elif state == "UNKNOWN":
            unknown_count += 1
            flagged_orders.append(
                {
                    "order_number": order.order_number,
                    "issue": "UNKNOWN_OUTCOME",
                    "detail": "Worker lease expired after SMTP hand-off; manual decision required.",
                }
            )
        else:
            pending_count += 1

        if latest_job and latest_job.id in dead_letter_job_ids:
            flagged_orders.append(
                {
                    "order_number": order.order_number,
                    "issue": "DEAD_LETTER",
                    "detail": latest_job.error_detail or "Exhausted retries or permanent failure.",
                }
            )

    report = ReconciliationReport(
        report_date=target_date,
        total_orders=len(orders),
        sent_count=sent_count,
        accepted_count=accepted_count,
        bounced_count=bounced_count,
        suppressed_count=suppressed_count,
        failed_count=failed_count,
        pending_count=pending_count,
        cancelled_count=cancelled_count,
        unknown_count=unknown_count,
        stuck_count=stuck_count,
        dead_letter_count=len(unresolved_dead_letters),
        missing_invoice_count=missing_invoice_count,
        details_json={"flagged_orders": flagged_orders[:100]},
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report
