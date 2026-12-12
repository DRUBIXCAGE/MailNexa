from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from email_validator import validate_email
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_app_settings
from app.models.billing_profile import BillingProfile
from app.models.customer import Customer
from app.models.invoice import Invoice
from app.models.order import Order, OrderAuditLog, OrderItem, utcnow
from app.models.settings import Settings
from app.models.smtp_account import SmtpAccount
from app.models.templates import InvoiceTemplate, TemplateVersion
from app.services.csv_import_service import _explain_email_error
from app.services.sequence_service import next_invoice_number, next_order_number

MONEY_QUANT = Decimal("0.01")


def _derive_pool_identity(acct: SmtpAccount | None) -> tuple[str, str]:
    if acct is None:
        return "", ""
    domain = (acct.sender_domain or "").strip().lower()
    if not domain and acct.sender_email and "@" in acct.sender_email:
        domain = acct.sender_email.split("@", 1)[1].strip().lower()
    return (acct.client_key or "").strip(), domain


def create_orders_from_groups(
    db: Session,
    grouped_orders: list[dict],
    *,
    import_batch_id: uuid.UUID | None = None,
    smtp_account_id: uuid.UUID | None = None,
    client_key: str | None = None,
    sending_domain: str | None = None,
    template_version_id: uuid.UUID | None = None,
    output_format: str | None = None,
    template_pinned: bool = False,
) -> list[Order]:
    """Persist customers, orders, line items, and metadata-only invoices using exact Decimal math."""
    created_orders: list[Order] = []

    resolved_client_key = (client_key or "").strip() if client_key is not None else ""
    resolved_sending_domain = (sending_domain or "").strip().lower() if sending_domain is not None else ""
    if smtp_account_id is not None and (client_key is None or sending_domain is None):
        bound_acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == smtp_account_id)).scalar_one_or_none()
        derived_client, derived_domain = _derive_pool_identity(bound_acct)
        if client_key is None:
            resolved_client_key = derived_client
        if sending_domain is None:
            resolved_sending_domain = derived_domain

    settings_row = db.execute(select(Settings)).scalar_one_or_none()
    default_out = (
        (settings_row.default_invoice_output if settings_row and settings_row.default_invoice_output else None)
        or get_app_settings().invoice_output
        or "pdf_text"
    )

    if template_pinned:
        chosen_ver: TemplateVersion | None = None
        if template_version_id is not None:
            chosen_ver = db.execute(
                select(TemplateVersion).where(TemplateVersion.id == template_version_id)
            ).scalar_one_or_none()
        creation_tpl_ver_id = template_version_id
        creation_output = (
            output_format
            or (chosen_ver.output_format if chosen_ver and chosen_ver.output_format else None)
            or default_out
        )
        initial_use_active = False
    else:
        active_tpl = db.execute(
            select(InvoiceTemplate).where(InvoiceTemplate.is_active.is_(True))
        ).scalar_one_or_none()
        active_ver: TemplateVersion | None = None
        if active_tpl and active_tpl.active_version_id:
            active_ver = db.execute(
                select(TemplateVersion).where(TemplateVersion.id == active_tpl.active_version_id)
            ).scalar_one_or_none()
        creation_tpl_ver_id = active_ver.id if active_ver else None
        creation_output = (
            (active_ver.output_format if active_ver and active_ver.output_format else None)
            or default_out
        )
        initial_use_active = True

    for group in grouped_orders:
        email = group["customer_email"].strip().lower()
        cust_name = (group.get("customer_name") or "").strip() or "Customer"
        customer = db.execute(select(Customer).where(Customer.email == email)).scalar_one_or_none()
        if customer is None:
            customer = Customer(
                name=cust_name,
                email=email,
                address=group.get("address"),
                company=group.get("customer_company"),
                gstin=group.get("customer_gstin"),
                phone=group.get("customer_phone"),
            )
            db.add(customer)
            db.flush()
        else:
            if (group.get("customer_name") or "").strip():
                customer.name = cust_name
            if group.get("address"):
                customer.address = group["address"]
            if group.get("customer_company"):
                customer.company = group["customer_company"]
            if group.get("customer_gstin"):
                customer.gstin = group["customer_gstin"]
            if group.get("customer_phone"):
                customer.phone = group["customer_phone"]

        order_date_val = group.get("order_date")
        if isinstance(order_date_val, str) and order_date_val:
            order_date_parsed = date.fromisoformat(order_date_val)
        elif isinstance(order_date_val, date):
            order_date_parsed = order_date_val
        else:
            order_date_parsed = None

        period = str(order_date_parsed.year) if order_date_parsed else str(datetime.now(timezone.utc).year)
        order_number = next_order_number(db, period=period)
        invoice_number = next_invoice_number(db, period=period)

        subtotal = Decimal("0.00")
        order_items: list[OrderItem] = []
        for idx, item in enumerate(group["items"]):
            qty = Decimal(str(item.get("quantity", "1")))
            unit_price = Decimal(str(item.get("unit_price", "0.00"))).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
            if item.get("line_total") is not None:
                line_total = Decimal(str(item["line_total"])).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
            else:
                line_total = (qty * unit_price).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
            subtotal += line_total
            order_items.append(
                OrderItem(
                    product_name=item["product_name"].strip(),
                    quantity=qty,
                    unit_price=unit_price,
                    line_total=line_total,
                    item_details=item.get("item_details"),
                    item_hsn_sac=item.get("item_hsn_sac"),
                    item_tax_rate=item.get("item_tax_rate"),
                    position=idx,
                )
            )

        subtotal = subtotal.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        tax = Decimal(group.get("tax", "0.00")).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        discount = Decimal(group.get("discount", "0.00")).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        shipping = Decimal(group.get("shipping", "0.00")).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        grand_total = (subtotal + tax - discount + shipping).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        if grand_total < Decimal("0.00"):
            grand_total = Decimal("0.00")

        order = Order(
            order_number=order_number,
            customer_id=customer.id,
            import_batch_id=import_batch_id,
            smtp_account_id=smtp_account_id,
            client_key=resolved_client_key,
            sending_domain=resolved_sending_domain or None,
            source_order_reference=group.get("source_order_reference"),
            order_date=order_date_parsed,
            currency=(group.get("currency") or "USD").upper(),
            external_invoice_id=group.get("invoice_id"),
            due_date=group.get("due_date"),
            invoice_status=group.get("invoice_status"),
            customer_company=group.get("customer_company"),
            customer_gstin=group.get("customer_gstin"),
            customer_phone=group.get("customer_phone"),
            po_number=group.get("po_number"),
            payment_terms=group.get("payment_terms"),
            service_period=group.get("service_period"),
            place_of_supply=group.get("place_of_supply"),
            invoice_notes=group.get("invoice_notes"),
            tax_label=group.get("tax_label") or "Tax",
            subtotal=subtotal,
            tax=tax,
            discount=discount,
            shipping=shipping,
            grand_total=grand_total,
            status="CREATED",
            items=order_items,
        )
        db.add(order)
        db.flush()

        invoice = Invoice(
            invoice_number=invoice_number,
            order_id=order.id,
            template_version_id=creation_tpl_ver_id,
            output_format=creation_output,
            use_active_template=initial_use_active,
            currency=order.currency,
            subtotal=subtotal,
            tax=tax,
            discount=discount,
            shipping=shipping,
            grand_total=grand_total,
            generation_status="READY",
            send_status="PENDING",
        )
        db.add(invoice)
        created_orders.append(order)

    db.flush()
    return created_orders


