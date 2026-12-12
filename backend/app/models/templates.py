from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class InvoiceTemplate(Base):
    __tablename__ = "invoice_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    versions: Mapped[list["TemplateVersion"]] = relationship(
        "TemplateVersion",
        back_populates="template",
        cascade="all, delete-orphan",
        order_by="TemplateVersion.version_number.desc()",
    )


class TemplateVersion(Base):
    __tablename__ = "template_versions"
    __table_args__ = (UniqueConstraint("template_id", "version_number", name="uq_template_version_num"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("invoice_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    template_format: Mapped[str] = mapped_column(
        String(24), nullable=False, default="overlay"
    )  # overlay | html
    output_format: Mapped[str | None] = mapped_column(
        String(24), nullable=True
    )  # pdf_text | pdf_image | None (inherits global default)
    background_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    background_mime: Mapped[str] = mapped_column(String(128), nullable=False)
    background_storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    page_width: Mapped[float] = mapped_column(Float, nullable=False, default=612.0)
    page_height: Mapped[float] = mapped_column(Float, nullable=False, default=792.0)
    items_region_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    validation_warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    template: Mapped["InvoiceTemplate"] = relationship("InvoiceTemplate", back_populates="versions")
    field_mappings: Mapped[list["TemplateFieldMapping"]] = relationship(
        "TemplateFieldMapping",
        back_populates="version",
        cascade="all, delete-orphan",
    )


class TemplateFieldMapping(Base):
    __tablename__ = "template_field_mappings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("template_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    x: Mapped[float] = mapped_column(Float, nullable=False)  # PDF points from left
    y: Mapped[float] = mapped_column(Float, nullable=False)  # PDF points from top
    width: Mapped[float] = mapped_column(Float, nullable=False, default=160.0)
    height: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    font_family: Mapped[str] = mapped_column(String(64), nullable=False, default="Helvetica")
    font_size: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    color_hex: Mapped[str] = mapped_column(String(16), nullable=False, default="#0F172A")
    align: Mapped[str] = mapped_column(String(16), nullable=False, default="left")  # left | center | right
    is_item_column: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    version: Mapped["TemplateVersion"] = relationship("TemplateVersion", back_populates="field_mappings")


class TemplateFont(Base):
    __tablename__ = "template_fonts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    family_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
