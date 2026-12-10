from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.models.billing_profile import BillingProfile
from app.models.smtp_account import SmtpAccount
from app.schemas.settings import BillingProfileIn, BillingProfileOut

router = APIRouter(prefix="/api/billing-profiles", tags=["billing-profiles"])


def _to_billing_profile_out(bp: BillingProfile) -> BillingProfileOut:
    connected = sorted(bp.smtp_accounts or [], key=lambda a: (not a.is_default, a.name.lower()))
    return BillingProfileOut(
        id=bp.id,
        profile_name=bp.profile_name,
        business_name=bp.business_name or "",
        business_email=bp.business_email or "",
        business_phone=bp.business_phone or "",
        business_address=bp.business_address or "",
        tax_id=bp.tax_id or "",
        payment_method=bp.payment_method or "",
        bank_name=bp.bank_name or "",
        bank_account_number=bp.bank_account_number or "",
        routing_number=bp.routing_number or "",
        swift_code=bp.swift_code or "",
        payment_link=bp.payment_link or "",
        payment_instructions=bp.payment_instructions or "",
        default_tax_label=bp.default_tax_label or "",
        is_default=bool(bp.is_default),
        smtp_account_ids=[a.id for a in connected],
        connected_smtp_names=[f"{a.name} ({a.sender_email})" for a in connected],
        created_at=bp.created_at,
        updated_at=bp.updated_at,
    )


def _sync_smtp_connections(
    db: Session,
    profile: BillingProfile,
    smtp_account_ids: list[uuid.UUID] | None,
) -> None:
    if smtp_account_ids is None:
        return
    desired = set(smtp_account_ids)
    # Detach SMTPs previously attached to this profile that are no longer desired
    currently = list(
        db.execute(select(SmtpAccount).where(SmtpAccount.billing_profile_id == profile.id)).scalars()
    )
    for acct in currently:
        if acct.id not in desired:
            acct.billing_profile_id = None

    if desired:
        targets = list(
            db.execute(select(SmtpAccount).where(SmtpAccount.id.in_(desired))).scalars()
        )
        found_ids = {a.id for a in targets}
        missing = desired - found_ids
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more selected SMTP accounts were not found.",
            )
        for acct in targets:
            acct.billing_profile_id = profile.id


def _resolve_profile_label(payload: BillingProfileIn) -> str:
    return (
        payload.profile_name.strip()
        or payload.business_name.strip()
        or payload.business_phone.strip()
        or payload.business_email.strip()
        or "Billing Profile"
    )[:120]


def _apply_profile_fields(profile: BillingProfile, payload: BillingProfileIn) -> None:
    profile.profile_name = _resolve_profile_label(payload)
    profile.business_name = payload.business_name.strip()
    profile.business_email = payload.business_email.strip().lower() if payload.business_email.strip() else ""
    profile.business_phone = payload.business_phone.strip()
    profile.business_address = payload.business_address.strip()
    profile.tax_id = payload.tax_id.strip()
    profile.payment_method = payload.payment_method.strip()
    profile.bank_name = payload.bank_name.strip()
    profile.bank_account_number = payload.bank_account_number.strip()
    profile.routing_number = payload.routing_number.strip()
    profile.swift_code = payload.swift_code.strip()
    profile.payment_link = payload.payment_link.strip()
    profile.payment_instructions = payload.payment_instructions.strip()
    profile.default_tax_label = payload.default_tax_label.strip()


@router.get("", response_model=list[BillingProfileOut])
def list_billing_profiles(db: Session = Depends(get_db)) -> list[BillingProfileOut]:
    rows = list(
        db.execute(
            select(BillingProfile)
            .options(joinedload(BillingProfile.smtp_accounts))
            .order_by(BillingProfile.is_default.desc(), BillingProfile.created_at.asc())
        )
        .unique()
        .scalars()
    )
    return [_to_billing_profile_out(bp) for bp in rows]


@router.post("", response_model=BillingProfileOut, status_code=status.HTTP_201_CREATED)
def create_billing_profile(
    payload: BillingProfileIn,
    db: Session = Depends(get_db),
) -> BillingProfileOut:
    existing_count = db.execute(select(BillingProfile.id)).scalars().first()
    make_default = payload.is_default or existing_count is None
    if make_default:
        for other in db.execute(select(BillingProfile).where(BillingProfile.is_default.is_(True))).scalars():
            other.is_default = False

    profile = BillingProfile(profile_name=_resolve_profile_label(payload), is_default=make_default)
    _apply_profile_fields(profile, payload)
    db.add(profile)
    db.flush()

    _sync_smtp_connections(db, profile, payload.smtp_account_ids)
    db.commit()

    refreshed = (
        db.execute(
            select(BillingProfile)
            .options(joinedload(BillingProfile.smtp_accounts))
            .where(BillingProfile.id == profile.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_billing_profile_out(refreshed)


@router.put("/{profile_id}", response_model=BillingProfileOut)
def update_billing_profile(
    profile_id: uuid.UUID,
    payload: BillingProfileIn,
    db: Session = Depends(get_db),
) -> BillingProfileOut:
    profile = db.execute(select(BillingProfile).where(BillingProfile.id == profile_id)).scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Billing profile not found.")

    if payload.is_default and not profile.is_default:
        for other in db.execute(select(BillingProfile).where(BillingProfile.is_default.is_(True))).scalars():
            other.is_default = False
        profile.is_default = True
    elif not payload.is_default:
        profile.is_default = False

    _apply_profile_fields(profile, payload)
    _sync_smtp_connections(db, profile, payload.smtp_account_ids)
    db.commit()

    refreshed = (
        db.execute(
            select(BillingProfile)
            .options(joinedload(BillingProfile.smtp_accounts))
            .where(BillingProfile.id == profile.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_billing_profile_out(refreshed)


@router.delete("/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_billing_profile(profile_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    profile = db.execute(select(BillingProfile).where(BillingProfile.id == profile_id)).scalar_one_or_none()
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Billing profile not found.")
    db.delete(profile)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
