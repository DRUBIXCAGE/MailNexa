"""Per-user data (owner_id on every user-owned table) and prepaid sending credits

Existing rows are assigned to the superadmin (or later, when the superadmin is first created).
Customer emails, order numbers and invoice numbers become unique per owner.

Revision ID: 20261213_0017
Revises: 20261213_0016
Create Date: 2026-12-13 15:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261213_0017"
down_revision: Union[str, Sequence[str], None] = "20261213_0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OWNED_TABLES = (
    "smtp_accounts",
    "smtp_account_import_batches",
    "invoice_templates",
    "billing_profiles",
    "customers",
    "orders",
    "invoices",
    "import_batches",
    "send_batches",
    "email_jobs",
    "settings",
    "seed_mailboxes",
    "bounce_mailbox",
    "inbox_tests",
)


def upgrade() -> None:
    for table in OWNED_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("owner_id", sa.Uuid(), nullable=True))
            batch.create_foreign_key(f"fk_{table}_owner_id_users", "users", ["owner_id"], ["id"])
        op.create_index(f"ix_{table}_owner_id", table, ["owner_id"], unique=(table == "settings"))
        op.execute(
            f"UPDATE {table} SET owner_id = (SELECT id FROM users WHERE role = 'superadmin') WHERE owner_id IS NULL"
        )

    # Unique per owner instead of globally.
    with op.batch_alter_table("customers") as batch:
        batch.drop_constraint("uq_customers_email", type_="unique")
    op.drop_index("ix_customers_email", table_name="customers")
    op.create_index("ix_customers_email", "customers", ["email"])
    op.create_index("uq_customers_owner_email", "customers", ["owner_id", "email"], unique=True)

    with op.batch_alter_table("orders") as batch:
        batch.drop_constraint("uq_orders_order_number", type_="unique")
    op.drop_index("ix_orders_order_number", table_name="orders")
    op.create_index("ix_orders_order_number", "orders", ["order_number"])
    op.create_index("uq_orders_owner_number", "orders", ["owner_id", "order_number"], unique=True)

    with op.batch_alter_table("invoices") as batch:
        batch.drop_constraint("uq_invoices_invoice_number", type_="unique")
    op.drop_index("ix_invoices_invoice_number", table_name="invoices")
    op.create_index("ix_invoices_invoice_number", "invoices", ["invoice_number"])
    op.create_index("uq_invoices_owner_number", "invoices", ["owner_id", "invoice_number"], unique=True)

    # Prepaid credits
    op.add_column("users", sa.Column("credit_balance", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "credit_ledger",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("balance_after", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("email_job_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_credit_ledger_user_created", "credit_ledger", ["user_id", "created_at"])
    op.create_index("uq_credit_ledger_email_job", "credit_ledger", ["email_job_id"], unique=True)

    # Where users go to buy credits
    op.add_column("queue_settings", sa.Column("contact_telegram", sa.String(100), nullable=True))
    op.add_column("queue_settings", sa.Column("contact_whatsapp", sa.String(30), nullable=True))
    op.add_column("queue_settings", sa.Column("credits_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("queue_settings", "credits_note")
    op.drop_column("queue_settings", "contact_whatsapp")
    op.drop_column("queue_settings", "contact_telegram")
    op.drop_table("credit_ledger")
    op.drop_column("users", "credit_balance")

    op.drop_index("uq_invoices_owner_number", table_name="invoices")
    op.drop_index("ix_invoices_invoice_number", table_name="invoices")
    op.create_index("ix_invoices_invoice_number", "invoices", ["invoice_number"], unique=True)
    with op.batch_alter_table("invoices") as batch:
        batch.create_unique_constraint("uq_invoices_invoice_number", ["invoice_number"])

    op.drop_index("uq_orders_owner_number", table_name="orders")
    op.drop_index("ix_orders_order_number", table_name="orders")
    op.create_index("ix_orders_order_number", "orders", ["order_number"], unique=True)
    with op.batch_alter_table("orders") as batch:
        batch.create_unique_constraint("uq_orders_order_number", ["order_number"])

    op.drop_index("uq_customers_owner_email", table_name="customers")
    op.drop_index("ix_customers_email", table_name="customers")
    op.create_index("ix_customers_email", "customers", ["email"], unique=True)
    with op.batch_alter_table("customers") as batch:
        batch.create_unique_constraint("uq_customers_email", ["email"])

    for table in reversed(OWNED_TABLES):
        op.drop_index(f"ix_{table}_owner_id", table_name=table)
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_owner_id_users", type_="foreignkey")
            batch.drop_column("owner_id")
