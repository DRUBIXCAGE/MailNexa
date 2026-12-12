from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, time, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.listing import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, day_end, day_start, resolve_tz, set_total_header
from app.core.config import get_app_settings
from app.core.database import get_db
from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.order import Order
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.models.templates import TemplateFont
from app.modules.queue.concurrency import acquire_render_slot
from app.modules.templates.html_engine import TemplateRenderError, resolve_business_profile
from app.modules.templates.renderer import render_invoice_pdf_bytes_for_order, resolve_render_target
from app.schemas.orders import (
    BulkCancelOrdersIn,
    BulkCancelOrdersOut,
    CancelOrderIn,
    CreateInvoiceVersionIn,
    InvoicePreviewOut,
    OrderAmountsUpdateIn,
    OrderAuditLogOut,
    OrderContactUpdateIn,
    OrderDetailOut,
    OrderItemOut,
    OrderListItemOut,
    OrderRenderPreferenceIn,
    OrderSmtpAccountIn,
)
from app.services.order_service import (
    bulk_cancel_orders,
    cancel_pending_order,
    create_new_invoice_version,
    update_order_render_preference,
    update_order_smtp_account,
    update_pending_order_amounts,
    update_pending_order_contact,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


def _summarize_products(order: Order) -> str:
    if not order.items:
        return "No items"
    first = order.items[0].product_name
    if len(order.items) == 1:
        return first
    return f"{first} (+{len(order.items) - 1} more)"


def _query_filtered_orders(
    db: Session,
    *,
    status_filter: str | None = None,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    smtp_account_id: uuid.UUID | None = None,
    tz: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    with_total: bool = False,
) -> list[Order] | tuple[list[Order], int]:
    zone = resolve_tz(tz)
    stmt = (
        select(Order)
        .join(Customer, Order.customer_id == Customer.id)
        .join(Invoice, Invoice.order_id == Order.id)
    )

    if status_filter and status_filter.strip():
        st = status_filter.strip().upper()
        if st == "PENDING":
            stmt = stmt.where(Invoice.send_status == "PENDING", Order.status != "CANCELLED")
        elif st in ("ACCEPTED", "SENT", "ACCEPTED_SENT"):
            stmt = stmt.where(or_(Invoice.send_status == "ACCEPTED", Order.status == "SENT"))
        elif st == "CANCELLED":
            stmt = stmt.where(or_(Order.status == "CANCELLED", Invoice.send_status == "CANCELLED"))
        elif st == "FAILED":
            stmt = stmt.where(Invoice.send_status.in_(("FAILED", "REJECTED")))
        else:
            stmt = stmt.where(Invoice.send_status == st)

    if search and search.strip():
        pat = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Customer.email.ilike(pat),
                Customer.name.ilike(pat),
                Order.order_number.ilike(pat),
            )
        )

    if date_from is not None:
        start_dt = day_start(date_from, zone)
        stmt = stmt.where(
            or_(
                Order.order_date >= date_from,
                and_(Order.order_date.is_(None), Order.created_at >= start_dt),
            )
        )

    if date_to is not None:
        end_dt = day_end(date_to, zone)
        stmt = stmt.where(
            or_(
                Order.order_date <= date_to,
                and_(Order.order_date.is_(None), Order.created_at <= end_dt),
            )
        )

    if smtp_account_id is not None:
        stmt = stmt.where(Order.smtp_account_id == smtp_account_id)

    total = 0
    if with_total:
        total = int(db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one())

    page = (
        stmt.options(
            selectinload(Order.customer),
            selectinload(Order.invoice),
            selectinload(Order.items),
            selectinload(Order.smtp_account).selectinload(SmtpAccount.billing_profile),
            selectinload(Order.billing_profile),
            selectinload(Order.import_batch),
        )
        .order_by(Order.created_at.desc(), Order.id.desc())
        .offset(offset)
    )
    if limit is not None:
        page = page.limit(limit)
    orders = list(db.execute(page).scalars())
    return (orders, total) if with_total else orders