def _format_qty_short(qty: Decimal) -> str:
    txt = format(qty.normalize(), "f")
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
    return txt or "0"


def _summarize_items(items: list[OrderItem]) -> str:
    return "; ".join(f"{it.product_name} x{_format_qty_short(it.quantity)} @{it.unit_price:.2f}" for it in items)


def _record_audit(
    db: Session,
    *,
    order_id: uuid.UUID,
    action: str,
    field_name: str,
    old_value: str | None,
    new_value: str | None,
    reason: str | None = None,
) -> None:
    db.add(
        OrderAuditLog(
            order_id=order_id,
            action=action,
            field_name=field_name,
            old_value=old_value,
            new_value=new_value,
            reason=reason.strip() if reason and reason.strip() else None,
        )
    )


def _ensure_pending_order(order: Order) -> None:
    if order.status.upper() == "CANCELLED" or (
        order.invoice is not None and order.invoice.send_status.upper() == "CANCELLED"
    ):
        raise ValueError("Cancelled orders cannot be edited or cancelled again.")
    if order.invoice is None:
        raise ValueError("Order does not have an invoice record.")
    if order.invoice.send_status.upper() != "PENDING":
        raise ValueError(
            f"Order cannot be edited while invoice status is {order.invoice.send_status}. "
            "Create a new invoice version instead."
        )


