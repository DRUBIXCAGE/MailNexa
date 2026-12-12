"""Index list-page sort/filter columns (email history by queued_at, orders by created_at/order_date)

Revision ID: 20261212_0013
Revises: 20261210_0012
Create Date: 2026-12-12 09:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "20261212_0013"
down_revision: Union[str, Sequence[str], None] = "20261210_0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_email_jobs_queued_at", "email_jobs", ["queued_at"])
    op.create_index("ix_orders_created_at", "orders", ["created_at"])
    op.create_index("ix_orders_order_date", "orders", ["order_date"])


def downgrade() -> None:
    op.drop_index("ix_orders_order_date", table_name="orders")
    op.drop_index("ix_orders_created_at", table_name="orders")
    op.drop_index("ix_email_jobs_queued_at", table_name="email_jobs")
