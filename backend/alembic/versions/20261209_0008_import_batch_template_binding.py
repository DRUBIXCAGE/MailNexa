"""Bind invoice template version and output format to import batches

Revision ID: 20261209_0008
Revises: 20261209_0007
Create Date: 2026-12-09 23:35:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0008"
down_revision: Union[str, Sequence[str], None] = "20261209_0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("import_batches") as batch_op:
        batch_op.add_column(sa.Column("template_version_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.add_column(sa.Column("output_format", sa.String(length=24), nullable=True))
        batch_op.add_column(
            sa.Column("template_pinned", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.create_index("ix_import_batches_template_version_id", ["template_version_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_import_batches_template_version_id",
            "template_versions",
            ["template_version_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("import_batches") as batch_op:
        batch_op.drop_constraint("fk_import_batches_template_version_id", type_="foreignkey")
        batch_op.drop_index("ix_import_batches_template_version_id")
        batch_op.drop_column("template_pinned")
        batch_op.drop_column("output_format")
        batch_op.drop_column("template_version_id")
