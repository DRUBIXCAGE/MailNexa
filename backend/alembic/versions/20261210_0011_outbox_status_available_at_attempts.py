"""Add status, available_at, and attempts columns to outbox table

Revision ID: 20261210_0011
Revises: 20261210_0010
Create Date: 2026-12-10 06:15:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261210_0011"
down_revision: Union[str, Sequence[str], None] = "20261210_0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "outbox",
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
    )
    op.add_column(
        "outbox",
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "outbox",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        UPDATE outbox
        SET status = CASE WHEN dispatched_at IS NOT NULL THEN 'dispatched' ELSE 'pending' END,
            available_at = created_at
        """
    )
    with op.batch_alter_table("outbox") as batch_op:
        batch_op.alter_column("available_at", existing_type=sa.DateTime(timezone=True), nullable=False)
    op.create_index("ix_outbox_status", "outbox", ["status"])
    op.create_index("ix_outbox_available_at", "outbox", ["available_at"])


def downgrade() -> None:
    op.drop_index("ix_outbox_available_at", table_name="outbox")
    op.drop_index("ix_outbox_status", table_name="outbox")
    op.drop_column("outbox", "attempts")
    op.drop_column("outbox", "available_at")
    op.drop_column("outbox", "status")
