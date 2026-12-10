from __future__ import annotations

import html
import logging

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.email_job import EmailJob
from app.modules.queue.suppression import add_suppression

logger = logging.getLogger(__name__)
router = APIRouter(tags=["unsubscribe"])


def _process_unsubscribe_token(db: Session, token: str) -> tuple[str, str]:
    clean_token = (token or "").strip()
    if not clean_token:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unsubscribe link not found.")
    job = db.execute(
        select(EmailJob).where(EmailJob.unsubscribe_token == clean_token)
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unsubscribe link not found or expired.")

    domain = (job.sending_domain or "").strip().lower()
    add_suppression(
        db,
        address=job.recipient,
        reason="unsubscribe",
        actor="one_click_unsubscribe",
        detail=f"One-click unsubscribe via token for job {job.id}",
    )
    db.commit()
    logger.info(
        "one_click_unsubscribed recipient=%s domain=%s job_id=%s",
        job.recipient,
        domain,
        job.id,
    )
    return job.recipient, domain


@router.post("/u/{token}")
def one_click_unsubscribe_post(token: str, db: Session = Depends(get_db)) -> Response:
    """RFC 8058 one-click POST unsubscribe handler (no login required)."""
    recipient, _ = _process_unsubscribe_token(db, token)
    return Response(
        content=f"Unsubscribed {recipient}\n",
        media_type="text/plain; charset=utf-8",
        status_code=status.HTTP_200_OK,
    )


@router.get("/u/{token}", response_class=HTMLResponse)
def one_click_unsubscribe_get(token: str, db: Session = Depends(get_db)) -> HTMLResponse:
    """Browser GET landing confirmation for one-click unsubscribe links."""
    recipient, domain = _process_unsubscribe_token(db, token)
    safe_email = html.escape(recipient)
    safe_domain = html.escape(domain or "this sender")
    body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Unsubscribed</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:#f8fafc; color:#0f172a; display:flex; align-items:center; justify-content:center; min-height:100vh; margin:0; padding:16px; }}
    .card {{ background:#fff; border:1px solid #e2e8f0; border-radius:12px; max-width:460px; width:100%; padding:28px; box-shadow:0 4px 16px rgba(15,23,42,0.06); }}
    h1 {{ margin:0 0 10px; font-size:20px; }}
    p {{ margin:0; font-size:15px; line-height:1.5; color:#475569; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>You have been unsubscribed</h1>
    <p><strong>{safe_email}</strong> has been added to the suppression list and will no longer receive emails from <strong>{safe_domain}</strong>.</p>
  </div>
</body>
</html>"""
    return HTMLResponse(content=body, status_code=status.HTTP_200_OK)
