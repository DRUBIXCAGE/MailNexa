from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_app_settings
from app.core.database import get_db
from app.models.import_batch import ImportBatch, ImportRow
from app.models.invoice import Invoice
from app.models.order import Order
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.models.templates import InvoiceTemplate, TemplateVersion
from app.modules.templates.renderer import format_template_label
from app.schemas.imports import (
    GroupedItemPreviewOut,
    GroupedOrderPreviewOut,
    ImportBatchSmtpIn,
    ImportBatchTemplateIn,
    ImportCommitIn,
    ImportCommitOut,
    ImportUploadOut,
    ImportValidateIn,
    ImportValidateOut,
    RejectedRowOut,
    EmailCorrectionOut,
    RowErrorOut,
)
from app.modules.queue.queue_settings import load_effective_queue_settings
from app.services.csv_import_service import (
    ALL_TARGET_FIELDS,
    REQUIRED_FIELDS,
    auto_detect_mapping,
    build_rejected_rows_csv,
    group_valid_rows,
    parse_csv_upload,
    validate_csv_row,
)
from app.services.order_service import create_orders_from_groups, record_order_audit

router = APIRouter(prefix="/api/imports", tags=["imports"])


def _describe_batch_bindings(db: Session, batch: ImportBatch) -> dict:
    acct = (
        db.execute(select(SmtpAccount).where(SmtpAccount.id == batch.smtp_account_id)).scalar_one_or_none()
        if batch.smtp_account_id
        else None
    )
    ver: TemplateVersion | None = None
    if batch.template_pinned:
        if batch.template_version_id is not None:
            ver = (
                db.execute(
                    select(TemplateVersion)
                    .options(joinedload(TemplateVersion.template))
                    .where(TemplateVersion.id == batch.template_version_id)
                )
                .unique()
                .scalar_one_or_none()
            )
    else:
        active_tpl = db.execute(
            select(InvoiceTemplate).where(InvoiceTemplate.is_active.is_(True))
        ).scalar_one_or_none()
        if active_tpl and active_tpl.active_version_id:
            ver = (
                db.execute(
                    select(TemplateVersion)
                    .options(joinedload(TemplateVersion.template))
                    .where(TemplateVersion.id == active_tpl.active_version_id)
                )
                .unique()
                .scalar_one_or_none()
            )

    settings_row = db.execute(select(Settings)).scalar_one_or_none()
    default_out = (
        (settings_row.default_invoice_output if settings_row and settings_row.default_invoice_output else None)
        or get_app_settings().invoice_output
        or "pdf_text"
    )
    eff_out = (
        batch.output_format
        or (ver.output_format if ver and ver.output_format else None)
        or default_out
    )
    return {
        "smtp_account_id": batch.smtp_account_id,
        "smtp_account_name": acct.name if acct else None,
        "smtp_sender_email": acct.sender_email if acct else None,
        "template_version_id": batch.template_version_id if batch.template_pinned else (ver.id if ver else None),
        "template_label": format_template_label(ver),
        "output_format": batch.output_format,
        "effective_output_format": eff_out,
        "template_pinned": bool(batch.template_pinned),
    }


