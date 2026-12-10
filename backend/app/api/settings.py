from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.core.crypto import (
    CryptoConfigurationError,
    SecretDecryptionError,
    decrypt_secret,
    encrypt_secret,
)
from app.core.database import get_db
from app.models.settings import Settings
from app.schemas.settings import (
    BusinessProfileIn,
    BusinessProfileOut,
    SmtpSettingsIn,
    SmtpSettingsOut,
    SmtpTestIn,
    SmtpTestOut,
)
from app.services.smtp_account_service import sync_legacy_settings_to_default_account
from app.services.smtp_service import SmtpConfig, test_smtp_connection

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _to_settings_out(record: Settings | None) -> SmtpSettingsOut:
    if record is None:
        return SmtpSettingsOut(
            smtp_host="",
            smtp_port=587,
            security_mode="STARTTLS",
            username="",
            has_password=False,
            sender_name="",
            sender_email="",
            is_configured=False,
            last_test_status=None,
            last_test_message=None,
            last_tested_at=None,
        )
    return SmtpSettingsOut(
        smtp_host=record.smtp_host,
        smtp_port=record.smtp_port,
        security_mode=record.security_mode,  # type: ignore[arg-type]
        username=record.username,
        has_password=bool(record.encrypted_password),
        sender_name=record.sender_name,
        sender_email=record.sender_email,
        is_configured=bool(record.smtp_host.strip() and record.sender_email.strip()),
        last_test_status=record.last_test_status,
        last_test_message=record.last_test_message,
        last_tested_at=record.last_tested_at,
    )


@router.get("/smtp", response_model=SmtpSettingsOut)
def get_smtp_settings(db: Session = Depends(get_db)) -> SmtpSettingsOut:
    record = db.execute(select(Settings)).scalar_one_or_none()
    return _to_settings_out(record)


@router.put("/smtp", response_model=SmtpSettingsOut)
def save_smtp_settings(payload: SmtpSettingsIn, db: Session = Depends(get_db)) -> SmtpSettingsOut:
    app_settings = get_app_settings()
    record = db.execute(select(Settings)).scalar_one_or_none()
    if record is None:
        record = Settings()
        db.add(record)

    record.smtp_host = payload.smtp_host.strip()
    record.smtp_port = payload.smtp_port
    record.security_mode = payload.security_mode
    record.username = payload.username.strip()
    record.sender_name = payload.sender_name.strip()
    record.sender_email = str(payload.sender_email).strip().lower()

    if payload.password is not None and payload.password != "":
        try:
            record.encrypted_password = encrypt_secret(
                payload.password, app_settings.mailnexa_encryption_key
            )
        except CryptoConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

    db.commit()
    db.refresh(record)
    sync_legacy_settings_to_default_account(db, record)
    return _to_settings_out(record)


@router.post("/smtp/test", response_model=SmtpTestOut)
def test_smtp_settings(
    payload: SmtpTestIn | None = None,
    db: Session = Depends(get_db),
) -> SmtpTestOut:
    app_settings = get_app_settings()
    record = db.execute(select(Settings)).scalar_one_or_none()

    host = (payload.smtp_host if payload and payload.smtp_host is not None else (record.smtp_host if record else "")).strip()
    port = payload.smtp_port if payload and payload.smtp_port is not None else (record.smtp_port if record else 587)
    security_mode = (
        payload.security_mode
        if payload and payload.security_mode is not None
        else (record.security_mode if record else "STARTTLS")
    )
    username = (
        payload.username if payload and payload.username is not None else (record.username if record else "")
    ).strip()
    sender_name = (
        payload.sender_name
        if payload and payload.sender_name is not None
        else (record.sender_name if record else "")
    ).strip()
    sender_email = str(
        payload.sender_email
        if payload and payload.sender_email is not None
        else (record.sender_email if record else "")
    ).strip()

    password = ""
    if payload and payload.password:
        password = payload.password
    elif record and record.encrypted_password:
        try:
            password = decrypt_secret(record.encrypted_password, app_settings.mailnexa_encryption_key)
        except (CryptoConfigurationError, SecretDecryptionError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

    if not host:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SMTP host is required before testing the connection.",
        )

    cfg = SmtpConfig(
        host=host,
        port=port,
        security_mode=security_mode,
        username=username,
        password=password,
        sender_name=sender_name,
        sender_email=sender_email,
        timeout_seconds=app_settings.smtp_timeout_seconds,
    )
    result = test_smtp_connection(cfg)
    tested_at = datetime.now(timezone.utc)

    if record is not None:
        record.last_test_status = "SUCCESS" if result.success else "FAILED"
        record.last_test_message = result.message
        record.last_tested_at = tested_at
        db.commit()

    return SmtpTestOut(
        success=result.success,
        message=result.message,
        smtp_code=result.smtp_code,
        smtp_response=result.smtp_response,
        tested_at=tested_at,
    )


def _to_business_profile_out(record: Settings | None) -> BusinessProfileOut:
    if record is None:
        return BusinessProfileOut()
    tax_val = record.business_gstin or ""
    route_val = record.bank_ifsc or ""
    link_val = record.upi_id or ""
    return BusinessProfileOut(
        business_name=record.business_name or "",
        business_email=record.business_email or "",
        business_phone=record.business_phone or "",
        business_address=record.business_address or "",
        business_tax_id=tax_val,
        business_gstin=tax_val,
        payment_method=record.payment_method or "",
        bank_name=record.bank_name or "",
        bank_account_number=record.bank_account_number or "",
        routing_number=route_val,
        bank_ifsc=route_val,
        swift_code=record.swift_code or "",
        payment_link=link_val,
        upi_id=link_val,
        payment_instructions=record.payment_instructions or "",
    )


@router.get("/business-profile", response_model=BusinessProfileOut)
def get_business_profile(db: Session = Depends(get_db)) -> BusinessProfileOut:
    record = db.execute(select(Settings)).scalar_one_or_none()
    return _to_business_profile_out(record)


@router.put("/business-profile", response_model=BusinessProfileOut)
def save_business_profile(
    payload: BusinessProfileIn,
    db: Session = Depends(get_db),
) -> BusinessProfileOut:
    record = db.execute(select(Settings)).scalar_one_or_none()
    if record is None:
        record = Settings()
        db.add(record)

    tax_val = (payload.business_tax_id or payload.business_gstin).strip()
    route_val = (payload.routing_number or payload.bank_ifsc).strip()
    link_val = (payload.payment_link or payload.upi_id).strip()

    record.business_name = payload.business_name.strip()
    record.business_email = payload.business_email.strip().lower() if payload.business_email.strip() else ""
    record.business_phone = payload.business_phone.strip()
    record.business_address = payload.business_address.strip()
    record.business_gstin = tax_val
    record.payment_method = payload.payment_method.strip()
    record.bank_name = payload.bank_name.strip()
    record.bank_account_number = payload.bank_account_number.strip()
    record.bank_ifsc = route_val
    record.swift_code = payload.swift_code.strip()
    record.upi_id = link_val
    record.payment_instructions = payload.payment_instructions.strip()
    db.commit()
    db.refresh(record)
    return _to_business_profile_out(record)
