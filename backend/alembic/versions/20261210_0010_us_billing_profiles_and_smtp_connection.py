"""Add US billing profiles table and connect billing profiles to SMTP accounts and orders

Revision ID: 20261210_0010
Revises: 20261210_0009
Create Date: 2026-12-10 05:25:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261210_0010"
down_revision: Union[str, Sequence[str], None] = "20261210_0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "billing_profiles",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("profile_name", sa.String(length=120), nullable=False),
        sa.Column("business_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("business_email", sa.String(length=320), nullable=False, server_default=""),
        sa.Column("business_phone", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("business_address", sa.Text(), nullable=False, server_default=""),
        sa.Column("tax_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("payment_method", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("bank_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("bank_account_number", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("routing_number", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("swift_code", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("payment_link", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("payment_instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("default_tax_label", sa.String(length=64), nullable=False, server_default="Tax"),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    with op.batch_alter_table("settings") as batch_op:
        batch_op.add_column(sa.Column("business_phone", sa.String(length=64), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("business_address", sa.Text(), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("swift_code", sa.String(length=64), nullable=False, server_default=""))

    with op.batch_alter_table("smtp_accounts") as batch_op:
        batch_op.add_column(sa.Column("billing_profile_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_index("ix_smtp_accounts_billing_profile_id", ["billing_profile_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_smtp_accounts_billing_profile_id",
            "billing_profiles",
            ["billing_profile_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(sa.Column("billing_profile_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_index("ix_orders_billing_profile_id", ["billing_profile_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_orders_billing_profile_id",
            "billing_profiles",
            ["billing_profile_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("fk_orders_billing_profile_id", type_="foreignkey")
        batch_op.drop_index("ix_orders_billing_profile_id")
        batch_op.drop_column("billing_profile_id")

    with op.batch_alter_table("smtp_accounts") as batch_op:
        batch_op.drop_constraint("fk_smtp_accounts_billing_profile_id", type_="foreignkey")
        batch_op.drop_index("ix_smtp_accounts_billing_profile_id")
        batch_op.drop_column("billing_profile_id")

    with op.batch_alter_table("settings") as batch_op:
        batch_op.drop_column("swift_code")
        batch_op.drop_column("business_address")
        batch_op.drop_column("business_phone")

    op.drop_table("billing_profiles")