@router.post("/upload", response_model=ImportUploadOut)
async def upload_csv(
    file: UploadFile = File(...),
    smtp_account_id: str | None = Form(default=None),
    template_version_id: str | None = Form(default=None),
    output_format: str | None = Form(default=None),
    pin_template: bool = Form(default=False),
    db: Session = Depends(get_db),
) -> ImportUploadOut:
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded CSV file is empty.",
        )

    parsed_acct_id: uuid.UUID | None = None
    parsed_acct_client: str = ""
    parsed_acct_domain: str | None = None
    if smtp_account_id and smtp_account_id.strip():
        try:
            parsed_acct_id = uuid.UUID(smtp_account_id.strip())
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid smtp_account_id.") from exc
        selected_acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == parsed_acct_id)).scalar_one_or_none()
        if selected_acct is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected SMTP account not found.")
        parsed_acct_client = (selected_acct.client_key or "").strip()
        parsed_acct_domain = (
            (selected_acct.sender_domain or "").strip().lower()
            or (selected_acct.sender_email.split("@", 1)[1].strip().lower() if "@" in selected_acct.sender_email else "")
        ) or None

    parsed_tpl_ver_id: uuid.UUID | None = None
    has_tpl_choice = bool(pin_template)
    if template_version_id is not None and template_version_id.strip() != "":
        has_tpl_choice = True
        if template_version_id.strip().lower() not in ("default", "blank"):
            try:
                parsed_tpl_ver_id = uuid.UUID(template_version_id.strip())
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid template_version_id.") from exc
            if db.execute(select(TemplateVersion).where(TemplateVersion.id == parsed_tpl_ver_id)).scalar_one_or_none() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected template version not found.")

    clean_out_fmt: str | None = None
    if output_format and output_format.strip():
        has_tpl_choice = True
        clean_out_fmt = output_format.strip().lower()
        if clean_out_fmt not in ("pdf_text", "pdf_image"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid output_format.")

    try:
        headers, rows = parse_csv_upload(content)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    suggested_mapping = auto_detect_mapping(headers)
    batch = ImportBatch(
        filename=file.filename or "orders.csv",
        smtp_account_id=parsed_acct_id,
        client_key=parsed_acct_client,
        sending_domain=parsed_acct_domain,
        template_version_id=parsed_tpl_ver_id,
        output_format=clean_out_fmt,
        template_pinned=has_tpl_choice,
        status="UPLOADED",
        headers_json=headers,
        column_mapping_json=suggested_mapping,
        total_rows=len(rows),
        valid_rows=0,
        rejected_rows=0,
        created_orders=0,
    )
    db.add(batch)
    db.flush()

    for idx, raw_row in enumerate(rows, start=1):
        db.add(
            ImportRow(
                batch_id=batch.id,
                row_number=idx,
                raw_json=raw_row,
                mapped_json=None,
                errors_json=[],
                outcome="PENDING",
            )
        )

    db.commit()
    meta = _describe_batch_bindings(db, batch)
    return ImportUploadOut(
        batch_id=batch.id,
        filename=batch.filename,
        headers=headers,
        suggested_mapping=suggested_mapping,
        sample_rows=rows[:5],
        total_rows=len(rows),
        **meta,
    )


@router.patch("/{batch_id}/template", response_model=ImportCommitOut)
def update_import_batch_template(
    batch_id: uuid.UUID,
    payload: ImportBatchTemplateIn,
    db: Session = Depends(get_db),
) -> ImportCommitOut:
    """Bind or update the invoice template version and output format on an import batch and its PENDING orders."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found.")

    ver: TemplateVersion | None = None
    if payload.template_version_id is not None:
        ver = (
            db.execute(
                select(TemplateVersion)
                .options(joinedload(TemplateVersion.template))
                .where(TemplateVersion.id == payload.template_version_id)
            )
            .unique()
            .scalar_one_or_none()
        )
        if ver is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected template version not found.")

    batch_orders = list(
        db.execute(
            select(Order).options(joinedload(Order.invoice)).where(Order.import_batch_id == batch.id)
        )
        .unique()
        .scalars()
    )
    for ord_row in batch_orders:
        if ord_row.status in ("QUEUED", "SENT", "SENDING"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot change batch template because order {ord_row.order_number} is already {ord_row.status}.",
            )

    batch.template_version_id = payload.template_version_id
    batch.output_format = payload.output_format
    batch.template_pinned = True

    settings_row = db.execute(select(Settings)).scalar_one_or_none()
    default_out = (
        (settings_row.default_invoice_output if settings_row and settings_row.default_invoice_output else None)
        or get_app_settings().invoice_output
        or "pdf_text"
    )
    eff_out = payload.output_format or (ver.output_format if ver and ver.output_format else None) or default_out
    new_label = format_template_label(ver)

    for ord_row in batch_orders:
        if ord_row.status != "CANCELLED" and ord_row.invoice is not None:
            old_lbl = str(ord_row.invoice.template_version_id or "default")
            ord_row.invoice.template_version_id = payload.template_version_id
            ord_row.invoice.output_format = eff_out
            ord_row.invoice.use_active_template = False
            record_order_audit(
                db,
                order_id=ord_row.id,
                action="EDIT_BATCH_TEMPLATE",
                field_name="template_and_format",
                old_value=old_lbl,
                new_value=f"{new_label} [{eff_out}]",
                reason="Updated import batch template & output format",
            )

    db.commit()
    meta = _describe_batch_bindings(db, batch)
    return ImportCommitOut(
        batch_id=batch.id,
        status=batch.status,
        created_orders=batch.created_orders,
        already_committed=batch.status == "IMPORTED",
        **meta,
    )


@router.patch("/{batch_id}/smtp-account", response_model=ImportCommitOut)
def update_import_batch_smtp_account(
    batch_id: uuid.UUID,
    payload: ImportBatchSmtpIn,
    db: Session = Depends(get_db),
) -> ImportCommitOut:
    """Assign or change the SMTP sender account bound to an import batch and its PENDING orders."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found.")

    new_acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == payload.smtp_account_id)).scalar_one_or_none()
    if new_acct is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SMTP account not found.")

    batch_orders = list(
        db.execute(select(Order).where(Order.import_batch_id == batch.id)).scalars()
    )
    for ord_row in batch_orders:
        if ord_row.status in ("QUEUED", "SENT", "SENDING"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot change batch SMTP account because order {ord_row.order_number} is already {ord_row.status}.",
            )

    old_id = batch.smtp_account_id
    new_client_key = (new_acct.client_key or "").strip()
    new_sending_domain = (
        (new_acct.sender_domain or "").strip().lower()
        or (new_acct.sender_email.split("@", 1)[1].strip().lower() if "@" in new_acct.sender_email else "")
    ) or None
    batch.smtp_account_id = new_acct.id
    batch.client_key = new_client_key
    batch.sending_domain = new_sending_domain
    for ord_row in batch_orders:
        if ord_row.status != "CANCELLED":
            ord_row.smtp_account_id = new_acct.id
            ord_row.client_key = new_client_key
            ord_row.sending_domain = new_sending_domain
            record_order_audit(
                db,
                order_id=ord_row.id,
                action="EDIT_BATCH_SMTP_ACCOUNT",
                field_name="smtp_account_id",
                old_value=str(old_id) if old_id else None,
                new_value=f"{new_acct.name} ({new_acct.sender_email})",
                reason="Updated pending import batch SMTP binding",
            )
    db.commit()
    meta = _describe_batch_bindings(db, batch)
    return ImportCommitOut(
        batch_id=batch.id,
        status=batch.status,
        created_orders=batch.created_orders,
        already_committed=batch.status == "IMPORTED",
        **meta,
    )


