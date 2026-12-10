from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_app_settings
from app.core.database import get_db
from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.order import Order, OrderItem
from app.models.settings import Settings
from app.models.templates import (
    InvoiceTemplate,
    TemplateFieldMapping,
    TemplateFont,
    TemplateVersion,
)
from app.modules.queue.concurrency import acquire_render_slot
from app.modules.templates.html_engine import (
    resolve_business_profile,
    validate_html_template,
)
from app.modules.templates.renderer import (
    AVAILABLE_DYNAMIC_FIELDS,
    default_field_mappings,
    default_items_region,
    detect_design_dimensions,
    render_invoice_pdf_bytes_for_order,
)
from app.schemas.templates import (
    EmailBodySettingsIn,
    EmailBodySettingsOut,
    InvoiceTemplateOut,
    TemplateFieldMappingOut,
    TemplateFontOut,
    TemplateVersionIn,
    TemplateVersionOut,
    TemplatesPageOut,
)

router = APIRouter(prefix="/api/templates", tags=["templates"])

ALLOWED_BG_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".html", ".htm"}


def _to_version_out(v: TemplateVersion) -> TemplateVersionOut:
    warns = list(v.validation_warnings_json or [])
    return TemplateVersionOut(
        id=v.id,
        template_id=v.template_id,
        version_number=v.version_number,
        template_format=v.template_format or "overlay",
        output_format=v.output_format,
        background_filename=v.background_filename,
        background_mime=v.background_mime,
        page_width=v.page_width,
        page_height=v.page_height,
        items_region_json=v.items_region_json,
        validation_warnings=warns,
        warnings=warns,
        field_mappings=[
            TemplateFieldMappingOut(
                id=m.id,
                field_key=m.field_key,
                label=m.label,
                x=m.x,
                y=m.y,
                width=m.width,
                height=m.height,
                font_family=m.font_family,
                font_size=m.font_size,
                color_hex=m.color_hex,
                align=m.align,  # type: ignore[arg-type]
                is_item_column=m.is_item_column,
            )
            for m in v.field_mappings
        ],
        created_at=v.created_at,
    )


def _to_template_out(t: InvoiceTemplate) -> InvoiceTemplateOut:
    versions_out = [_to_version_out(v) for v in t.versions]
    active_ver = next((v for v in versions_out if v.id == t.active_version_id), None)
    top_warnings = list((active_ver.warnings if active_ver else (versions_out[0].warnings if versions_out else [])))
    return InvoiceTemplateOut(
        id=t.id,
        name=t.name,
        description=t.description,
        is_active=t.is_active,
        active_version_id=t.active_version_id,
        warnings=top_warnings,
        versions=versions_out,
        created_at=t.created_at,
        updated_at=t.updated_at,
    )


def _load_custom_fonts_map(db: Session) -> dict[str, Path]:
    rows = list(db.execute(select(TemplateFont)).scalars())
    return {r.family_key: Path(r.storage_path) for r in rows if Path(r.storage_path).exists()}


def _email_body_out(settings: Settings | None) -> EmailBodySettingsOut:
    if settings is None:
        return EmailBodySettingsOut(
            default_invoice_output=get_app_settings().invoice_output  # type: ignore[arg-type]
        )
    warnings: list[str] = []
    if settings.custom_email_html:
        _, w1 = validate_html_template(settings.custom_email_html, require_invoice_fields=False)
        warnings.extend(w1)
    if settings.custom_email_subject:
        _, w2 = validate_html_template(settings.custom_email_subject, require_invoice_fields=False)
        warnings.extend(w2)
    return EmailBodySettingsOut(
        default_invoice_output=(settings.default_invoice_output or "pdf_text"),  # type: ignore[arg-type]
        custom_email_subject=settings.custom_email_subject,
        custom_email_html=settings.custom_email_html,
        embed_invoice_image=bool(settings.embed_invoice_image),
        warnings=warnings,
    )


@router.get("", response_model=TemplatesPageOut)
def list_templates(db: Session = Depends(get_db)) -> TemplatesPageOut:
    templates = list(
        db.execute(
            select(InvoiceTemplate)
            .options(joinedload(InvoiceTemplate.versions).joinedload(TemplateVersion.field_mappings))
            .order_by(InvoiceTemplate.created_at.desc())
        )
        .unique()
        .scalars()
    )
    fonts = list(db.execute(select(TemplateFont).order_by(TemplateFont.name.asc())).scalars())
    settings_row = db.execute(select(Settings)).scalar_one_or_none()
    return TemplatesPageOut(
        templates=[_to_template_out(t) for t in templates],
        fonts=[
            TemplateFontOut(id=f.id, name=f.name, family_key=f.family_key, created_at=f.created_at)
            for f in fonts
        ],
        available_fields=list(AVAILABLE_DYNAMIC_FIELDS),
        email_settings=_email_body_out(settings_row),
    )


