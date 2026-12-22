"""add scheduled_reports and scheduled_report_runs tables (T2.1)

Implements the documented-but-missing "scheduled report export" feature
(docs/features/reporting/scheduled-exports.md). Report definitions already existed
with a bare schedule_cron column but no delivery, run-now, history, or retention.

Two tables are added:

* ``scheduled_reports`` — delivery configuration for a report definition: the
  report it wraps, a 5-field cron expression, output format (csv/json/excel),
  comma-separated recipients, email subject/body templates, an attachment flag,
  and an enabled toggle. One report definition can have multiple schedules.
* ``scheduled_report_runs`` — one row per execution for auditability: status,
  trigger source (schedule/manual), timing, row count, whether email was sent,
  any error, and the output file path.

No backfill is needed (fresh tables). The migration is reversible.

Revision ID: u1v2w3x4y5z6
Revises: t0u1v2w3x4y5
Create Date: 2026-12-21 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import context
from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision: str = 'u1v2w3x4y5z6'
down_revision: Union[str, None] = 't0u1v2w3x4y5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scheduled_reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("report_definition_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("cron_expression", sa.String(length=100), nullable=False),
        sa.Column("timezone", sa.String(length=50), nullable=True),
        sa.Column("format", sa.String(length=20), nullable=True),
        sa.Column("recipients", sa.Text(), nullable=True),
        sa.Column("subject_template", sa.Text(), nullable=True),
        sa.Column("body_template", sa.Text(), nullable=True),
        sa.Column("include_attachment", sa.Boolean(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=20), nullable=True),
        sa.ForeignKeyConstraint(
            ["report_definition_id"], ["report_definitions.id"],
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_scheduled_reports_report_definition_id",
        "scheduled_reports",
        ["report_definition_id"],
    )
    op.create_index("ix_scheduled_reports_enabled", "scheduled_reports", ["enabled"])
    # One scheduled delivery per report definition (upsert semantics in the API).
    op.create_index(
        "uq_scheduled_reports_report_definition_id",
        "scheduled_reports",
        ["report_definition_id"],
        unique=True,
    )

    op.create_table(
        "scheduled_report_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scheduled_report_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("triggered_by", sa.String(length=20), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rows_exported", sa.Integer(), nullable=True),
        sa.Column("email_sent", sa.Boolean(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("output_path", sa.String(length=500), nullable=True),
        sa.ForeignKeyConstraint(
            ["scheduled_report_id"], ["scheduled_reports.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_scheduled_report_runs_scheduled_report_id",
        "scheduled_report_runs",
        ["scheduled_report_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_scheduled_report_runs_scheduled_report_id", table_name="scheduled_report_runs")
    op.drop_table("scheduled_report_runs")
    op.drop_index("ix_scheduled_reports_enabled", table_name="scheduled_reports")
    op.drop_index("ix_scheduled_reports_report_definition_id", table_name="scheduled_reports")
    op.drop_table("scheduled_reports")
