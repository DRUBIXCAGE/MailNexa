"""Add concurrency pool/circuit-breaker columns, unsubscribe token, and deliverability signals table

Revision ID: 20261210_0012
Revises: 20261210_0011
Create Date: 2026-12-10 07:35:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261210_0012"
down_revision: Union[str, Sequence[str], None] = "20261210_0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("smtp_accounts", sa.Column("client_key", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("smtp_accounts", sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("smtp_accounts", sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("smtp_accounts", sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_smtp_accounts_client_key", "smtp_accounts", ["client_key"])
    op.create_index("ix_smtp_accounts_cooldown_until", "smtp_accounts", ["cooldown_until"])
    op.execute("UPDATE smtp_accounts SET cooldown_until = cooling_until WHERE cooling_until IS NOT NULL")

    op.add_column("import_batches", sa.Column("client_key", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("import_batches", sa.Column("sending_domain", sa.String(length=255), nullable=True))
    op.create_index("ix_import_batches_client_key", "import_batches", ["client_key"])
    op.create_index("ix_import_batches_sending_domain", "import_batches", ["sending_domain"])

    op.add_column("orders", sa.Column("client_key", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("orders", sa.Column("sending_domain", sa.String(length=255), nullable=True))
    op.create_index("ix_orders_client_key", "orders", ["client_key"])
    op.create_index("ix_orders_sending_domain", "orders", ["sending_domain"])

    op.add_column("email_jobs", sa.Column("client_key", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("email_jobs", sa.Column("sending_domain", sa.String(length=255), nullable=True))
    op.add_column("email_jobs", sa.Column("unsubscribe_token", sa.String(length=96), nullable=True))
    op.create_index("ix_email_jobs_client_key", "email_jobs", ["client_key"])
    op.create_index("ix_email_jobs_sending_domain", "email_jobs", ["sending_domain"])
    op.create_index("ix_email_jobs_unsubscribe_token", "email_jobs", ["unsubscribe_token"], unique=True)

    op.create_table(
        "deliverability_signals",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("provider", sa.String(length=48), nullable=False),
        sa.Column("signal_type", sa.String(length=48), nullable=False, server_default="complaint"),
        sa.Column("domain_or_ip", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("recipient", sa.String(length=320), nullable=True),
        sa.Column("spam_rate", sa.String(length=32), nullable=True),
        sa.Column("reputation", sa.String(length=64), nullable=True),
        sa.Column("trap_hits", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="RECORDED"),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_deliverability_signals_provider", "deliverability_signals", ["provider"])
    op.create_index("ix_deliverability_signals_domain_or_ip", "deliverability_signals", ["domain_or_ip"])
    op.create_index("ix_deliverability_signals_recipient", "deliverability_signals", ["recipient"])
    op.create_index("ix_deliverability_signals_created_at", "deliverability_signals", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_deliverability_signals_created_at", table_name="deliverability_signals")
    op.drop_index("ix_deliverability_signals_recipient", table_name="deliverability_signals")
    op.drop_index("ix_deliverability_signals_domain_or_ip", table_name="deliverability_signals")
    op.drop_index("ix_deliverability_signals_provider", table_name="deliverability_signals")
    op.drop_table("deliverability_signals")

    op.drop_index("ix_email_jobs_unsubscribe_token", table_name="email_jobs")
    op.drop_index("ix_email_jobs_sending_domain", table_name="email_jobs")
    op.drop_index("ix_email_jobs_client_key", table_name="email_jobs")
    op.drop_column("email_jobs", "unsubscribe_token")
    op.drop_column("email_jobs", "sending_domain")
    op.drop_column("email_jobs", "client_key")

    op.drop_index("ix_orders_sending_domain", table_name="orders")
    op.drop_index("ix_orders_client_key", table_name="orders")
    op.drop_column("orders", "sending_domain")
    op.drop_column("orders", "client_key")

    op.drop_index("ix_import_batches_sending_domain", table_name="import_batches")
    op.drop_index("ix_import_batches_client_key", table_name="import_batches")
    op.drop_column("import_batches", "sending_domain")
    op.drop_column("import_batches", "client_key")

    op.drop_index("ix_smtp_accounts_cooldown_until", table_name="smtp_accounts")
    op.drop_index("ix_smtp_accounts_client_key", table_name="smtp_accounts")
    op.drop_column("smtp_accounts", "last_used_at")
    op.drop_column("smtp_accounts", "consecutive_failures")
    op.drop_column("smtp_accounts", "cooldown_until")
    op.drop_column("smtp_accounts", "client_key")