def _apply_contact_changes(
    db: Session,
    order: Order,
    *,
    customer_name: str,
    customer_email: str,
    customer_address: str | None,
    customer_company: str | None = None,
    customer_phone: str | None = None,
    customer_tax_id: str | None = None,
    po_number: str | None = None,
    payment_terms: str | None = None,
    due_date: str | None = None,
    tax_label: str | None = None,
    invoice_notes: str | None = None,
    billing_profile_id: uuid.UUID | None = None,
    update_billing_profile_id: bool = False,
    action: str,
    reason: str | None = None,
) -> None:
    clean_name = customer_name.strip()
    if not clean_name:
        raise ValueError("Customer name is required.")

    raw_email = customer_email.strip()
    email_err = _explain_email_error(raw_email)
    if email_err:
        raise ValueError(email_err)
    normalized_email = validate_email(raw_email, check_deliverability=False).normalized.lower()
    clean_address = customer_address.strip() if customer_address and customer_address.strip() else None

    old_name = order.customer.name
    old_email = order.customer.email
    old_address = order.customer.address

    if normalized_email != old_email:
        existing_cust = db.execute(select(Customer).where(Customer.email == normalized_email)).scalar_one_or_none()
        if existing_cust is not None:
            existing_cust.name = clean_name
            if clean_address is not None or customer_address is not None:
                existing_cust.address = clean_address
            order.customer_id = existing_cust.id
            order.customer = existing_cust
        else:
            ref_count = db.execute(
                select(func.count(Order.id)).where(Order.customer_id == order.customer_id)
            ).scalar_one()
            if ref_count <= 1:
                order.customer.email = normalized_email
                order.customer.name = clean_name
                order.customer.address = clean_address
            else:
                new_cust = Customer(
                    name=clean_name,
                    email=normalized_email,
                    address=clean_address,
                )
                db.add(new_cust)
                db.flush()
                order.customer_id = new_cust.id
                order.customer = new_cust
    else:
        order.customer.name = clean_name
        order.customer.address = clean_address

    if old_name != clean_name:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="customer_name",
            old_value=old_name,
            new_value=clean_name,
            reason=reason,
        )
    if old_email != normalized_email:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="customer_email",
            old_value=old_email,
            new_value=normalized_email,
            reason=reason,
        )
    if (old_address or "") != (clean_address or ""):
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="customer_address",
            old_value=old_address,
            new_value=clean_address,
            reason=reason,
        )

    optional_updates: list[tuple[str, str | None]] = []
    if customer_company is not None:
        val = customer_company.strip() or None
        optional_updates.append(("customer_company", val))
        if order.customer:
            order.customer.company = val
    if customer_phone is not None:
        val = customer_phone.strip() or None
        optional_updates.append(("customer_phone", val))
        if order.customer:
            order.customer.phone = val
    if customer_tax_id is not None:
        val = customer_tax_id.strip() or None
        optional_updates.append(("customer_gstin", val))
        if order.customer:
            order.customer.gstin = val
    if po_number is not None:
        optional_updates.append(("po_number", po_number.strip() or None))
    if payment_terms is not None:
        optional_updates.append(("payment_terms", payment_terms.strip() or None))
    if due_date is not None:
        optional_updates.append(("due_date", due_date.strip() or None))
    if tax_label is not None:
        optional_updates.append(("tax_label", tax_label.strip() or "Tax"))
    if invoice_notes is not None:
        optional_updates.append(("invoice_notes", invoice_notes.strip() or None))

    for attr_name, new_val in optional_updates:
        old_val = getattr(order, attr_name, None)
        if (old_val or "") != (new_val or ""):
            setattr(order, attr_name, new_val)
            _record_audit(
                db,
                order_id=order.id,
                action=action,
                field_name=attr_name,
                old_value=old_val,
                new_value=new_val,
                reason=reason,
            )

    if update_billing_profile_id:
        if billing_profile_id is not None:
            bp = db.execute(select(BillingProfile).where(BillingProfile.id == billing_profile_id)).scalar_one_or_none()
            if bp is None:
                raise ValueError("Selected billing profile was not found.")
        old_bp = str(order.billing_profile_id) if order.billing_profile_id else None
        new_bp = str(billing_profile_id) if billing_profile_id else None
        if old_bp != new_bp:
            order.billing_profile_id = billing_profile_id
            _record_audit(
                db,
                order_id=order.id,
                action=action,
                field_name="billing_profile_id",
                old_value=old_bp,
                new_value=new_bp,
                reason=reason,
            )