@router.post("/{batch_id}/validate", response_model=ImportValidateOut)
def validate_import_batch(
    batch_id: uuid.UUID,
    payload: ImportValidateIn,
    db: Session = Depends(get_db),
) -> ImportValidateOut:
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found.")
    if batch.status == "IMPORTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This CSV batch has already been imported.",
        )

    cleaned_mapping: dict[str, str | None] = {
        field: (payload.column_mapping.get(field) or None) for field in ALL_TARGET_FIELDS
    }
    batch.column_mapping_json = cleaned_mapping

    missing_required = [field for field in REQUIRED_FIELDS if not cleaned_mapping.get(field)]
    if missing_required:
        batch.status = "UPLOADED"
        db.commit()
        meta = _describe_batch_bindings(db, batch)
        return ImportValidateOut(
            batch_id=batch.id,
            status=batch.status,
            total_rows=batch.total_rows,
            **meta,
            valid_rows=0,
            rejected_rows=0,
            missing_required_fields=missing_required,
            rejected_preview=[],
            grouped_orders=[],
        )

    rows = list(
        db.execute(
            select(ImportRow).where(ImportRow.batch_id == batch.id).order_by(ImportRow.row_number.asc())
        ).scalars()
    )

    valid_row_payloads: list[dict] = []
    rejected_preview: list[RejectedRowOut] = []
    valid_count = 0
    rejected_count = 0

    auto_fix = load_effective_queue_settings(db).auto_fix_emails
    email_corrections: list[EmailCorrectionOut] = []
    for row in rows:
        result = validate_csv_row(row.row_number, row.raw_json, cleaned_mapping, autocorrect_email=auto_fix)
        if result.is_valid and result.mapped is not None:
            if result.email_correction is not None:
                email_corrections.append(
                    EmailCorrectionOut(
                        row_number=row.row_number,
                        original=result.email_correction.original,
                        corrected=result.mapped["customer_email"],
                        reason=result.email_correction.reason,
                    )
                )
            row.mapped_json = result.mapped
            row.errors_json = []
            row.outcome = "VALID"
            valid_count += 1
            valid_row_payloads.append({"row_number": row.row_number, "mapped": result.mapped})
        else:
            row.mapped_json = None
            row.errors_json = result.errors
            row.outcome = "REJECTED"
            rejected_count += 1
            rejected_preview.append(
                RejectedRowOut(
                    row_number=row.row_number,
                    raw_data=row.raw_json,
                    errors=[RowErrorOut(field=e["field"], message=e["message"]) for e in result.errors],
                )
            )

    grouped_orders_raw = group_valid_rows(valid_row_payloads)
    grouped_orders = [
        GroupedOrderPreviewOut(
            customer_name=g["customer_name"],
            customer_email=g["customer_email"],
            address=g["address"],
            source_order_reference=g["source_order_reference"],
            order_date=g["order_date"],
            currency=g["currency"],
            subtotal=g["subtotal"],
            tax=g["tax"],
            discount=g["discount"],
            shipping=g["shipping"],
            grand_total=g["grand_total"],
            items=[
                GroupedItemPreviewOut(
                    product_name=item["product_name"],
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    line_total=item["line_total"],
                )
                for item in g["items"]
            ],
        )
        for g in grouped_orders_raw
    ]

    batch.valid_rows = valid_count
    batch.rejected_rows = rejected_count
    batch.status = "VALIDATED"
    db.commit()

    meta = _describe_batch_bindings(db, batch)
    return ImportValidateOut(
        batch_id=batch.id,
        status=batch.status,
        total_rows=batch.total_rows,
        **meta,
        valid_rows=valid_count,
        rejected_rows=rejected_count,
        missing_required_fields=[],
        rejected_preview=rejected_preview,
        grouped_orders=grouped_orders,
        email_corrections=email_corrections,
    )


