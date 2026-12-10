from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.crypto import CryptoConfigurationError, SecretDecryptionError
from app.core.database import get_db
from app.models.billing_profile import BillingProfile
from app.models.settings import Settings
from app.models.smtp_account import AccountAuditLog, SmtpAccount, SmtpAccountImportBatch
from app.modules.providers import PROVIDER_CATALOG, get_provider_preset
from app.schemas.settings import SmtpTestOut
from app.schemas.smtp_accounts import (
    AccountAuditLogOut,
    ProviderPresetOut,
    SmtpAccountCsvImportOut,
    SmtpAccountIn,
    SmtpAccountOut,
    SmtpAccountRejectedRowOut,
    SmtpAccountTestIn,
)
from app.services.csv_import_service import build_rejected_rows_csv
from app.services.smtp_account_service import (
    MASKED_PASSWORD,
    create_smtp_account,
    delete_smtp_account,
    get_account_sendout_stats,
    get_account_usage,
    import_smtp_accounts_from_csv,
    resume_smtp_account,
    sync_legacy_settings_to_default_account,
    test_smtp_account,
    update_smtp_account,
)

router = APIRouter(prefix="/api/smtp-accounts", tags=["smtp-accounts"])


def _to_account_out(acct: SmtpAccount, db: Session) -> SmtpAccountOut:
    sent_min, sent_day = get_account_usage(db, acct.id)
    sent_total, accepted_total, failed_total = get_account_sendout_stats(db, acct.id)
    preset = get_provider_preset(acct.provider)
    has_pw = bool(acct.encrypted_password)
    bp_name: str | None = None
    if acct.billing_profile_id is not None:
        bp_name = db.execute(
            select(BillingProfile.profile_name).where(BillingProfile.id == acct.billing_profile_id)
        ).scalar_one_or_none()
    return SmtpAccountOut(
        id=acct.id,
        name=acct.name,
        provider=acct.provider,
        provider_label=preset.label,
        aws_region=acct.aws_region,
        smtp_host=acct.smtp_host,
        smtp_port=acct.smtp_port,
        security_mode=acct.security_mode,  # type: ignore[arg-type]
        username=acct.username,
        has_password=has_pw,
        masked_password=MASKED_PASSWORD if has_pw else "",
        sender_name=acct.sender_name,
        sender_email=acct.sender_email,
        sender_domain=acct.sender_domain,
        client_key=acct.client_key or "",
        per_minute_limit=acct.per_minute_limit,
        daily_limit=acct.daily_limit,
        per_day_limit=acct.daily_limit,
        sent_last_minute=sent_min,
        sent_today=sent_day,
        sent_total=sent_total,
        accepted_total=accepted_total,
        failed_total=failed_total,
        status=acct.status,
        paused_reason=acct.paused_reason,
        cooling_until=acct.cooling_until,
        cooldown_until=acct.cooldown_until,
        consecutive_failures=acct.consecutive_failures or 0,
        is_default=acct.is_default,
        billing_profile_id=acct.billing_profile_id,
        billing_profile_name=bp_name,
        last_test_status=acct.last_test_status,
        last_test_message=acct.last_test_message,
        last_tested_at=acct.last_tested_at,
        created_at=acct.created_at,
    )


@router.get("/providers", response_model=list[ProviderPresetOut])
def list_smtp_providers() -> list[ProviderPresetOut]:
    return [
        ProviderPresetOut(
            key=p.key,
            label=p.label,
            default_host=p.default_host,
            default_port=p.default_port,
            default_security_mode=p.default_security_mode,  # type: ignore[arg-type]
            username_hint=p.username_hint,
            hint=p.hint,
            requires_region=p.requires_region,
            default_username=p.default_username,
        )
        for p in PROVIDER_CATALOG
    ]


@router.get("", response_model=list[SmtpAccountOut])
def list_smtp_accounts(db: Session = Depends(get_db)) -> list[SmtpAccountOut]:
    accounts = list(
        db.execute(select(SmtpAccount).order_by(SmtpAccount.is_default.desc(), SmtpAccount.created_at.asc())).scalars()
    )
    if not accounts:
        legacy = db.execute(select(Settings)).scalar_one_or_none()
        if legacy and legacy.smtp_host.strip() and legacy.sender_email.strip():
            synced = sync_legacy_settings_to_default_account(db, legacy)
            if synced is not None:
                accounts = [synced]
    return [_to_account_out(a, db) for a in accounts]


@router.get("/audit-logs", response_model=list[AccountAuditLogOut])
def list_account_audit_logs(db: Session = Depends(get_db)) -> list[AccountAuditLogOut]:
    logs = list(
        db.execute(select(AccountAuditLog).order_by(AccountAuditLog.created_at.desc()).limit(100)).scalars()
    )
    return [
        AccountAuditLogOut(
            id=l.id,
            account_id=l.account_id,
            account_label=l.account_label,
            action=l.action,
            detail=l.detail,
            created_at=l.created_at,
        )
        for l in logs
    ]


