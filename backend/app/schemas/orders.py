from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class OrderAuditLogOut(BaseModel):
    id: uuid.UUID
    action: str
    field_name: str
    old_value: str | None = None
    new_value: str | None = None
    reason: str | None = None
    created_at: datetime


class OrderItemUpdateIn(BaseModel):
    product_name: str = Field(..., min_length=1, max_length=500)
    quantity: Decimal = Field(..., gt=Decimal("0"))
    unit_price: Decimal = Field(..., ge=Decimal("0"))


class OrderContactUpdateIn(BaseModel):
    customer_name: str = Field(..., min_length=1, max_length=255)
    customer_email: str = Field(..., min_length=3, max_length=320)
    customer_address: str | None = Field(default=None, max_length=1000)
    customer_company: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=64)
    customer_tax_id: str | None = Field(default=None, max_length=64)
    po_number: str | None = Field(default=None, max_length=128)
    payment_terms: str | None = Field(default=None, max_length=255)
    due_date: str | None = Field(default=None, max_length=64)
    tax_label: str | None = Field(default=None, max_length=64)
    invoice_notes: str | None = Field(default=None, max_length=2000)
    billing_profile_id: uuid.UUID | None = None
    reason: str | None = Field(default=None, max_length=500)


class OrderAmountsUpdateIn(BaseModel):
    items: list[OrderItemUpdateIn] = Field(..., min_length=1)
    tax: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    discount: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    shipping: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    currency: str | None = Field(default=None, max_length=10)
    reason: str | None = Field(default=None, max_length=500)


class CreateInvoiceVersionIn(BaseModel):
    customer_name: str | None = Field(default=None, max_length=255)
    customer_email: str | None = Field(default=None, max_length=320)
    customer_address: str | None = Field(default=None, max_length=1000)
    items: list[OrderItemUpdateIn] | None = None
    tax: Decimal | None = Field(default=None, ge=Decimal("0"))
    discount: Decimal | None = Field(default=None, ge=Decimal("0"))
    shipping: Decimal | None = Field(default=None, ge=Decimal("0"))
    currency: str | None = Field(default=None, max_length=10)
    reason: str | None = Field(default=None, max_length=500)


class CancelOrderIn(BaseModel):
    reason: str = Field(..., min_length=2, max_length=500)


class OrderRenderPreferenceIn(BaseModel):
    use_active_template: bool


class OrderSmtpAccountIn(BaseModel):
    smtp_account_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=500)


class BulkCancelOrdersIn(BaseModel):
    order_ids: list[uuid.UUID] = Field(..., min_length=1)
    reason: str = Field(..., min_length=2, max_length=500)


class BulkCancelOrdersOut(BaseModel):
    cancelled_count: int
    skipped_count: int
    cancelled_order_numbers: list[str]
    skipped_order_numbers: list[str]


class OrderItemOut(BaseModel):
    id: uuid.UUID
    product_name: str
    quantity: Decimal
    unit_price: Decimal
    line_total: Decimal
    position: int


class OrderListItemOut(BaseModel):
    id: uuid.UUID
    order_number: str
    invoice_number: str | None = None
    invoice_version: int = 1
    customer_name: str
    customer_email: str
    product_summary: str
    items_count: int
    currency: str
    grand_total: Decimal
    order_status: str
    send_status: str
    order_date: date | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    use_active_template: bool = True
    recorded_template_version_id: uuid.UUID | None = None
    recorded_template_label: str = "Default (Blank Details Canvas)"
    recorded_output_format: str = "pdf_text"
    active_template_version_id: uuid.UUID | None = None
    active_template_label: str = "Default (Blank Details Canvas)"
    active_output_format: str = "pdf_text"
    effective_template_label: str = "Default (Blank Details Canvas)"
    effective_output_format: str = "pdf_text"
    template_differs_from_active: bool = False
    import_batch_id: uuid.UUID | None = None
    batch_filename: str | None = None
    smtp_account_id: uuid.UUID | None = None
    smtp_account_name: str | None = None
    smtp_provider: str | None = None
    smtp_sender_email: str | None = None
    smtp_sender_domain: str | None = None
    billing_profile_id: uuid.UUID | None = None
    billing_profile_name: str | None = None
    created_at: datetime


class OrderDetailOut(BaseModel):
    id: uuid.UUID
    order_number: str
    invoice_number: str | None = None
    invoice_version: int = 1
    customer_name: str
    customer_email: str
    customer_address: str | None = None
    customer_company: str | None = None
    customer_phone: str | None = None
    customer_tax_id: str | None = None
    po_number: str | None = None
    payment_terms: str | None = None
    due_date: str | None = None
    tax_label: str = "Tax"
    invoice_notes: str | None = None
    source_order_reference: str | None = None
    order_date: date | None = None
    currency: str
    subtotal: Decimal
    tax: Decimal
    discount: Decimal
    shipping: Decimal
    grand_total: Decimal
    order_status: str
    send_status: str
    generation_status: str
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    use_active_template: bool = True
    recorded_template_version_id: uuid.UUID | None = None
    recorded_template_label: str = "Default (Blank Details Canvas)"
    recorded_output_format: str = "pdf_text"
    active_template_version_id: uuid.UUID | None = None
    active_template_label: str = "Default (Blank Details Canvas)"
    active_output_format: str = "pdf_text"
    effective_template_label: str = "Default (Blank Details Canvas)"
    effective_output_format: str = "pdf_text"
    template_differs_from_active: bool = False
    import_batch_id: uuid.UUID | None = None
    batch_filename: str | None = None
    smtp_account_id: uuid.UUID | None = None
    smtp_account_name: str | None = None
    smtp_provider: str | None = None
    smtp_sender_email: str | None = None
    smtp_sender_domain: str | None = None
    billing_profile_id: uuid.UUID | None = None
    billing_profile_name: str | None = None
    created_at: datetime
    items: list[OrderItemOut]
    audit_logs: list[OrderAuditLogOut] = []


class InvoicePreviewOut(BaseModel):
    order_id: uuid.UUID
    order_number: str
    invoice_number: str
    invoice_version: int = 1
    issued_at: datetime
    sender_name: str
    sender_email: str
    customer_name: str
    customer_email: str
    customer_address: str | None = None
    customer_company: str | None = None
    customer_phone: str | None = None
    customer_tax_id: str | None = None
    po_number: str | None = None
    payment_terms: str | None = None
    due_date: str | None = None
    tax_label: str = "Tax"
    invoice_notes: str | None = None
    source_order_reference: str | None = None
    order_date: date | None = None
    currency: str
    subtotal: Decimal
    tax: Decimal
    discount: Decimal
    shipping: Decimal
    grand_total: Decimal
    send_status: str
    template_label: str = "Default (Blank Details Canvas)"
    output_format: str = "pdf_text"
    use_active_template: bool = True
    preview_uses_active_template: bool = True
    recorded_template_version_id: uuid.UUID | None = None
    recorded_template_label: str = "Default (Blank Details Canvas)"
    recorded_output_format: str = "pdf_text"
    active_template_version_id: uuid.UUID | None = None
    active_template_label: str = "Default (Blank Details Canvas)"
    active_output_format: str = "pdf_text"
    template_differs_from_active: bool = False
    items: list[OrderItemOut]