@router.post("", response_model=InvoiceTemplateOut, status_code=status.HTTP_201_CREATED)
async def create_template(
    name: str = Form(...),
    description: str = Form(default=""),
    output_format: str | None = Form(default=None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> InvoiceTemplateOut:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded design file is empty.")

    orig_name = file.filename or "template.png"
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_BG_EXTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Template file must be HTML, PDF, PNG, or JPG.",
        )

    if output_format and output_format not in ("pdf_text", "pdf_image"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid output_format.")

    is_html = ext in (".html", ".htm")
    warnings: list[str] = []

    if is_html:
        try:
            html_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="HTML template must be UTF-8 encoded.",
            ) from exc

        if "\x00" in html_text or not html_text.strip() or not re.search(r"<[a-zA-Z!/?][^>]*>", html_text):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded HTML file appears empty or corrupt (no valid HTML tags found).",
            )

        missing, warnings = validate_html_template(html_text, require_invoice_fields=True)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=" ".join(missing),
            )
        mime = "text/html"
        page_w, page_h = 612.0, 792.0
        tpl_format = "html"
        mappings = []
    else:
        mime = file.content_type or ("application/pdf" if ext == ".pdf" else f"image/{ext.lstrip('.')}")
        try:
            page_w, page_h = detect_design_dimensions(raw_bytes, mime)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid design file: {exc}") from exc
        tpl_format = "overlay"
        mappings = [TemplateFieldMapping(**m) for m in default_field_mappings()]

    template_id = uuid.uuid4()
    storage_dir = get_app_settings().template_storage_path / str(template_id)
    storage_dir.mkdir(parents=True, exist_ok=True)
    safe_filename = re.sub(r"[^a-zA-Z0-9._-]+", "_", orig_name)
    asset_path = (storage_dir / f"v1_{safe_filename}").resolve()
    asset_path.write_bytes(raw_bytes)

    tpl = InvoiceTemplate(
        id=template_id,
        name=name.strip(),
        description=description.strip() or None,
        is_active=False,
    )
    db.add(tpl)
    db.flush()

    version = TemplateVersion(
        id=uuid.uuid4(),
        template_id=tpl.id,
        version_number=1,
        template_format=tpl_format,
        output_format=output_format or None,
        background_filename=orig_name,
        background_mime=mime,
        background_storage_path=str(asset_path),
        page_width=page_w,
        page_height=page_h,
        items_region_json=default_items_region(),
        validation_warnings_json=warnings,
        field_mappings=mappings,
    )
    db.add(version)
    db.flush()
    tpl.active_version_id = version.id
    db.commit()

    refreshed = (
        db.execute(
            select(InvoiceTemplate)
            .options(joinedload(InvoiceTemplate.versions).joinedload(TemplateVersion.field_mappings))
            .where(InvoiceTemplate.id == tpl.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_template_out(refreshed)


@router.post("/{template_id}/versions", response_model=TemplateVersionOut, status_code=status.HTTP_201_CREATED)
def save_new_template_version(
    template_id: uuid.UUID,
    payload: TemplateVersionIn,
    db: Session = Depends(get_db),
) -> TemplateVersionOut:
    tpl = (
        db.execute(
            select(InvoiceTemplate)
            .options(joinedload(InvoiceTemplate.versions))
            .where(InvoiceTemplate.id == template_id)
        )
        .unique()
        .scalar_one_or_none()
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found.")

    latest = tpl.versions[0] if tpl.versions else None
    if latest is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Template has no base version.")

    next_num = max(v.version_number for v in tpl.versions) + 1
    tpl_format = latest.template_format or "overlay"
    bg_path_str = latest.background_storage_path
    warnings = list(latest.validation_warnings_json or [])

    if tpl_format == "html" and payload.html_content is not None:
        if (
            "\x00" in payload.html_content
            or not payload.html_content.strip()
            or not re.search(r"<[a-zA-Z!/?][^>]*>", payload.html_content)
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="HTML content appears empty or corrupt (no valid HTML tags found).",
            )
        missing, warnings = validate_html_template(payload.html_content, require_invoice_fields=True)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=" ".join(missing),
            )
        storage_dir = get_app_settings().template_storage_path / str(tpl.id)
        storage_dir.mkdir(parents=True, exist_ok=True)
        safe_filename = re.sub(r"[^a-zA-Z0-9._-]+", "_", latest.background_filename)
        new_path = (storage_dir / f"v{next_num}_{safe_filename}").resolve()
        new_path.write_text(payload.html_content, encoding="utf-8")
        bg_path_str = str(new_path)

    version = TemplateVersion(
        id=uuid.uuid4(),
        template_id=tpl.id,
        version_number=next_num,
        template_format=tpl_format,
        output_format=payload.output_format if payload.output_format is not None else latest.output_format,
        background_filename=latest.background_filename,
        background_mime=latest.background_mime,
        background_storage_path=bg_path_str,
        page_width=latest.page_width,
        page_height=latest.page_height,
        items_region_json=payload.items_region.model_dump(),
        validation_warnings_json=warnings,
        field_mappings=[TemplateFieldMapping(**m.model_dump()) for m in payload.field_mappings],
    )
    db.add(version)
    db.flush()
    tpl.active_version_id = version.id
    db.commit()

    refreshed = (
        db.execute(
            select(TemplateVersion)
            .options(joinedload(TemplateVersion.field_mappings))
            .where(TemplateVersion.id == version.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_version_out(refreshed)


@router.post("/{template_id}/activate", response_model=InvoiceTemplateOut)
def activate_template(
    template_id: uuid.UUID,
    version_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
) -> InvoiceTemplateOut:
    all_tpls = list(db.execute(select(InvoiceTemplate)).scalars())
    target = next((t for t in all_tpls if t.id == template_id), None)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found.")

    for t in all_tpls:
        t.is_active = t.id == template_id

    if version_id is not None:
        ver = db.execute(
            select(TemplateVersion).where(
                TemplateVersion.id == version_id,
                TemplateVersion.template_id == template_id,
            )
        ).scalar_one_or_none()
        if ver is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template version not found.")
        target.active_version_id = ver.id

    db.commit()
    refreshed = (
        db.execute(
            select(InvoiceTemplate)
            .options(joinedload(InvoiceTemplate.versions).joinedload(TemplateVersion.field_mappings))
            .where(InvoiceTemplate.id == template_id)
        )
        .unique()
        .scalar_one()
    )
    return _to_template_out(refreshed)


@router.post("/deactivate")
def deactivate_custom_templates(db: Session = Depends(get_db)) -> dict[str, str]:
    for t in db.execute(select(InvoiceTemplate)).scalars():
        t.is_active = False
    db.commit()
    return {"status": "ok"}


@router.post("/fonts", response_model=TemplateFontOut, status_code=status.HTTP_201_CREATED)
async def upload_custom_font(
    name: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> TemplateFontOut:
    raw = await file.read()
    orig_name = file.filename or "font.ttf"
    if Path(orig_name).suffix.lower() != ".ttf":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .ttf font files are supported.")
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded font file is empty.")

    family_key = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip())[:48] or f"CustomFont_{uuid.uuid4().hex[:6]}"
    fonts_dir = get_app_settings().template_storage_path / "fonts"
    fonts_dir.mkdir(parents=True, exist_ok=True)
    font_path = (fonts_dir / f"{family_key}_{uuid.uuid4().hex[:6]}.ttf").resolve()
    font_path.write_bytes(raw)

    font = TemplateFont(
        name=name.strip(),
        family_key=family_key,
        storage_path=str(font_path),
    )
    db.add(font)
    db.commit()
    db.refresh(font)
    return TemplateFontOut(
        id=font.id,
        name=font.name,
        family_key=font.family_key,
        created_at=font.created_at,
    )


@router.get("/email-body", response_model=EmailBodySettingsOut)
def get_email_body_settings(db: Session = Depends(get_db)) -> EmailBodySettingsOut:
    row = db.execute(select(Settings)).scalar_one_or_none()
    return _email_body_out(row)


@router.put("/email-body", response_model=EmailBodySettingsOut)
def save_email_body_settings(payload: EmailBodySettingsIn, db: Session = Depends(get_db)) -> EmailBodySettingsOut:
    row = db.execute(select(Settings)).scalar_one_or_none()
    if row is None:
        row = Settings()
        db.add(row)
    row.default_invoice_output = payload.default_invoice_output
    row.custom_email_subject = payload.custom_email_subject.strip() if payload.custom_email_subject else None
    row.custom_email_html = payload.custom_email_html if (payload.custom_email_html and payload.custom_email_html.strip()) else None
    row.embed_invoice_image = payload.embed_invoice_image
    db.commit()
    db.refresh(row)
    return _email_body_out(row)


@router.post("/email-body/upload", response_model=EmailBodySettingsOut)
async def upload_email_body_html(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> EmailBodySettingsOut:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded HTML email file is empty.")
    try:
        html_text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="HTML file must be UTF-8.") from exc

    row = db.execute(select(Settings)).scalar_one_or_none()
    if row is None:
        row = Settings()
        db.add(row)
    row.custom_email_html = html_text
    db.commit()
    db.refresh(row)
    return _email_body_out(row)


@router.get("/versions/{version_id}/html")
def get_template_html_source(version_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    ver = db.execute(select(TemplateVersion).where(TemplateVersion.id == version_id)).scalar_one_or_none()
    if ver is None or (ver.template_format or "overlay") != "html":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="HTML template version not found.")
    path = Path(ver.background_storage_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="HTML template file not found on disk.")
    return Response(content=path.read_text(encoding="utf-8"), media_type="text/html; charset=utf-8")


@router.get("/versions/{version_id}/background")
def get_template_background(version_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    ver = db.execute(select(TemplateVersion).where(TemplateVersion.id == version_id)).scalar_one_or_none()
    if ver is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template version not found.")
    path = Path(ver.background_storage_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Background asset not found on disk.")
    return Response(content=path.read_bytes(), media_type=ver.background_mime)


@router.get("/versions/{version_id}/preview.pdf")
def preview_template_version_pdf(
    version_id: uuid.UUID,
    items_count: int = 3,
    output_format: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    ver = (
        db.execute(
            select(TemplateVersion)
            .options(joinedload(TemplateVersion.field_mappings))
            .where(TemplateVersion.id == version_id)
        )
        .unique()
        .scalar_one_or_none()
    )
    if ver is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template version not found.")

    settings = db.execute(select(Settings)).scalar_one_or_none()
    sender_name = settings.sender_name if settings and settings.sender_name else "MailNexa Demo Business"
    sender_email = settings.sender_email if settings and settings.sender_email else "billing@example.com"
    default_out = (
        settings.default_invoice_output
        if settings and settings.default_invoice_output
        else get_app_settings().invoice_output
    )

    cust = Customer(
        id=uuid.uuid4(),
        name="Alice Johnson",
        email="alice@example.com",
        address="42 Maple Street\nAustin, TX 78701",
    )
    count = max(1, min(items_count, 30))
    items = [
        OrderItem(
            id=uuid.uuid4(),
            product_name=f"Sample Line Item #{i + 1}",
            quantity=Decimal("2"),
            unit_price=Decimal("25.00"),
            line_total=Decimal("50.00"),
            position=i,
        )
        for i in range(count)
    ]
    subtotal = Decimal("50.00") * count
    tax = Decimal("10.00")
    discount = Decimal("5.00")
    shipping = Decimal("8.00")
    grand_total = subtotal + tax - discount + shipping

    order = Order(
        id=uuid.uuid4(),
        order_number="ORD-2026-000001",
        customer_id=cust.id,
        currency="USD",
        subtotal=subtotal,
        tax=tax,
        discount=discount,
        shipping=shipping,
        grand_total=grand_total,
        status="CREATED",
        customer=cust,
        items=items,
    )
    invoice = Invoice(
        id=uuid.uuid4(),
        invoice_number="INV-2026-000001",
        order_id=order.id,
        currency="USD",
        subtotal=subtotal,
        tax=tax,
        discount=discount,
        shipping=shipping,
        grand_total=grand_total,
        generation_status="READY",
        send_status="PENDING",
        issued_at=datetime.now(timezone.utc),
    )

    custom_fonts = _load_custom_fonts_map(db)
    with acquire_render_slot():
        pdf_bytes, _, _ = render_invoice_pdf_bytes_for_order(
            order,
            invoice,
            version=ver,
            sender_name=sender_name,
            sender_email=sender_email,
            business_profile=resolve_business_profile(db, settings_row=settings),
            output_format_override=output_format,
            default_output_format=default_out,
            custom_fonts=custom_fonts,
        )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="template_preview.pdf"'},
    )
