"""Active template re-rendering controls and per-job template/output tracking

Revision ID: 20261209_0006
Revises: 20261209_0005
Create Date: 2026-12-09 22:20:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0006"
down_revision: Union[str, Sequence[str], None] = "20261209_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.add_column(
            sa.Column("use_active_template", sa.Boolean(), nullable=False, server_default=sa.true())
        )

    with op.batch_alter_table("send_batches") as batch_op:
        batch_op.add_column(sa.Column("use_active_template", sa.Boolean(), nullable=True))

    with op.batch_alter_table("email_jobs") as batch_op:
        batch_op.add_column(sa.Column("template_version_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.add_column(sa.Column("template_label", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("output_format", sa.String(length=24), nullable=True))
        batch_op.create_foreign_key(
            "fk_email_jobs_template_version_id",
            "template_versions",
            ["template_version_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("email_jobs") as batch_op:
        batch_op.drop_constraint("fk_email_jobs_template_version_id", type_="foreignkey")
        batch_op.drop_column("output_format")
        batch_op.drop_column("template_label")
        batch_op.drop_column("template_version_id")

    with op.batch_alter_table("send_batches") as batch_op:
        batch_op.drop_column("use_active_template")

    with op.batch_alter_table("invoices") as batch_op:
        batch_op.drop_column("use_active_template")