@router.get("/{batch_id}/rejected.csv")
def download_rejected_rows(batch_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found.")

    rejected = list(
        db.execute(
            select(ImportRow)
            .where(ImportRow.batch_id == batch.id, ImportRow.outcome == "REJECTED")
            .order_by(ImportRow.row_number.asc())
        ).scalars()
    )
    csv_text = build_rejected_rows_csv(
        batch.headers_json,
        [{"raw_json": r.raw_json, "errors_json": r.errors_json} for r in rejected],
    )
    safe_name = batch.filename.replace('"', "")
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="rejected_{safe_name}"'},
    )


@router.post("/{batch_id}/commit", response_model=ImportCommitOut)
def commit_import_batch(
    batch_id: uuid.UUID,
    payload: ImportCommitIn | None = None,
    db: Session = Depends(get_db),
) -> ImportCommitOut:
    batch = db.execute(
        select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()
    ).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found.")

    if batch.status == "IMPORTED":
        meta = _describe_batch_bindings(db, batch)
        return ImportCommitOut(
            batch_id=batch.id,
            status=batch.status,
            created_orders=batch.created_orders,
            already_committed=True,
            **meta,
        )

    if batch.status != "VALIDATED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please map columns and validate rows before importing.",
        )

    chosen_acct_id = (payload.smtp_account_id if payload and payload.smtp_account_id else None) or batch.smtp_account_id
    all_accts = list(db.execute(select(SmtpAccount).order_by(SmtpAccount.created_at.asc())).scalars())
    if chosen_acct_id is not None:
        acct = next((a for a in all_accts if a.id == chosen_acct_id), None)
        if acct is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected SMTP account not found.")
    elif len(all_accts) == 1:
        chosen_acct_id = all_accts[0].id
    elif len(all_accts) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please assign this import batch to one SMTP account (store sender) before importing.",
        )

    batch.smtp_account_id = chosen_acct_id
    chosen_acct = next((a for a in all_accts if a.id == chosen_acct_id), None) if chosen_acct_id else None
    batch_client_key = (chosen_acct.client_key or "").strip() if chosen_acct else ""
    batch_sending_domain = (
        (
            (chosen_acct.sender_domain or "").strip().lower()
            or (chosen_acct.sender_email.split("@", 1)[1].strip().lower() if "@" in chosen_acct.sender_email else "")
        )
        or None
        if chosen_acct
        else None
    )
    batch.client_key = batch_client_key
    batch.sending_domain = batch_sending_domain

    if payload is not None and (
        payload.pin_template
        or payload.template_version_id is not None
        or payload.output_format is not None
    ):
        if payload.template_version_id is not None:
            if db.execute(select(TemplateVersion).where(TemplateVersion.id == payload.template_version_id)).scalar_one_or_none() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected template version not found.")
        batch.template_version_id = payload.template_version_id
        batch.output_format = payload.output_format
        batch.template_pinned = True

    valid_rows = list(
        db.execute(
            select(ImportRow)
            .where(ImportRow.batch_id == batch.id, ImportRow.outcome == "VALID")
            .order_by(ImportRow.row_number.asc())
        ).scalars()
    )
    if not valid_rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="There are no valid rows to import.",
        )

    grouped_orders = group_valid_rows(
        [{"row_number": r.row_number, "mapped": r.mapped_json} for r in valid_rows if r.mapped_json]
    )
    created_orders = create_orders_from_groups(
        db,
        grouped_orders,
        import_batch_id=batch.id,
        smtp_account_id=chosen_acct_id,
        client_key=batch_client_key,
        sending_domain=batch_sending_domain,
        template_version_id=batch.template_version_id,
        output_format=batch.output_format,
        template_pinned=bool(batch.template_pinned),
    )

    for row in valid_rows:
        row.outcome = "IMPORTED"

    batch.status = "IMPORTED"
    batch.created_orders = len(created_orders)
    db.commit()

    meta = _describe_batch_bindings(db, batch)
    return ImportCommitOut(
        batch_id=batch.id,
        status=batch.status,
        created_orders=len(created_orders),
        already_committed=False,
        **meta,
    )
