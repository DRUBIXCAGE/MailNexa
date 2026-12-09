from __future__ import annotations

import uuid

from sqlalchemy import Integer, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Sequence(Base):
    __tablename__ = "sequences"
    __table_args__ = (UniqueConstraint("scope", "period", name="uq_sequences_scope_period"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scope: Mapped[str] = mapped_column(String(50), nullable=False)  # e.g. 'order', 'invoice'
    period: Mapped[str] = mapped_column(String(16), nullable=False)  # e.g. '2026'
    last_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
