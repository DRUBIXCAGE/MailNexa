from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ItemsRegionConfig(BaseModel):
    y_start: float = Field(default=270.0, ge=0.0)
    row_height: float = Field(default=22.0, ge=10.0, le=120.0)
    max_rows: int = Field(default=10, ge=1, le=100)
    overflow_to_continuation: bool = True


class TemplateFieldMappingIn(BaseModel):
    field_key: str = Field(..., min_length=1, max_length=64)
    label: str = Field(default="", max_length=128)
    x: float
    y: float
    width: float = Field(default=160.0, ge=10.0, le=2000.0)
    height: float = Field(default=20.0, ge=8.0, le=500.0)
    font_family: str = Field(default="Helvetica", min_length=1, max_length=64)
    font_size: float = Field(default=10.0, ge=5.0, le=72.0)
    color_hex: str = Field(default="#0F172A", min_length=4, max_length=16)
    align: Literal["left", "center", "right"] = "left"
    is_item_column: bool = False


class TemplateFieldMappingOut(TemplateFieldMappingIn):
    id: uuid.UUID


class TemplateVersionIn(BaseModel):
    items_region: ItemsRegionConfig = Field(default_factory=ItemsRegionConfig)
    field_mappings: list[TemplateFieldMappingIn] = Field(default_factory=list)
    output_format: Literal["pdf_text", "pdf_image"] | None = None
    html_content: str | None = None


class TemplateVersionOut(BaseModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version_number: int
    template_format: str = "overlay"
    output_format: str | None = None
    background_filename: str
    background_mime: str
    page_width: float
    page_height: float
    items_region_json: dict
    validation_warnings: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    field_mappings: list[TemplateFieldMappingOut]
    created_at: datetime


class InvoiceTemplateOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    is_active: bool
    active_version_id: uuid.UUID | None = None
    warnings: list[str] = Field(default_factory=list)
    versions: list[TemplateVersionOut]
    created_at: datetime
    updated_at: datetime


class TemplateFontOut(BaseModel):
    id: uuid.UUID
    name: str
    family_key: str
    created_at: datetime


class EmailBodySettingsIn(BaseModel):
    default_invoice_output: Literal["pdf_text", "pdf_image"] = "pdf_text"
    custom_email_subject: str | None = Field(default=None, max_length=500)
    custom_email_html: str | None = None
    embed_invoice_image: bool = False


class EmailBodySettingsOut(BaseModel):
    default_invoice_output: Literal["pdf_text", "pdf_image"] = "pdf_text"
    custom_email_subject: str | None = None
    custom_email_html: str | None = None
    embed_invoice_image: bool = False
    warnings: list[str] = Field(default_factory=list)


class TemplatesPageOut(BaseModel):
    templates: list[InvoiceTemplateOut]
    fonts: list[TemplateFontOut]
    available_fields: list[dict]
    email_settings: EmailBodySettingsOut