@router.get("", response_model=list[OrderListItemOut])
def list_orders(
    response: Response,
    status_filter: str | None = None,
    status: str | None = None,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    smtp_account_id: uuid.UUID | None = None,
    tz: str | None = None,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> list[OrderListItemOut]:
    orders, total = _query_filtered_orders(
        db,
        status_filter=status_filter or status,
        search=search,
        date_from=date_from,
        date_to=date_to,
        smtp_account_id=smtp_account_id,
        tz=tz,
        limit=limit,
        offset=offset,
        with_total=True,
    )
    set_total_header(response, total)
    # resolve_render_target only depends on these invoice fields; most orders share them,
    # so resolve each combination once per request instead of ~5 queries per order.
    target_cache: dict[tuple, object] = {}
    out: list[OrderListItemOut] = []
    for o in orders:
        if o.invoice is not None:
            cache_key = (
                o.invoice.template_version_id,
                o.invoice.output_format,
                bool(o.invoice.use_active_template),
            )
            target = target_cache.get(cache_key)
            if target is None:
                target = resolve_render_target(db, o.invoice)
                target_cache[cache_key] = target
            use_active = bool(o.invoice.use_active_template)
            rec_ver_id = o.invoice.template_version_id
            rec_label = target.recorded_template_label
            rec_out = target.recorded_output_format
            act_ver_id = target.active_version.id if target.active_version else None
            act_label = target.active_template_label
            act_out = target.active_output_format
            eff_label = target.template_label
            eff_out = target.output_format
            differs = target.differs_from_active
        else:
            use_active = True
            rec_ver_id = None
            rec_label = "Default (Blank Details Canvas)"
            rec_out = "pdf_text"
            act_ver_id = None
            act_label = "Default (Blank Details Canvas)"
            act_out = "pdf_text"
            eff_label = "Default (Blank Details Canvas)"
            eff_out = "pdf_text"
            differs = False

        acct = o.smtp_account
        eff_bp = o.billing_profile or (acct.billing_profile if acct else None)
        out.append(
            OrderListItemOut(
                id=o.id,
                order_number=o.order_number,
                invoice_number=o.invoice.invoice_number if o.invoice else None,
                invoice_version=o.invoice.version if o.invoice else 1,
                customer_name=o.customer.name,
                customer_email=o.customer.email,
                product_summary=_summarize_products(o),
                items_count=len(o.items),
                currency=o.currency,
                grand_total=o.grand_total,
                order_status=o.status,
                send_status=o.invoice.send_status if o.invoice else "PENDING",
                order_date=o.order_date,
                cancelled_at=o.cancelled_at,
                cancel_reason=o.cancel_reason,
                use_active_template=use_active,
                recorded_template_version_id=rec_ver_id,
                recorded_template_label=rec_label,
                recorded_output_format=rec_out,
                active_template_version_id=act_ver_id,
                active_template_label=act_label,
                active_output_format=act_out,
                effective_template_label=eff_label,
                effective_output_format=eff_out,
                template_differs_from_active=differs,
                import_batch_id=o.import_batch_id,
                batch_filename=o.import_batch.filename if o.import_batch else None,
                smtp_account_id=acct.id if acct else o.smtp_account_id,
                smtp_account_name=acct.name if acct else None,
                smtp_provider=acct.provider if acct else None,
                smtp_sender_email=acct.sender_email if acct else None,
                smtp_sender_domain=acct.sender_domain if acct else None,
                billing_profile_id=eff_bp.id if eff_bp else None,
                billing_profile_name=eff_bp.profile_name if eff_bp else None,
                created_at=o.created_at,
            )
        )
    return out


@router.get("/export.csv")
def export_orders_csv(
    status_filter: str | None = None,
    status: str | None = None,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    smtp_account_id: uuid.UUID | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    orders = _query_filtered_orders(
        db,
        status_filter=status_filter or status,
        search=search,
        date_from=date_from,
        date_to=date_to,
        smtp_account_id=smtp_account_id,
        tz=tz,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "order_number",
            "invoice_number",
            "invoice_version",
            "customer_name",
            "customer_email",
            "product_summary",
            "currency",
            "grand_total",
            "order_status",
            "send_status",
            "smtp_account",
            "smtp_sender_email",
            "order_date",
            "cancel_reason",
            "created_at",
        ]
    )
    for o in orders:
        acct = o.smtp_account
        writer.writerow(
            [
                o.order_number,
                o.invoice.invoice_number if o.invoice else "",
                o.invoice.version if o.invoice else 1,
                o.customer.name,
                o.customer.email,
                _summarize_products(o),
                o.currency,
                f"{o.grand_total:.2f}",
                o.status,
                o.invoice.send_status if o.invoice else "PENDING",
                acct.name if acct else "",
                acct.sender_email if acct else "",
                o.order_date.isoformat() if o.order_date else "",
                o.cancel_reason or "",
                o.created_at.isoformat(),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="mailnexa_orders.csv"'},
    )


@router.post("/bulk-cancel", response_model=BulkCancelOrdersOut)
def bulk_cancel_orders_endpoint(
    payload: BulkCancelOrdersIn,
    db: Session = Depends(get_db),
) -> BulkCancelOrdersOut:
    try:
        res = bulk_cancel_orders(db, order_ids=payload.order_ids, reason=payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return BulkCancelOrdersOut(**res)


def _get_order_or_404(db: Session, order_id: uuid.UUID) -> Order:
    order = (
        db.execute(
            select(Order)
            .options(
                joinedload(Order.customer),
                joinedload(Order.invoice),
                joinedload(Order.items),
                joinedload(Order.audit_logs),
                joinedload(Order.smtp_account).joinedload(SmtpAccount.billing_profile),
                joinedload(Order.billing_profile),
                joinedload(Order.import_batch),
            )
            .where(Order.id == order_id)
        )
        .unique()
        .scalar_one_or_none()
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    return order


def _to_order_detail_out(o: Order, db: Session) -> OrderDetailOut:
    if o.invoice is not None:
        target = resolve_render_target(db, o.invoice)
        use_active = bool(o.invoice.use_active_template)
        rec_ver_id = o.invoice.template_version_id
        rec_label = target.recorded_template_label
        rec_out = target.recorded_output_format
        act_ver_id = target.active_version.id if target.active_version else None
        act_label = target.active_template_label
        act_out = target.active_output_format
        eff_label = target.template_label
        eff_out = target.output_format
        differs = target.differs_from_active
    else:
        use_active = True
        rec_ver_id = None
        rec_label = "Default (Blank Details Canvas)"
        rec_out = "pdf_text"
        act_ver_id = None
        act_label = "Default (Blank Details Canvas)"
        act_out = "pdf_text"
        eff_label = "Default (Blank Details Canvas)"
        eff_out = "pdf_text"
        differs = False

    eff_bp = o.billing_profile or (o.smtp_account.billing_profile if o.smtp_account else None)
    return OrderDetailOut(
        id=o.id,
        order_number=o.order_number,
        invoice_number=o.invoice.invoice_number if o.invoice else None,
        invoice_version=o.invoice.version if o.invoice else 1,
        customer_name=o.customer.name,
        customer_email=o.customer.email,
        customer_address=o.customer.address,
        customer_company=o.customer_company or o.customer.company,
        customer_phone=o.customer_phone or o.customer.phone,
        customer_tax_id=o.customer_gstin or o.customer.gstin,
        po_number=o.po_number,
        payment_terms=o.payment_terms,
        due_date=o.due_date,
        tax_label=o.tax_label or "Tax",
        invoice_notes=o.invoice_notes,
        source_order_reference=o.source_order_reference,
        order_date=o.order_date,
        currency=o.currency,
        subtotal=o.subtotal,
        tax=o.tax,
        discount=o.discount,
        shipping=o.shipping,
        grand_total=o.grand_total,
        order_status=o.status,
        send_status=o.invoice.send_status if o.invoice else "PENDING",
        generation_status=o.invoice.generation_status if o.invoice else "READY",
        cancelled_at=o.cancelled_at,
        cancel_reason=o.cancel_reason,
        use_active_template=use_active,
        recorded_template_version_id=rec_ver_id,
        recorded_template_label=rec_label,
        recorded_output_format=rec_out,
        active_template_version_id=act_ver_id,
        active_template_label=act_label,
        active_output_format=act_out,
        effective_template_label=eff_label,
        effective_output_format=eff_out,
        template_differs_from_active=differs,
        import_batch_id=o.import_batch_id,
        batch_filename=o.import_batch.filename if o.import_batch else None,
        smtp_account_id=o.smtp_account.id if o.smtp_account else o.smtp_account_id,
        smtp_account_name=o.smtp_account.name if o.smtp_account else None,
        smtp_provider=o.smtp_account.provider if o.smtp_account else None,
        smtp_sender_email=o.smtp_account.sender_email if o.smtp_account else None,
        smtp_sender_domain=o.smtp_account.sender_domain if o.smtp_account else None,
        billing_profile_id=eff_bp.id if eff_bp else None,
        billing_profile_name=eff_bp.profile_name if eff_bp else None,
        created_at=o.created_at,
        items=[
            OrderItemOut(
                id=item.id,
                product_name=item.product_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.line_total,
                position=item.position,
            )
            for item in o.items
        ],
        audit_logs=[
            OrderAuditLogOut(
                id=log.id,
                action=log.action,
                field_name=log.field_name,
                old_value=log.old_value,
                new_value=log.new_value,
                reason=log.reason,
                created_at=log.created_at,
            )
            for log in o.audit_logs
        ],
    )


@router.get("/{order_id}", response_model=OrderDetailOut)
def get_order_detail(order_id: uuid.UUID, db: Session = Depends(get_db)) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    return _to_order_detail_out(o, db)


@router.patch("/{order_id}/render-preference", response_model=OrderDetailOut)
def patch_order_render_preference(
    order_id: uuid.UUID,
    payload: OrderRenderPreferenceIn,
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    try:
        update_order_render_preference(db, o, use_active_template=payload.use_active_template)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_order_detail_out(_get_order_or_404(db, order_id), db)


@router.patch("/{order_id}/smtp-account", response_model=OrderDetailOut)
def patch_order_smtp_account(
    order_id: uuid.UUID,
    payload: OrderSmtpAccountIn,
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    try:
        update_order_smtp_account(
            db,
            o,
            smtp_account_id=payload.smtp_account_id,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_order_detail_out(_get_order_or_404(db, order_id), db)


@router.patch("/{order_id}/contact", response_model=OrderDetailOut)
def patch_order_contact(
    order_id: uuid.UUID,
    payload: OrderContactUpdateIn,
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    try:
        update_pending_order_contact(
            db,
            o,
            customer_name=payload.customer_name,
            customer_email=payload.customer_email,
            customer_address=payload.customer_address,
            customer_company=payload.customer_company,
            customer_phone=payload.customer_phone,
            customer_tax_id=payload.customer_tax_id,
            po_number=payload.po_number,
            payment_terms=payload.payment_terms,
            due_date=payload.due_date,
            tax_label=payload.tax_label,
            invoice_notes=payload.invoice_notes,
            billing_profile_id=payload.billing_profile_id,
            update_billing_profile_id="billing_profile_id" in payload.model_fields_set,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_order_detail_out(_get_order_or_404(db, order_id), db)


@router.patch("/{order_id}/amounts", response_model=OrderDetailOut)
def patch_order_amounts(
    order_id: uuid.UUID,
    payload: OrderAmountsUpdateIn,
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    try:
        update_pending_order_amounts(
            db,
            o,
            items_data=[item.model_dump() for item in payload.items],
            tax=payload.tax,
            discount=payload.discount,
            shipping=payload.shipping,
            currency=payload.currency,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_order_detail_out(_get_order_or_404(db, order_id), db)


@router.post("/{order_id}/new-invoice-version", response_model=OrderDetailOut)
def post_new_invoice_version(
    order_id: uuid.UUID,
    payload: CreateInvoiceVersionIn | None = None,
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    data = payload or CreateInvoiceVersionIn()
    try:
        create_new_invoice_version(
            db,
            o,
            customer_name=data.customer_name,
            customer_email=data.customer_email,
            customer_address=data.customer_address,
            items_data=[item.model_dump() for item in data.items] if data.items is not None else None,
            tax=data.tax,
            discount=data.discount,
            shipping=data.shipping,
            currency=data.currency,
            reason=data.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_order_detail_out(_get_order_or_404(db, order_id), db)


@router.post("/{order_id}/cancel", response_model=OrderDetailOut)
def post_cancel_order(
    order_id: uuid.UUID,
    payload: CancelOrderIn,
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    o = _get_order_or_404(db, order_id)
    try:
        cancel_pending_order(db, o, reason=payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return _to_order_detail_out(_get_order_or_404(db, order_id), db)


def _build_invoice_preview_out(o: Order, db: Session, *, use_active: bool | None = None) -> InvoicePreviewOut:
    assert o.invoice is not None
    settings = db.execute(select(Settings)).scalar_one_or_none()
    sender_name = settings.sender_name if settings and settings.sender_name else "MailNexa Sender"
    sender_email = settings.sender_email if settings and settings.sender_email else "not-configured@localhost"

    try:
        target = resolve_render_target(db, o.invoice, use_active_template=use_active)
    except TemplateRenderError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return InvoicePreviewOut(
        order_id=o.id,
        order_number=o.order_number,
        invoice_number=o.invoice.invoice_number,
        invoice_version=o.invoice.version,
        issued_at=o.invoice.issued_at,
        sender_name=sender_name,
        sender_email=sender_email,
        customer_name=o.customer.name,
        customer_email=o.customer.email,
        customer_address=o.customer.address,
        source_order_reference=o.source_order_reference,
        order_date=o.order_date,
        currency=o.currency,
        subtotal=o.subtotal,
        tax=o.tax,
        discount=o.discount,
        shipping=o.shipping,
        grand_total=o.grand_total,
        send_status=o.invoice.send_status,
        template_label=target.template_label,
        output_format=target.output_format,
        use_active_template=bool(o.invoice.use_active_template),
        preview_uses_active_template=target.uses_active_template,
        recorded_template_version_id=o.invoice.template_version_id,
        recorded_template_label=target.recorded_template_label,
        recorded_output_format=target.recorded_output_format,
        active_template_version_id=target.active_version.id if target.active_version else None,
        active_template_label=target.active_template_label,
        active_output_format=target.active_output_format,
        template_differs_from_active=target.differs_from_active,
        items=[
            OrderItemOut(
                id=item.id,
                product_name=item.product_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.line_total,
                position=item.position,
            )
            for item in o.items
        ],
    )


@router.get("/{order_id}/invoice-preview", response_model=InvoicePreviewOut)
def get_invoice_preview(
    order_id: uuid.UUID,
    use_active: bool | None = None,
    db: Session = Depends(get_db),
) -> InvoicePreviewOut:
    o = _get_order_or_404(db, order_id)
    if o.invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice metadata not found.")
    return _build_invoice_preview_out(o, db, use_active=use_active)


@router.post("/{order_id}/regenerate-preview", response_model=InvoicePreviewOut)
def regenerate_invoice_preview(
    order_id: uuid.UUID,
    use_active: bool | None = None,
    db: Session = Depends(get_db),
) -> InvoicePreviewOut:
    """Regenerate on-demand preview using the order's effective template & format (batch-bound unless overridden)."""
    o = _get_order_or_404(db, order_id)
    if o.invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice metadata not found.")

    settings = db.execute(select(Settings)).scalar_one_or_none()
    sender_name = settings.sender_name if settings and settings.sender_name else ""
    sender_email = settings.sender_email if settings and settings.sender_email else ""
    default_out = (
        settings.default_invoice_output
        if settings and settings.default_invoice_output
        else get_app_settings().invoice_output
    )
    custom_fonts = {
        f.family_key: Path(f.storage_path)
        for f in db.execute(select(TemplateFont)).scalars()
        if Path(f.storage_path).exists()
    }
    try:
        target = resolve_render_target(db, o.invoice, use_active_template=use_active)
        with acquire_render_slot():
            render_invoice_pdf_bytes_for_order(
                o,
                o.invoice,
                version=target.version,
                sender_name=sender_name,
                sender_email=sender_email,
                business_profile=resolve_business_profile(db, order=o, settings_row=settings),
                output_format_override=target.output_format,
                default_output_format=default_out,
                custom_fonts=custom_fonts,
            )
    except TemplateRenderError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return _build_invoice_preview_out(o, db, use_active=use_active)


@router.get("/{order_id}/invoice-preview.pdf")
def download_ephemeral_invoice_pdf_preview(
    order_id: uuid.UUID,
    output_format: str | None = None,
    use_active: bool | None = None,
    db: Session = Depends(get_db),
) -> Response:
    """Render an on-demand in-memory PDF preview without persisting to disk."""
    o = _get_order_or_404(db, order_id)
    if o.invoice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invoice metadata not found.")

    settings = db.execute(select(Settings)).scalar_one_or_none()
    sender_name = settings.sender_name if settings and settings.sender_name else ""
    sender_email = settings.sender_email if settings and settings.sender_email else ""
    default_out = (
        settings.default_invoice_output
        if settings and settings.default_invoice_output
        else get_app_settings().invoice_output
    )
    custom_fonts = {
        f.family_key: Path(f.storage_path)
        for f in db.execute(select(TemplateFont)).scalars()
        if Path(f.storage_path).exists()
    }
    try:
        target = resolve_render_target(
            db,
            o.invoice,
            use_active_template=use_active,
            output_format_override=output_format,
        )
        with acquire_render_slot():
            pdf_bytes, _, _ = render_invoice_pdf_bytes_for_order(
                o,
                o.invoice,
                version=target.version,
                sender_name=sender_name,
                sender_email=sender_email,
                business_profile=resolve_business_profile(db, order=o, settings_row=settings),
                output_format_override=target.output_format,
                default_output_format=default_out,
                custom_fonts=custom_fonts,
            )
    except TemplateRenderError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{o.invoice.invoice_number}.pdf"'},
    )
