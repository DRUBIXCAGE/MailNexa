"""Stage 2 deliverability schema extensions

Revision ID: 20261209_0002
Revises: 20261209_0001
Create Date: 2026-12-09 01:35:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0002"
down_revision: Union[str, Sequence[str], None] = "20261209_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("email_jobs", sa.Column("envelope_token", sa.String(length=128), nullable=True))
    op.add_column("email_jobs", sa.Column("bounce_type", sa.String(length=16), nullable=True))
    op.add_column("email_jobs", sa.Column("bounce_code", sa.String(length=32), nullable=True))
    op.add_column("email_jobs", sa.Column("bounce_detail", sa.Text(), nullable=True))
    op.add_column("email_jobs", sa.Column("bounced_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_email_jobs_message_id", "email_jobs", ["message_id"])
    op.create_index("ix_email_jobs_envelope_token", "email_jobs", ["envelope_token"])

    op.create_table(
        "seed_mailboxes",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("email_address", sa.String(length=320), nullable=False),
        sa.Column("imap_host", sa.String(length=255), nullable=False),
        sa.Column("imap_port", sa.Integer(), nullable=False, server_default="993"),
        sa.Column("security_mode", sa.String(length=20), nullable=False, server_default="SSL_TLS"),
        sa.Column("username", sa.String(length=255), nullable=False),
        sa.Column("encrypted_password", sa.Text(), nullable=False, server_default=""),
        sa.Column("spam_folder", sa.String(length=128), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_test_status", sa.String(length=20), nullable=True),
        sa.Column("last_test_message", sa.Text(), nullable=True),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_seed_mailboxes_provider", "seed_mailboxes", ["provider"])

    op.create_table(
        "bounce_mailbox",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("email_address", sa.String(length=320), nullable=False, server_default=""),
        sa.Column("imap_host", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("imap_port", sa.Integer(), nullable=False, server_default="993"),
        sa.Column("security_mode", sa.String(length=20), nullable=False, server_default="SSL_TLS"),
        sa.Column("username", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("encrypted_password", sa.Text(), nullable=False, server_default=""),
        sa.Column("folder", sa.String(length=128), nullable=False, server_default="INBOX"),
        sa.Column("use_verp", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_poll_status", sa.String(length=20), nullable=True),
        sa.Column("last_poll_message", sa.Text(), nullable=True),
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "auth_results",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("domain", sa.String(length=255), nullable=False),
        sa.Column("dkim_selector", sa.String(length=128), nullable=True),
        sa.Column("spf", sa.String(length=32), nullable=False),
        sa.Column("dkim", sa.String(length=32), nullable=False),
        sa.Column("dmarc", sa.String(length=32), nullable=False),
        sa.Column("spf_aligned", sa.Boolean(), nullable=True),
        sa.Column("dkim_aligned", sa.Boolean(), nullable=True),
        sa.Column("alignment", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_auth_results_domain", "auth_results", ["domain"])
    op.create_index("ix_auth_results_created_at", "auth_results", ["created_at"])

    op.create_table(
        "inbox_tests",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "seed_mailbox_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("seed_mailboxes.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("seed_address", sa.String(length=320), nullable=False),
        sa.Column("placement", sa.String(length=24), nullable=False),
        sa.Column("folder_found", sa.String(length=128), nullable=True),
        sa.Column("message_id", sa.String(length=255), nullable=True),
        sa.Column("auth_results_raw", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_inbox_tests_run_id", "inbox_tests", ["run_id"])
    op.create_index("ix_inbox_tests_created_at", "inbox_tests", ["created_at"])

    op.create_table(
        "blocklist_checks",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("target", sa.String(length=255), nullable=False),
        sa.Column("list_name", sa.String(length=128), nullable=False),
        sa.Column("list_zone", sa.String(length=255), nullable=False),
        sa.Column("listed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("response_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_blocklist_checks_run_id", "blocklist_checks", ["run_id"])
    op.create_index("ix_blocklist_checks_created_at", "blocklist_checks", ["created_at"])


def downgrade() -> None:
    op.drop_table("blocklist_checks")
    op.drop_table("inbox_tests")
    op.drop_table("auth_results")
    op.drop_table("bounce_mailbox")
    op.drop_table("seed_mailboxes")
    op.drop_index("ix_email_jobs_envelope_token", table_name="email_jobs")
    op.drop_index("ix_email_jobs_message_id", table_name="email_jobs")
    op.drop_column("email_jobs", "bounced_at")
    op.drop_column("email_jobs", "bounce_detail")
    op.drop_column("email_jobs", "bounce_code")
    op.drop_column("email_jobs", "bounce_type")
    op.drop_column("email_jobs", "envelope_token")