def _apply_amounts_changes(
    db: Session,
    order: Order,
    *,
    items_data: list[dict],
    tax: Decimal,
    discount: Decimal,
    shipping: Decimal,
    currency: str | None,
    action: str,
    reason: str | None,
    increment_version: bool,
) -> None:
    if order.invoice is None:
        raise ValueError("Order does not have an invoice record.")
    if not items_data:
        raise ValueError("Order must contain at least one line item.")

    clean_tax = Decimal(tax).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    clean_discount = Decimal(discount).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    clean_shipping = Decimal(shipping).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    if clean_tax < Decimal("0.00") or clean_discount < Decimal("0.00") or clean_shipping < Decimal("0.00"):
        raise ValueError("Tax, discount, and shipping cannot be negative.")

    clean_currency = (currency or order.currency or "USD").strip().upper() or "USD"

    old_items_summary = _summarize_items(list(order.items))
    old_tax = order.tax
    old_discount = order.discount
    old_shipping = order.shipping
    old_grand_total = order.grand_total
    old_currency = order.currency

    new_items: list[OrderItem] = []
    subtotal = Decimal("0.00")
    for idx, entry in enumerate(items_data):
        prod = str(entry.get("product_name") or "").strip()
        if not prod:
            raise ValueError(f"Line item {idx + 1} requires a product name.")
        qty = Decimal(str(entry.get("quantity")))
        if qty <= Decimal("0"):
            raise ValueError(f"Line item '{prod}' quantity must be greater than zero.")
        unit_price = Decimal(str(entry.get("unit_price"))).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        if unit_price < Decimal("0.00"):
            raise ValueError(f"Line item '{prod}' unit price cannot be negative.")
        line_total = (qty * unit_price).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
        subtotal += line_total
        new_items.append(
            OrderItem(
                product_name=prod,
                quantity=qty,
                unit_price=unit_price,
                line_total=line_total,
                position=idx,
            )
        )

    subtotal = subtotal.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    grand_total = (subtotal + clean_tax - clean_discount + clean_shipping).quantize(
        MONEY_QUANT, rounding=ROUND_HALF_UP
    )
    if grand_total < Decimal("0.00"):
        grand_total = Decimal("0.00")

    order.items.clear()
    db.flush()
    for item in new_items:
        order.items.append(item)

    order.currency = clean_currency
    order.subtotal = subtotal
    order.tax = clean_tax
    order.discount = clean_discount
    order.shipping = clean_shipping
    order.grand_total = grand_total

    order.invoice.currency = clean_currency
    order.invoice.subtotal = subtotal
    order.invoice.tax = clean_tax
    order.invoice.discount = clean_discount
    order.invoice.shipping = clean_shipping
    order.invoice.grand_total = grand_total

    new_items_summary = _summarize_items(new_items)
    if old_items_summary != new_items_summary:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="items",
            old_value=old_items_summary,
            new_value=new_items_summary,
            reason=reason,
        )
    if old_tax != clean_tax:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="tax",
            old_value=f"{old_tax:.2f}",
            new_value=f"{clean_tax:.2f}",
            reason=reason,
        )
    if old_discount != clean_discount:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="discount",
            old_value=f"{old_discount:.2f}",
            new_value=f"{clean_discount:.2f}",
            reason=reason,
        )
    if old_shipping != clean_shipping:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="shipping",
            old_value=f"{old_shipping:.2f}",
            new_value=f"{clean_shipping:.2f}",
            reason=reason,
        )
    if old_currency != clean_currency:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="currency",
            old_value=old_currency,
            new_value=clean_currency,
            reason=reason,
        )
    if old_grand_total != grand_total or old_currency != clean_currency:
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="grand_total",
            old_value=f"{old_currency} {old_grand_total:.2f}",
            new_value=f"{clean_currency} {grand_total:.2f}",
            reason=reason,
        )

    if increment_version:
        old_ver = order.invoice.version
        order.invoice.version = old_ver + 1
        order.invoice.issued_at = utcnow()
        _record_audit(
            db,
            order_id=order.id,
            action=action,
            field_name="invoice_version",
            old_value=f"v{old_ver}",
            new_value=f"v{order.invoice.version}",
            reason=reason,
        )


