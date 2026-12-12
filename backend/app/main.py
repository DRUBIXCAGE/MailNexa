from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    auth,
    automation,
    credits,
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
    users,
)
from app.core.auth import owner_scope, require_superadmin
from app.core.config import configure_app_logging, get_app_settings
from app.core.database import SessionLocal
from app.services.auth_service import ensure_superadmin_from_env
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
    try:
        with SessionLocal() as db:
            ensure_superadmin_from_env(db)
    except Exception:  # never block startup on this; the login page explains what's missing
        logger.exception("Superadmin bootstrap check failed")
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

# Public: health check (Docker), unsubscribe links in sent emails, login.
app.include_router(health.router)
app.include_router(unsubscribe.router)
app.include_router(auth.router)

# Everything else needs a logged-in user; each user only sees their own data.
_own_data = [Depends(owner_scope)]
for _router in (
    dashboard.router,
    settings.router,
    billing_profiles.router,
    smtp_accounts.router,
    imports.router,
    orders.router,
    emails.router,
    deliverability.router,
    queue.router,
    templates.router,
    credits.router,
):
    app.include_router(_router, dependencies=_own_data)

# Superadmin only: system-wide tools (dead letters, suppressions, rate limits, reconciliation).
app.include_router(automation.router, dependencies=[Depends(require_superadmin)])
app.include_router(users.router)
