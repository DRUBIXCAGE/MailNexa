"""Queue settings table (pause, speed, retries, sending hours) and bulk-resend batch overrides

Revision ID: 20261212_0014
Revises: 20261212_0013
Create Date: 2026-12-12 12:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261212_0014"
down_revision: Union[str, Sequence[str], None] = "20261212_0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "queue_settings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("paused_reason", sa.Text(), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pace_ms", sa.Integer(), nullable=True),
        sa.Column("default_per_minute_limit", sa.Integer(), nullable=True),
        sa.Column("default_daily_limit", sa.Integer(), nullable=True),
        sa.Column("max_attempts", sa.Integer(), nullable=True),
        sa.Column("retry_base_seconds", sa.Integer(), nullable=True),
        sa.Column("retry_max_seconds", sa.Integer(), nullable=True),
        sa.Column("window_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("window_start", sa.String(length=5), nullable=False, server_default="09:00"),
        sa.Column("window_end", sa.String(length=5), nullable=False, server_default="20:00"),
        sa.Column("window_tz", sa.String(length=64), nullable=False, server_default="Asia/Kolkata"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("send_batches", sa.Column("custom_subject", sa.String(length=500), nullable=True))
    op.add_column(
        "send_batches",
        sa.Column("allow_cross_domain", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "orders",
        sa.Column("cross_domain_rerouted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("orders", "cross_domain_rerouted")
    op.drop_column("send_batches", "allow_cross_domain")
    op.drop_column("send_batches", "custom_subject")
    op.drop_table("queue_settings")
