from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.health import check_infra_health
from app.core.database import get_db
from app.models.email_job import EmailJob
from app.models.invoice import Invoice
from app.models.order import Order
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.modules.providers import get_provider_preset
from app.modules.templates.html_engine import check_renderer_health
from app.schemas.emails import DashboardSummaryOut, SmtpAccountSendoutOut
from app.services.send_service import ELIGIBLE_SEND_STATUSES
from app.services.smtp_account_service import get_account_sendout_stats, get_account_usage

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardSummaryOut)
def get_dashboard_summary(db: Session = Depends(get_db)) -> DashboardSummaryOut:
    total_orders = db.execute(select(func.count(Order.id))).scalar_one()
    ready_to_send = db.execute(
        select(func.count(Invoice.id))
        .join(Order, Order.id == Invoice.order_id)
        .where(Invoice.send_status.in_(ELIGIBLE_SEND_STATUSES), Order.status != "CANCELLED")
    ).scalar_one()
    cancelled_orders = db.execute(
        select(func.count(Order.id)).where(Order.status == "CANCELLED")
    ).scalar_one()
    in_progress = db.execute(
        select(func.count(EmailJob.id)).where(EmailJob.state.in_(("QUEUED", "SENDING", "RETRYING")))
    ).scalar_one()
    accepted_emails = db.execute(
        select(func.count(EmailJob.id)).where(EmailJob.state == "ACCEPTED")
    ).scalar_one()
    rejected_or_failed_emails = db.execute(
        select(func.count(EmailJob.id)).where(EmailJob.state.in_(("REJECTED", "FAILED", "BOUNCED")))
    ).scalar_one()

    settings = db.execute(select(Settings)).scalar_one_or_none()
    smtp_accounts = list(
        db.execute(
            select(SmtpAccount).order_by(SmtpAccount.is_default.desc(), SmtpAccount.created_at.asc())
        ).scalars()
    )
    default_acct = smtp_accounts[0] if smtp_accounts else None
    smtp_sendouts: list[SmtpAccountSendoutOut] = []
    for acct in smtp_accounts:
        sent_min, sent_day = get_account_usage(db, acct.id)
        sent_total, accepted_total, failed_total = get_account_sendout_stats(db, acct.id)
        preset = get_provider_preset(acct.provider)
        smtp_sendouts.append(
            SmtpAccountSendoutOut(
                id=acct.id,
                name=acct.name,
                provider_label=preset.label,
                sender_email=acct.sender_email,
                sender_domain=acct.sender_domain,
                status=acct.status,
                per_minute_limit=acct.per_minute_limit,
                daily_limit=acct.daily_limit,
                sent_last_minute=sent_min,
                sent_today=sent_day,
                sent_total=sent_total,
                accepted_total=accepted_total,
                failed_total=failed_total,
            )
        )
    legacy_ok = bool(settings and settings.smtp_host.strip() and settings.sender_email.strip())
    smtp_configured = bool(default_acct is not None or legacy_ok)
    renderer_status = check_renderer_health(force=False)
    infra = check_infra_health(force=False)

    return DashboardSummaryOut(
        total_orders=total_orders,
        ready_to_send=ready_to_send,
        in_progress=in_progress,
        accepted_emails=accepted_emails,
        rejected_or_failed_emails=rejected_or_failed_emails,
        cancelled_orders=cancelled_orders,
        smtp_configured=smtp_configured,
        smtp_host=(default_acct.smtp_host if default_acct else (settings.smtp_host if settings else "")),
        smtp_port=(default_acct.smtp_port if default_acct else (settings.smtp_port if settings else 587)),
        security_mode=(default_acct.security_mode if default_acct else (settings.security_mode if settings else "STARTTLS")),
        sender_email=(default_acct.sender_email if default_acct else (settings.sender_email if settings else "")),
        last_test_status=(default_acct.last_test_status if default_acct else (settings.last_test_status if settings else None)),
        last_test_message=(default_acct.last_test_message if default_acct else (settings.last_test_message if settings else None)),
        last_tested_at=(default_acct.last_tested_at if default_acct else (settings.last_tested_at if settings else None)),
        renderer_available=bool(renderer_status.get("available")),
        renderer_html_pdf_ok=bool(renderer_status.get("html_pdf_ok")),
        renderer_pdf_image_ok=bool(renderer_status.get("pdf_image_ok")),
        renderer_engine=str(renderer_status.get("engine") or "playwright-chromium"),
        renderer_detail=str(renderer_status.get("detail") or ""),
        renderer_checked_at=renderer_status.get("checked_at"),
        api_status=infra["api"]["status"],
        worker_status=infra["worker"]["status"],
        worker_detail=infra["worker"]["detail"],
        redis_status=infra["redis"]["status"],
        redis_detail=infra["redis"]["detail"],
        smtp_sendouts=smtp_sendouts,
    )
