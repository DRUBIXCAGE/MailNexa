"""Add Business Profile settings and extended optional order/customer/item fields

Revision ID: 20261210_0009
Revises: 20261209_0008
Create Date: 2026-12-10 01:45:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261210_0009"
down_revision: Union[str, Sequence[str], None] = "20261209_0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("settings") as batch_op:
        batch_op.add_column(sa.Column("business_name", sa.String(length=255), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("business_email", sa.String(length=320), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("business_gstin", sa.String(length=64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("payment_method", sa.String(length=128), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("bank_name", sa.String(length=255), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("bank_account_number", sa.String(length=128), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("bank_ifsc", sa.String(length=64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("upi_id", sa.String(length=128), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("payment_instructions", sa.Text(), nullable=False, server_default=""))

    with op.batch_alter_table("customers") as batch_op:
        batch_op.add_column(sa.Column("company", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("gstin", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("phone", sa.String(length=64), nullable=True))

    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(sa.Column("external_invoice_id", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("due_date", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("invoice_status", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("customer_company", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("customer_gstin", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("customer_phone", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("po_number", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("payment_terms", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("service_period", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("place_of_supply", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("invoice_notes", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("tax_label", sa.String(length=64), nullable=False, server_default="Tax"))

    with op.batch_alter_table("order_items") as batch_op:
        batch_op.add_column(sa.Column("item_details", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("item_hsn_sac", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("item_tax_rate", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("order_items") as batch_op:
        batch_op.drop_column("item_tax_rate")
        batch_op.drop_column("item_hsn_sac")
        batch_op.drop_column("item_details")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_column("tax_label")
        batch_op.drop_column("invoice_notes")
        batch_op.drop_column("place_of_supply")
        batch_op.drop_column("service_period")
        batch_op.drop_column("payment_terms")
        batch_op.drop_column("po_number")
        batch_op.drop_column("customer_phone")
        batch_op.drop_column("customer_gstin")
        batch_op.drop_column("customer_company")
        batch_op.drop_column("invoice_status")
        batch_op.drop_column("due_date")
        batch_op.drop_column("external_invoice_id")

    with op.batch_alter_table("customers") as batch_op:
        batch_op.drop_column("phone")
        batch_op.drop_column("gstin")
        batch_op.drop_column("company")

    with op.batch_alter_table("settings") as batch_op:
        batch_op.drop_column("payment_instructions")
        batch_op.drop_column("upi_id")
        batch_op.drop_column("bank_ifsc")
        batch_op.drop_column("bank_account_number")
        batch_op.drop_column("bank_name")
        batch_op.drop_column("payment_method")
        batch_op.drop_column("business_gstin")
        batch_op.drop_column("business_email")
        batch_op.drop_column("business_name")
