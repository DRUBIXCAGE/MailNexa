from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    smtp_account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("smtp_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_key: Mapped[str] = mapped_column(String(120), nullable=False, default="", index=True)
    sending_domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    template_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("template_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    output_format: Mapped[str | None] = mapped_column(String(24), nullable=True)
    template_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UPLOADED"
    )  # UPLOADED | VALIDATED | IMPORTED
    headers_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    column_mapping_json: Mapped[dict[str, str | None]] = mapped_column(JSON, nullable=False, default=dict)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_orders: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    rows: Mapped[list["ImportRow"]] = relationship(
        "ImportRow", back_populates="batch", cascade="all, delete-orphan", order_by="ImportRow.row_number"
    )
    smtp_account: Mapped["SmtpAccount | None"] = relationship("SmtpAccount")
    template_version: Mapped["TemplateVersion | None"] = relationship("TemplateVersion")


class ImportRow(Base):
    __tablename__ = "import_rows"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    mapped_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    errors_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    outcome: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING"
    )  # PENDING | VALID | REJECTED | IMPORTED

    batch: Mapped["ImportBatch"] = relationship("ImportBatch", back_populates="rows")