@router.post("", response_model=SmtpAccountOut, status_code=status.HTTP_201_CREATED)
def create_smtp_account_endpoint(payload: SmtpAccountIn, db: Session = Depends(get_db)) -> SmtpAccountOut:
    try:
        acct = create_smtp_account(
            db,
            name=payload.name,
            provider=payload.provider,
            aws_region=payload.aws_region,
            smtp_host=payload.smtp_host,
            smtp_port=payload.smtp_port,
            security_mode=payload.security_mode,
            username=payload.username,
            password=payload.password,
            sender_name=payload.sender_name,
            sender_email=str(payload.sender_email),
            client_key=payload.client_key or "",
            per_minute_limit=payload.per_minute_limit,
            daily_limit=payload.daily_limit if payload.daily_limit is not None else payload.per_day_limit,
            is_default=payload.is_default,
            billing_profile_id=payload.billing_profile_id,
        )
    except CryptoConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_account_out(acct, db)


@router.put("/{account_id}", response_model=SmtpAccountOut)
def update_smtp_account_endpoint(
    account_id: uuid.UUID,
    payload: SmtpAccountIn,
    db: Session = Depends(get_db),
) -> SmtpAccountOut:
    acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id)).scalar_one_or_none()
    if acct is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SMTP account not found.")
    try:
        updated = update_smtp_account(
            db,
            acct,
            name=payload.name,
            provider=payload.provider,
            aws_region=payload.aws_region,
            smtp_host=payload.smtp_host,
            smtp_port=payload.smtp_port,
            security_mode=payload.security_mode,
            username=payload.username,
            password=payload.password,
            sender_name=payload.sender_name,
            sender_email=str(payload.sender_email),
            client_key=payload.client_key or "",
            per_minute_limit=payload.per_minute_limit,
            daily_limit=payload.daily_limit if payload.daily_limit is not None else payload.per_day_limit,
            is_default=payload.is_default,
            billing_profile_id=payload.billing_profile_id,
        )
    except CryptoConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_account_out(updated, db)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_smtp_account_endpoint(account_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id)).scalar_one_or_none()
    if acct is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SMTP account not found.")
    delete_smtp_account(db, acct)


@router.post("/{account_id}/test", response_model=SmtpTestOut)
def test_smtp_account_endpoint(
    account_id: uuid.UUID,
    payload: SmtpAccountTestIn | None = None,
    db: Session = Depends(get_db),
) -> SmtpTestOut:
    acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id)).scalar_one_or_none()
    if acct is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SMTP account not found.")
    try:
        result, tested_at = test_smtp_account(
            db,
            acct,
            smtp_host=payload.smtp_host if payload else None,
            smtp_port=payload.smtp_port if payload else None,
            security_mode=payload.security_mode if payload else None,
            username=payload.username if payload else None,
            password=payload.password if payload else None,
            sender_name=payload.sender_name if payload else None,
            sender_email=str(payload.sender_email) if payload and payload.sender_email else None,
        )
    except (CryptoConfigurationError, SecretDecryptionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return SmtpTestOut(
        success=result.success,
        message=result.message,
        smtp_code=result.smtp_code,
        smtp_response=result.smtp_response,
        tested_at=tested_at,
    )


@router.post("/{account_id}/resume", response_model=SmtpAccountOut)
def resume_smtp_account_endpoint(account_id: uuid.UUID, db: Session = Depends(get_db)) -> SmtpAccountOut:
    acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == account_id)).scalar_one_or_none()
    if acct is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SMTP account not found.")
    resumed = resume_smtp_account(db, acct)
    return _to_account_out(resumed, db)


@router.post("/import-csv", response_model=SmtpAccountCsvImportOut)
async def import_smtp_accounts_csv_endpoint(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> SmtpAccountCsvImportOut:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded CSV file is empty.")
    try:
        batch, accounts = import_smtp_accounts_from_csv(
            db, filename=file.filename or "smtp_accounts.csv", content=raw
        )
    except CryptoConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return SmtpAccountCsvImportOut(
        import_batch_id=batch.id,
        filename=batch.filename,
        imported_count=batch.imported_count,
        rejected_count=batch.rejected_count,
        accounts=[_to_account_out(a, db) for a in accounts],
        rejected_preview=[
            SmtpAccountRejectedRowOut(
                row_number=r["row_number"],
                raw_data=r["raw_json"],
                errors=r["errors_json"],
            )
            for r in (batch.rejected_rows_json or [])
        ],
    )


@router.get("/imports/{import_batch_id}/rejected.csv")
def download_rejected_smtp_accounts_csv(import_batch_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    batch = db.execute(
        select(SmtpAccountImportBatch).where(SmtpAccountImportBatch.id == import_batch_id)
    ).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account import batch not found.")

    csv_text = build_rejected_rows_csv(batch.headers_json or [], batch.rejected_rows_json or [])
    safe_name = batch.filename.replace('"', "")
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="rejected_{safe_name}"'},
    )
