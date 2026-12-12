from __future__ import annotations

import uuid
from decimal import Decimal

from typing import Literal

from pydantic import BaseModel, Field


class ImportUploadOut(BaseModel):
    batch_id: uuid.UUID
    filename: str
    smtp_account_id: uuid.UUID | None = None
    smtp_account_name: str | None = None
    smtp_sender_email: str | None = None
    template_version_id: uuid.UUID | None = None
    template_label: str = "Default (Blank Details Canvas)"
    output_format: str | None = None
    effective_output_format: str = "pdf_text"
    template_pinned: bool = False
    headers: list[str]
    suggested_mapping: dict[str, str | None]
    sample_rows: list[dict[str, str]]
    total_rows: int


class ImportBatchSmtpIn(BaseModel):
    smtp_account_id: uuid.UUID


class ImportBatchTemplateIn(BaseModel):
    template_version_id: uuid.UUID | None = None
    output_format: Literal["pdf_text", "pdf_image"] | None = None


class ImportCommitIn(BaseModel):
    smtp_account_id: uuid.UUID | None = None
    template_version_id: uuid.UUID | None = None
    output_format: Literal["pdf_text", "pdf_image"] | None = None
    pin_template: bool | None = None


class ImportValidateIn(BaseModel):
    column_mapping: dict[str, str | None] = Field(default_factory=dict)


class RowErrorOut(BaseModel):
    field: str
    message: str


class EmailCorrectionOut(BaseModel):
    row_number: int
    original: str
    corrected: str
    reason: str


class RejectedRowOut(BaseModel):
    row_number: int
    raw_data: dict[str, str]
    errors: list[RowErrorOut]


class GroupedItemPreviewOut(BaseModel):
    product_name: str
    quantity: Decimal
    unit_price: Decimal
    line_total: Decimal


class GroupedOrderPreviewOut(BaseModel):
    customer_name: str
    customer_email: str
    address: str | None = None
    source_order_reference: str | None = None
    order_date: str | None = None
    currency: str
    subtotal: Decimal
    tax: Decimal
    discount: Decimal
    shipping: Decimal
    grand_total: Decimal
    items: list[GroupedItemPreviewOut]


class ImportValidateOut(BaseModel):
    batch_id: uuid.UUID
    status: str
    smtp_account_id: uuid.UUID | None = None
    smtp_account_name: str | None = None
    smtp_sender_email: str | None = None
    template_version_id: uuid.UUID | None = None
    template_label: str = "Default (Blank Details Canvas)"
    output_format: str | None = None
    effective_output_format: str = "pdf_text"
    template_pinned: bool = False
    total_rows: int
    valid_rows: int
    rejected_rows: int
    missing_required_fields: list[str]
    rejected_preview: list[RejectedRowOut]
    grouped_orders: list[GroupedOrderPreviewOut]
    email_corrections: list[EmailCorrectionOut] = Field(default_factory=list)


class ImportCommitOut(BaseModel):
    batch_id: uuid.UUID
    status: str
    smtp_account_id: uuid.UUID | None = None
    smtp_account_name: str | None = None
    smtp_sender_email: str | None = None
    template_version_id: uuid.UUID | None = None
    template_label: str = "Default (Blank Details Canvas)"
    output_format: str | None = None
    effective_output_format: str = "pdf_text"
    template_pinned: bool = False
    created_orders: int
    already_committed: bool = False
