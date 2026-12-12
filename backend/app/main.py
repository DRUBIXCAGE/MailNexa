from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    automation,
    billing_profiles,
    dashboard,
    deliverability,
    emails,
    health,
    imports,
    queue,
    orders,
    settings,
    smtp_accounts,
    templates,
    unsubscribe,
)
from app.core.config import configure_app_logging, get_app_settings
from app.modules.templates.html_engine import check_renderer_health
from app.services.invoice_pdf_service import sweep_stale_temp_invoices

configure_app_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    app_settings = get_app_settings()
    app_settings.temp_invoice_path.mkdir(parents=True, exist_ok=True)
    # Remove any leftover temporary invoice artifacts from a previous run or crash
    sweep_stale_temp_invoices(
        app_settings.temp_invoice_path,
        max_age_seconds=app_settings.temp_file_max_age_seconds,
        wipe_all=True,
    )
    renderer_status = check_renderer_health(force=True)
    if renderer_status.get("available"):
        logger.info("Invoice renderer ready: %s", renderer_status.get("detail"))
    else:
        logger.warning("Invoice renderer startup check failed: %s", renderer_status.get("detail"))
    yield


app = FastAPI(
    title="MailNexa Stage 1 API",
    version="0.1.0",
    lifespan=lifespan,
)

app_settings = get_app_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=app_settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(dashboard.router)
app.include_router(settings.router)
app.include_router(billing_profiles.router)
app.include_router(smtp_accounts.router)
app.include_router(imports.router)
app.include_router(orders.router)
app.include_router(emails.router)
app.include_router(deliverability.router)
app.include_router(automation.router)
app.include_router(queue.router)
app.include_router(templates.router)
app.include_router(unsubscribe.router)