def update_pending_order_contact(
    db: Session,
    order: Order,
    *,
    customer_name: str,
    customer_email: str,
    customer_address: str | None = None,
    customer_company: str | None = None,
    customer_phone: str | None = None,
    customer_tax_id: str | None = None,
    po_number: str | None = None,
    payment_terms: str | None = None,
    due_date: str | None = None,
    tax_label: str | None = None,
    invoice_notes: str | None = None,
    billing_profile_id: uuid.UUID | None = None,
    update_billing_profile_id: bool = False,
    reason: str | None = None,
) -> Order:
    """Update contact and US billing fields on a PENDING order without changing order/invoice numbers or version."""
    _ensure_pending_order(order)
    _apply_contact_changes(
        db,
        order,
        customer_name=customer_name,
        customer_email=customer_email,
        customer_address=customer_address,
        customer_company=customer_company,
        customer_phone=customer_phone,
        customer_tax_id=customer_tax_id,
        po_number=po_number,
        payment_terms=payment_terms,
        due_date=due_date,
        tax_label=tax_label,
        invoice_notes=invoice_notes,
        billing_profile_id=billing_profile_id,
        update_billing_profile_id=update_billing_profile_id,
        action="EDIT_CONTACT",
        reason=reason,
    )
    db.commit()
    db.refresh(order)
    return order


def update_pending_order_amounts(
    db: Session,
    order: Order,
    *,
    items_data: list[dict],
    tax: Decimal,
    discount: Decimal,
    shipping: Decimal,
    currency: str | None = None,
    reason: str | None = None,
) -> Order:
    """Recalculate amounts/line items on a PENDING order using Decimal and increment invoice version."""
    _ensure_pending_order(order)
    _apply_amounts_changes(
        db,
        order,
        items_data=items_data,
        tax=tax,
        discount=discount,
        shipping=shipping,
        currency=currency,
        action="EDIT_AMOUNTS",
        reason=reason,
        increment_version=True,
    )
    db.commit()
    db.refresh(order)
    return order


