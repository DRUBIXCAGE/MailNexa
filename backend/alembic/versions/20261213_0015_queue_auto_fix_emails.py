"""Queue setting: auto-fix obvious recipient email typos before sending

Revision ID: 20261213_0015
Revises: 20261212_0014
Create Date: 2026-12-13 10:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261213_0015"
down_revision: Union[str, Sequence[str], None] = "20261212_0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "queue_settings",
        sa.Column("auto_fix_emails", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("queue_settings", "auto_fix_emails")
