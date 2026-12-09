"""Multi-SMTP accounts, provider presets, CSV account imports, and store-to-SMTP bindings

Revision ID: 20261209_0007
Revises: 20261209_0006
Create Date: 2026-12-09 23:15:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0007"
down_revision: Union[str, Sequence[str], None] = "20261209_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "smtp_accounts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("provider", sa.String(length=48), nullable=False, server_default="custom_smtp"),
        sa.Column("aws_region", sa.String(length=32), nullable=True),
        sa.Column("smtp_host", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("smtp_port", sa.Integer(), nullable=False, server_default="587"),
        sa.Column("security_mode", sa.String(length=20), nullable=False, server_default="STARTTLS"),
        sa.Column("username", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("encrypted_password", sa.Text(), nullable=False, server_default=""),
        sa.Column("sender_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("sender_email", sa.String(length=320), nullable=False),
        sa.Column("sender_domain", sa.String(length=255), nullable=False),
        sa.Column("per_minute_limit", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("daily_limit", sa.Integer(), nullable=False, server_default="500"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ACTIVE"),
        sa.Column("paused_reason", sa.Text(), nullable=True),
        sa.Column("cooling_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_test_status", sa.String(length=20), nullable=True),
        sa.Column("last_test_message", sa.Text(), nullable=True),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_smtp_accounts_sender_domain", "smtp_accounts", ["sender_domain"], unique=False)
    op.create_index("ix_smtp_accounts_status", "smtp_accounts", ["status"], unique=False)

    op.create_table(
        "account_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("account_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("account_label", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("action", sa.String(length=48), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["smtp_accounts.id"], name="fk_account_audit_logs_account_id", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_account_audit_logs_account_id", "account_audit_logs", ["account_id"], unique=False)
    op.create_index("ix_account_audit_logs_created_at", "account_audit_logs", ["created_at"], unique=False)

    op.create_table(
        "smtp_account_import_batches",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("headers_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("imported_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rejected_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rejected_rows_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    with op.batch_alter_table("import_batches") as batch_op:
        batch_op.add_column(sa.Column("smtp_account_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_index("ix_import_batches_smtp_account_id", ["smtp_account_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_import_batches_smtp_account_id",
            "smtp_accounts",
            ["smtp_account_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(sa.Column("smtp_account_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_index("ix_orders_smtp_account_id", ["smtp_account_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_orders_smtp_account_id",
            "smtp_accounts",
            ["smtp_account_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("send_batches") as batch_op:
        batch_op.add_column(sa.Column("smtp_account_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_index("ix_send_batches_smtp_account_id", ["smtp_account_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_send_batches_smtp_account_id",
            "smtp_accounts",
            ["smtp_account_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("email_jobs") as batch_op:
        batch_op.add_column(sa.Column("smtp_account_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_index("ix_email_jobs_smtp_account_id", ["smtp_account_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_email_jobs_smtp_account_id",
            "smtp_accounts",
            ["smtp_account_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("email_jobs") as batch_op:
        batch_op.drop_constraint("fk_email_jobs_smtp_account_id", type_="foreignkey")
        batch_op.drop_index("ix_email_jobs_smtp_account_id")
        batch_op.drop_column("smtp_account_id")

    with op.batch_alter_table("send_batches") as batch_op:
        batch_op.drop_constraint("fk_send_batches_smtp_account_id", type_="foreignkey")
        batch_op.drop_index("ix_send_batches_smtp_account_id")
        batch_op.drop_column("smtp_account_id")

    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_constraint("fk_orders_smtp_account_id", type_="foreignkey")
        batch_op.drop_index("ix_orders_smtp_account_id")
        batch_op.drop_column("smtp_account_id")

    with op.batch_alter_table("import_batches") as batch_op:
        batch_op.drop_constraint("fk_import_batches_smtp_account_id", type_="foreignkey")
        batch_op.drop_index("ix_import_batches_smtp_account_id")
        batch_op.drop_column("smtp_account_id")

    op.drop_table("smtp_account_import_batches")
    op.drop_index("ix_account_audit_logs_created_at", table_name="account_audit_logs")
    op.drop_index("ix_account_audit_logs_account_id", table_name="account_audit_logs")
    op.drop_table("account_audit_logs")
    op.drop_index("ix_smtp_accounts_status", table_name="smtp_accounts")
    op.drop_index("ix_smtp_accounts_sender_domain", table_name="smtp_accounts")
    op.drop_table("smtp_accounts")