def create_new_invoice_version(
    db: Session,
    order: Order,
    *,
    customer_name: str | None = None,
    customer_email: str | None = None,
    customer_address: str | None = None,
    items_data: list[dict] | None = None,
    tax: Decimal | None = None,
    discount: Decimal | None = None,
    shipping: Decimal | None = None,
    currency: str | None = None,
    reason: str | None = None,
) -> Order:
    """Create a new invoice version (increment version, reset send status to PENDING) for revision/re-send."""
    if order.status.upper() == "CANCELLED" or (
        order.invoice is not None and order.invoice.send_status.upper() == "CANCELLED"
    ):
        raise ValueError("Cancelled orders cannot receive a new invoice version.")
    if order.invoice is None:
        raise ValueError("Order does not have an invoice record.")

    old_ver = order.invoice.version
    old_send_status = order.invoice.send_status

    if customer_name is not None or customer_email is not None:
        _apply_contact_changes(
            db,
            order,
            customer_name=customer_name if customer_name is not None else order.customer.name,
            customer_email=customer_email if customer_email is not None else order.customer.email,
            customer_address=customer_address if customer_address is not None else order.customer.address,
            action="CREATE_INVOICE_VERSION",
            reason=reason,
        )

    if items_data is not None or tax is not None or discount is not None or shipping is not None or currency is not None:
        resolved_items = (
            items_data
            if items_data is not None
            else [
                {
                    "product_name": it.product_name,
                    "quantity": str(it.quantity),
                    "unit_price": str(it.unit_price),
                }
                for it in order.items
            ]
        )
        _apply_amounts_changes(
            db,
            order,
            items_data=resolved_items,
            tax=tax if tax is not None else order.tax,
            discount=discount if discount is not None else order.discount,
            shipping=shipping if shipping is not None else order.shipping,
            currency=currency if currency is not None else order.currency,
            action="CREATE_INVOICE_VERSION",
            reason=reason,
            increment_version=False,
        )

    order.invoice.version = old_ver + 1
    order.invoice.issued_at = utcnow()
    order.invoice.send_status = "PENDING"
    order.invoice.generation_status = "READY"
    order.status = "CREATED"

    _record_audit(
        db,
        order_id=order.id,
        action="CREATE_INVOICE_VERSION",
        field_name="invoice_version",
        old_value=f"v{old_ver} ({old_send_status})",
        new_value=f"v{order.invoice.version} (PENDING)",
        reason=reason,
    )
    db.commit()
    db.refresh(order)
    return order


def cancel_pending_order(db: Session, order: Order, *, reason: str) -> Order:
    """Cancel a PENDING order while preserving order/invoice rows and numbers permanently."""
    _ensure_pending_order(order)
    clean_reason = reason.strip()
    if not clean_reason:
        raise ValueError("A short cancellation reason is required.")

    assert order.invoice is not None
    old_status = order.invoice.send_status
    now = utcnow()
    order.status = "CANCELLED"
    order.cancelled_at = now
    order.cancel_reason = clean_reason
    order.invoice.send_status = "CANCELLED"
    order.invoice.cancelled_at = now
    order.invoice.cancel_reason = clean_reason

    _record_audit(
        db,
        order_id=order.id,
        action="CANCEL_ORDER",
        field_name="status",
        old_value=old_status,
        new_value="CANCELLED",
        reason=clean_reason,
    )
    db.commit()
    db.refresh(order)
    return order


def record_order_audit(
    db: Session,
    *,
    order_id: uuid.UUID,
    action: str,
    field_name: str,
    old_value: str | None,
    new_value: str | None,
    reason: str | None = None,
) -> None:
    _record_audit(
        db,
        order_id=order_id,
        action=action,
        field_name=field_name,
        old_value=old_value,
        new_value=new_value,
        reason=reason,
    )


def update_order_render_preference(
    db: Session,
    order: Order,
    *,
    use_active_template: bool,
) -> Order:
    """Persist whether sending this order regenerates with the currently active template/format."""
    if order.status.upper() == "CANCELLED" or (
        order.invoice is not None and order.invoice.send_status.upper() == "CANCELLED"
    ):
        raise ValueError("Cancelled orders cannot change rendering settings.")
    if order.invoice is None:
        raise ValueError("Order does not have an invoice record.")

    old_val = bool(order.invoice.use_active_template)
    new_val = bool(use_active_template)
    if old_val != new_val:
        order.invoice.use_active_template = new_val
        _record_audit(
            db,
            order_id=order.id,
            action="EDIT_RENDER_PREFERENCE",
            field_name="use_active_template",
            old_value="active_template" if old_val else "recorded_template",
            new_value="active_template" if new_val else "recorded_template",
            reason="Updated per-order template & format re-render option",
        )
        db.commit()
        db.refresh(order)
    return order



