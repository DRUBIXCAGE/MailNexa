"""Custom HTML templates, pdf_image output format, and custom email body

Revision ID: 20261209_0004
Revises: 20261209_0003
Create Date: 2026-12-09 15:10:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0004"
down_revision: Union[str, Sequence[str], None] = "20261209_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "template_versions",
        sa.Column("template_format", sa.String(length=24), nullable=False, server_default="overlay"),
    )
    op.add_column(
        "template_versions",
        sa.Column("output_format", sa.String(length=24), nullable=True),
    )
    op.add_column(
        "template_versions",
        sa.Column("validation_warnings_json", sa.JSON(), nullable=False, server_default="[]"),
    )

    op.add_column("invoices", sa.Column("output_format", sa.String(length=24), nullable=True))

    op.add_column(
        "settings",
        sa.Column("default_invoice_output", sa.String(length=24), nullable=False, server_default="pdf_text"),
    )
    op.add_column("settings", sa.Column("custom_email_subject", sa.String(length=500), nullable=True))
    op.add_column("settings", sa.Column("custom_email_html", sa.Text(), nullable=True))
    op.add_column(
        "settings",
        sa.Column("embed_invoice_image", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.add_column("send_batches", sa.Column("invoice_output_override", sa.String(length=24), nullable=True))


def downgrade() -> None:
    op.drop_column("send_batches", "invoice_output_override")
    op.drop_column("settings", "embed_invoice_image")
    op.drop_column("settings", "custom_email_html")
    op.drop_column("settings", "custom_email_subject")
    op.drop_column("settings", "default_invoice_output")
    op.drop_column("invoices", "output_format")
    op.drop_column("template_versions", "validation_warnings_json")
    op.drop_column("template_versions", "output_format")
    op.drop_column("template_versions", "template_format")
