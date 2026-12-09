"""Stage 3 reliability, automation, and template editor schema

Revision ID: 20261209_0003
Revises: 20261209_0002
Create Date: 2026-12-09 01:45:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0003"
down_revision: Union[str, Sequence[str], None] = "20261209_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("email_jobs", sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("email_jobs", sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="4"))
    op.add_column("email_jobs", sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_jobs", sa.Column("lease_owner", sa.String(length=128), nullable=True))
    op.add_column("email_jobs", sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_jobs", sa.Column("smtp_handoff_started_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_email_jobs_next_attempt_at", "email_jobs", ["next_attempt_at"])
    op.create_index("ix_email_jobs_lease_until", "email_jobs", ["lease_until"])

    op.create_table(
        "suppressions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("address", sa.String(length=320), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("address", name="uq_suppressions_address"),
    )
    op.create_index("ix_suppressions_address", "suppressions", ["address"], unique=True)

    op.create_table(
        "suppression_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("address", sa.String(length=320), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False, server_default="owner"),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_suppression_audit_logs_address", "suppression_audit_logs", ["address"])
    op.create_index("ix_suppression_audit_logs_created_at", "suppression_audit_logs", ["created_at"])

    op.create_table(
        "dead_letters",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("email_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("resolution", sa.String(length=32), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", name="uq_dead_letters_job_id"),
    )
    op.create_index("ix_dead_letters_job_id", "dead_letters", ["job_id"], unique=True)
    op.create_index("ix_dead_letters_created_at", "dead_letters", ["created_at"])

    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("aggregate", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.String(length=128), nullable=False),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("aggregate_id", "event_type", "idempotency_key", name="uq_outbox_idem"),
    )
    op.create_index("ix_outbox_aggregate_id", "outbox", ["aggregate_id"])
    op.create_index("ix_outbox_dispatched_at", "outbox", ["dispatched_at"])
    op.create_index("ix_outbox_created_at", "outbox", ["created_at"])

    op.create_table(
        "job_idempotency",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "job_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("email_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "purpose", name="uq_job_idempotency_job_purpose"),
    )
    op.create_index("ix_job_idempotency_job_id", "job_idempotency", ["job_id"])

    op.create_table(
        "rate_limits",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("scope", sa.String(length=24), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("tokens", sa.Numeric(12, 4), nullable=False, server_default="10.0000"),
        sa.Column("last_refill_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("scope", "key", name="uq_rate_limits_scope_key"),
    )

    op.create_table(
        "reconciliation_reports",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("total_orders", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("accepted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bounced_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("suppressed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pending_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unknown_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stuck_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dead_letter_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("missing_invoice_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_reconciliation_reports_report_date", "reconciliation_reports", ["report_date"])
    op.create_index("ix_reconciliation_reports_created_at", "reconciliation_reports", ["created_at"])

    op.create_table(
        "invoice_templates",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("active_version_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "template_versions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "template_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("invoice_templates.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("background_filename", sa.String(length=255), nullable=False),
        sa.Column("background_mime", sa.String(length=128), nullable=False),
        sa.Column("background_storage_path", sa.Text(), nullable=False),
        sa.Column("page_width", sa.Float(), nullable=False, server_default="612.0"),
        sa.Column("page_height", sa.Float(), nullable=False, server_default="792.0"),
        sa.Column("items_region_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("template_id", "version_number", name="uq_template_version_num"),
    )
    op.create_index("ix_template_versions_template_id", "template_versions", ["template_id"])

    op.create_table(
        "template_field_mappings",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "version_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("template_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("field_key", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("x", sa.Float(), nullable=False),
        sa.Column("y", sa.Float(), nullable=False),
        sa.Column("width", sa.Float(), nullable=False, server_default="160.0"),
        sa.Column("height", sa.Float(), nullable=False, server_default="20.0"),
        sa.Column("font_family", sa.String(length=64), nullable=False, server_default="Helvetica"),
        sa.Column("font_size", sa.Float(), nullable=False, server_default="10.0"),
        sa.Column("color_hex", sa.String(length=16), nullable=False, server_default="#0F172A"),
        sa.Column("align", sa.String(length=16), nullable=False, server_default="left"),
        sa.Column("is_item_column", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_template_field_mappings_version_id", "template_field_mappings", ["version_id"])

    op.create_table(
        "template_fonts",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("family_key", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("family_key", name="uq_template_fonts_family_key"),
    )

    with op.batch_alter_table("invoices") as batch_op:
        batch_op.add_column(sa.Column("template_version_id", sa.Uuid(as_uuid=True), nullable=True))
        batch_op.create_foreign_key(
            "fk_invoices_template_version_id",
            "template_versions",
            ["template_version_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("invoices") as batch_op:
        batch_op.drop_constraint("fk_invoices_template_version_id", type_="foreignkey")
        batch_op.drop_column("template_version_id")
    op.drop_table("template_fonts")
    op.drop_table("template_field_mappings")
    op.drop_table("template_versions")
    op.drop_table("invoice_templates")
    op.drop_table("reconciliation_reports")
    op.drop_table("rate_limits")
    op.drop_table("job_idempotency")
    op.drop_table("outbox")
    op.drop_table("dead_letters")
    op.drop_table("suppression_audit_logs")
    op.drop_table("suppressions")
    op.drop_index("ix_email_jobs_lease_until", table_name="email_jobs")
    op.drop_index("ix_email_jobs_next_attempt_at", table_name="email_jobs")
    op.drop_column("email_jobs", "smtp_handoff_started_at")
    op.drop_column("email_jobs", "lease_until")
    op.drop_column("email_jobs", "lease_owner")
    op.drop_column("email_jobs", "next_attempt_at")
    op.drop_column("email_jobs", "max_attempts")
    op.drop_column("email_jobs", "attempt_count")