def update_order_smtp_account(
    db: Session,
    order: Order,
    *,
    smtp_account_id: uuid.UUID,
    reason: str | None = None,
) -> Order:
    """Change the assigned SMTP sender account on a PENDING order."""
    _ensure_pending_order(order)
    new_acct = db.execute(select(SmtpAccount).where(SmtpAccount.id == smtp_account_id)).scalar_one_or_none()
    if new_acct is None:
        raise ValueError("Selected SMTP account not found.")

    old_acct = (
        db.execute(select(SmtpAccount).where(SmtpAccount.id == order.smtp_account_id)).scalar_one_or_none()
        if order.smtp_account_id
        else None
    )
    old_label = f"{old_acct.name} ({old_acct.sender_email})" if old_acct else "None"
    new_label = f"{new_acct.name} ({new_acct.sender_email})"

    if order.smtp_account_id != new_acct.id:
        order.smtp_account_id = new_acct.id
        new_client_key, new_sending_domain = _derive_pool_identity(new_acct)
        order.client_key = new_client_key
        order.sending_domain = new_sending_domain or None
        order.cross_domain_rerouted = False  # manual per-order edits keep the import-domain safety rule
        _record_audit(
            db,
            order_id=order.id,
            action="EDIT_ORDER_SMTP_ACCOUNT",
            field_name="smtp_account_id",
            old_value=old_label,
            new_value=new_label,
            reason=reason or "Reassigned pending order SMTP account",
        )
        db.commit()
        db.refresh(order)
    return order


def bulk_cancel_orders(
    db: Session,
    *,
    order_ids: list[uuid.UUID],
    reason: str,
) -> dict:
    """Cancel every selected PENDING order with one shared reason, skipping non-Pending rows."""
    clean_reason = reason.strip()
    if not clean_reason:
        raise ValueError("A cancellation reason is required.")
    if not order_ids:
        raise ValueError("Select at least one order to cancel.")

    orders = list(
        db.execute(
            select(Order)
            .where(Order.id.in_(order_ids))
            .order_by(Order.created_at.asc())
            .with_for_update()
        ).scalars()
    )
    cancelled_numbers: list[str] = []
    skipped_numbers: list[str] = []
    now = utcnow()

    for order in orders:
        is_pending = (
            order.status.upper() != "CANCELLED"
            and order.invoice is not None
            and order.invoice.send_status.upper() == "PENDING"
        )
        if not is_pending:
            skipped_numbers.append(order.order_number)
            continue

        assert order.invoice is not None
        old_status = order.invoice.send_status
        order.status = "CANCELLED"
        order.cancelled_at = now
        order.cancel_reason = clean_reason
        order.invoice.send_status = "CANCELLED"
        order.invoice.cancelled_at = now
        order.invoice.cancel_reason = clean_reason
        _record_audit(
            db,
            order_id=order.id,
            action="BULK_CANCEL_ORDER",
            field_name="status",
            old_value=old_status,
            new_value="CANCELLED",
            reason=clean_reason,
        )
        cancelled_numbers.append(order.order_number)

    db.commit()
    return {
        "cancelled_count": len(cancelled_numbers),
        "skipped_count": len(skipped_numbers),
        "cancelled_order_numbers": cancelled_numbers,
        "skipped_order_numbers": skipped_numbers,
    }


def rebind_order_email(db: Session, order: Order, new_email: str, *, reason: str) -> None:
    """Point an order at new_email without changing other orders that share its customer."""
    old_email = order.customer.email
    existing = db.execute(select(Customer).where(Customer.email == new_email)).scalar_one_or_none()
    if existing is not None:
        order.customer_id = existing.id
        order.customer = existing
    else:
        shared = db.execute(
            select(Order.id).where(Order.customer_id == order.customer_id, Order.id != order.id).limit(1)
        ).first()
        if shared is None:
            order.customer.email = new_email
        else:
            src = order.customer
            new_cust = Customer(
                name=src.name, email=new_email, address=src.address,
                company=src.company, gstin=src.gstin, phone=src.phone,
            )
            db.add(new_cust)
            db.flush()
            order.customer_id = new_cust.id
            order.customer = new_cust
    _record_audit(
        db,
        order_id=order.id,
        action="EDIT_ORDER_CONTACT",
        field_name="customer_email",
        old_value=old_email,
        new_value=new_email,
        reason=reason,
    )
