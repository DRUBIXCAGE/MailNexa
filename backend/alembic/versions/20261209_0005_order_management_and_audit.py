"""Order management: invoice versions, cancellation fields, and order audit logs

Revision ID: 20261209_0005
Revises: 20261209_0004
Create Date: 2026-12-09 21:50:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0005"
down_revision: Union[str, Sequence[str], None] = "20261209_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("cancel_reason", sa.Text(), nullable=True))

    with op.batch_alter_table("invoices") as batch_op:
        batch_op.add_column(sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
        batch_op.add_column(sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("cancel_reason", sa.Text(), nullable=True))

    with op.batch_alter_table("reconciliation_reports") as batch_op:
        batch_op.add_column(sa.Column("cancelled_count", sa.Integer(), nullable=False, server_default="0"))

    op.create_table(
        "order_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("field_name", sa.String(length=64), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name="fk_order_audit_logs_order_id", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_order_audit_logs_order_id", "order_audit_logs", ["order_id"], unique=False)
    op.create_index("ix_order_audit_logs_created_at", "order_audit_logs", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_order_audit_logs_created_at", table_name="order_audit_logs")
    op.drop_index("ix_order_audit_logs_order_id", table_name="order_audit_logs")
    op.drop_table("order_audit_logs")

    with op.batch_alter_table("reconciliation_reports") as batch_op:
        batch_op.drop_column("cancelled_count")

    with op.batch_alter_table("invoices") as batch_op:
        batch_op.drop_column("cancel_reason")
        batch_op.drop_column("cancelled_at")
        batch_op.drop_column("version")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_column("cancel_reason")
        batch_op.drop_column("cancelled_at")
