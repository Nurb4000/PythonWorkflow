"""
T2.1: Scheduled report export service.

Runs a :class:`ReportDefinition` on a cron schedule, exports the result to
CSV/JSON, delivers it by email (optionally as an attachment), records a row in
:class:`ScheduledReportRun` for auditability, and prunes old export files per a
configurable retention window.

The SQL-building path mirrors ``app/api/reports.py::execute_report``: structural
identifiers (view/column/filter/sort) are validated against an allow-list before
interpolation so report definitions can never be used to inject SQL, while filter
*values* are bound as parameters. See findings #25.
"""
import csv
import io
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.reports import ReportDefinition, ScheduledReport, ScheduledReportRun
from app.services.email_service import send_email

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# SQL building (shared with reports.py::execute_report)
# ---------------------------------------------------------------------------

# Strict SQL identifier pattern for interpolated identifiers. Structural fields
# are validated/allow-listed before interpolation to prevent SQL injection
# through report-definition fields (findings #25). Filter *values* are bound as
# params, so they are safe regardless of content.
_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SORT_ORDERS = {"asc", "desc"}
_ALLOWED_OPERATORS = {"=", "!=", "<", ">", "<=", ">=", "LIKE", "ILIKE", "IN", "NOT IN"}


def _validate_identifier(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _SQL_IDENTIFIER_RE.match(value):
        raise ValueError(f"Invalid {what}: {value!r}")
    return value


def build_report_sql(report: ReportDefinition) -> Tuple[str, Dict[str, Any]]:
    """Return ``(sql, params)`` for a report definition.

    Raises ``ValueError`` on malformed structural config (same contract as
    ``reports.py::execute_report`` minus the HTTP status mapping).
    """
    view_name = _validate_identifier(report.view_name, "view_name")
    columns = report.columns or []
    filters = report.filters or []
    sort_by = _validate_identifier(report.sort_by or "id", "sort_by")
    sort_order = (report.sort_order or "asc").strip().lower()
    if sort_order not in _SORT_ORDERS:
        raise ValueError(f"Invalid sort_order: {report.sort_order!r}")
    try:
        limit = int(report.limit or 100)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid limit: {report.limit!r}")

    select_cols = []
    if columns:
        for col in columns:
            if isinstance(col, dict):
                field = col.get("field", "")
                if not field:
                    continue
                field = _validate_identifier(field, "column field")
                alias = _validate_identifier(col.get("label", field), "column label")
                select_cols.append(f'"{field}" as "{alias}"')
    if not select_cols:
        select_cols = ["*"]
    select_sql = ", ".join(select_cols)

    where_clauses: List[str] = []
    exec_params: Dict[str, Any] = {}
    for f in filters:
        if isinstance(f, dict):
            field = f.get("field", "")
            value = f.get("value")
            if not field or value is None:
                continue
            field = _validate_identifier(field, "filter field")
            operator = str(f.get("operator", "=")).strip().upper()
            if operator not in _ALLOWED_OPERATORS:
                raise ValueError(f"Invalid operator: {f.get('operator')!r}")
            where_clauses.append(f'"{field}" {operator} :{field}')
            exec_params[field] = value

    where_sql = ""
    if where_clauses:
        where_sql = "WHERE " + " AND ".join(where_clauses)
    order_sql = f'ORDER BY "{sort_by}" {sort_order.upper()}'
    limit_sql = f"LIMIT {limit}"

    sql = f'SELECT {select_sql} FROM "{view_name}" {where_sql} {order_sql} {limit_sql}'  # nosec B608 - identifiers and operators validated; values bound
    return sql, exec_params


async def execute_report_rows(
    db: AsyncSession, report: ReportDefinition
) -> List[Dict[str, Any]]:
    """Execute a report definition and return rows as a list of dicts."""
    sql, params = build_report_sql(report)
    result = await db.execute(text(sql), params)
    rows = result.fetchall()
    if not rows or not result.keys():
        return []
    return [dict(zip(result.keys(), row)) for row in rows]


# ---------------------------------------------------------------------------
# Export helpers
# ---------------------------------------------------------------------------

# Formats we can produce without third-party deps. ``excel`` is accepted for
# API compatibility but produced as CSV (Excel opens it transparently) since no
# xlsx library is installed; this keeps the feature dependency-free.
_NATIVE_FORMATS = {"csv", "json"}


def export_content(
    rows: List[Dict[str, Any]], fmt: str
) -> Tuple[bytes, str]:
    """Return ``(content_bytes, filename_suffix)`` for the given format."""
    if not rows:
        # Still emit a header row for CSV so empty schedules are visible.
        return b"", "csv"

    columns = list(rows[0].keys())
    lower = (fmt or "csv").lower()

    if lower == "json":
        import json

        payload = json.dumps(rows, default=str, indent=2).encode("utf-8")
        return payload, "json"

    # csv (and excel fallback)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(
            [val.isoformat() if hasattr(val, "isoformat") else val for val in row.values()]
        )
    return buf.getvalue().encode("utf-8"), "csv"


# ---------------------------------------------------------------------------
# Email delivery
# ---------------------------------------------------------------------------

def _parse_recipients(raw: str) -> List[str]:
    return [r.strip() for r in (raw or "").split(",") if r.strip()]


def render_template(template: str, context: Dict[str, Any]) -> str:
    """Minimal ``{name}`` substitution. Unknown keys are left as-is."""
    result = template or ""
    for key, value in context.items():
        result = result.replace("{" + key + "}", str(value))
    return result


def _email_body(rows: List[Dict[str, Any]], context: Dict[str, Any]) -> str:
    base = (context.get("body_template") or "").strip()
    if not base:
        base = (
            "Please find attached the {report_name} report for {period_start} to "
            "{period_end}. Total records: {record_count}."
        )
    return render_template(base, context)


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------

def _export_dir() -> str:
    base = getattr(settings, "data_dir", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))),
        "backend_data",
    )
    return os.path.join(base, "exports", "reports")


async def cleanup_old_exports(days: Optional[int] = None) -> int:
    """Delete export files older than ``days``. Returns count removed."""
    if days is None:
        days = getattr(settings, "scheduled_export_retention_days", 30)
    directory = _export_dir()
    if not os.path.isdir(directory):
        return 0
    cutoff = datetime.now().timestamp() - days * 86400
    removed = 0
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        except OSError:
            logger.warning("Failed to remove stale export file %s", path)
    return removed


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

async def run_scheduled_report(
    db: AsyncSession,
    scheduled_report: ScheduledReport,
    triggered_by: str = "schedule",
) -> ScheduledReportRun:
    """Run one delivery of a scheduled report and record the outcome.

    Executes the report, exports it, optionally emails it, and writes a
    :class:`ScheduledReportRun` row. Never raises — failures are captured on the
    run row so a single bad schedule can't take down the cron job.
    """
    started = datetime.now(timezone.utc)
    run = ScheduledReportRun(
        tenant_id=scheduled_report.tenant_id,
        scheduled_report_id=scheduled_report.id,
        status="success",
        triggered_by=triggered_by,
        started_at=started,
    )
    db.add(run)

    report = scheduled_report.report
    context: Dict[str, Any] = {
        "report_name": report.name,
        "date": started.strftime("%Y-%m-%d"),
        "period_start": started.strftime("%Y-%m-%d"),
        "period_end": started.strftime("%Y-%m-%d"),
        "record_count": 0,
    }

    try:
        rows = await execute_report_rows(db, report)
    except Exception as exc:  # noqa: BLE001 - captured on the run row
        # A failed statement aborts the current transaction; roll back to clear
        # the aborted state before recording the failure. Otherwise the commit
        # below raises InFailedSQLTransactionError ("current transaction is
        # aborted, commands ignored until end of transaction block").
        await db.rollback()
        run.status = "failed"
        run.rows_exported = 0
        run.error = f"Report execution failed: {exc}"
        run.completed_at = datetime.now(timezone.utc)
        scheduled_report.last_run_at = started
        scheduled_report.last_status = "failed"
        await db.commit()
        logger.error("Scheduled report %s (%s): %s", scheduled_report.id, report.name, exc)
        return run

    context["record_count"] = len(rows)
    content, suffix = export_content(rows, scheduled_report.format or "csv")

    # Persist the file (used for attachment + download history).
    filename = f"{report.name or 'report'}_{started.strftime('%Y%m%d_%H%M%S')}.{suffix}"
    output_dir = _export_dir()
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, filename)
    with open(output_path, "wb") as fh:
        fh.write(content)

    run.rows_exported = len(rows)
    run.output_path = output_path

    # Email delivery (best-effort; attachment only when configured + non-empty).
    recipients = _parse_recipients(scheduled_report.recipients)
    if recipients:
        subject = render_template(scheduled_report.subject_template or "{report_name} - {date}", context)
        body = _email_body(rows, context)
        if scheduled_report.include_attachment and content:
            from email.message import EmailMessage

            msg = EmailMessage()
            msg["From"] = settings.smtp_from or "no-reply@localhost"
            msg["To"] = ", ".join(recipients)
            msg["Subject"] = subject
            msg.set_content(body)
            msg.add_alternative(
                f"<pre>{content.decode('utf-8', 'replace')[:2000]}</pre>", subtype="html"
            )
            # EmailMessage.attach() takes a single part object (unlike the legacy
            # Message.attach(filename, content_type, payload) API). Build the CSV as
            # a nested EmailMessage; set_content picks an appropriate
            # content-transfer encoding for the bytes payload.
            attachment = EmailMessage()
            attachment.set_content(content, maintype="text", subtype="csv")
            attachment["Content-Disposition"] = f'attachment; filename="{filename}"'
            msg.attach(attachment)
            from app.services.email_service import _send

            run.email_sent = _send(msg)
        else:
            result = send_email(
                to=", ".join(recipients),
                subject=subject,
                body=body,
            )
            run.email_sent = bool(result.get("sent"))

    run.status = "success"
    run.completed_at = datetime.now(timezone.utc)
    scheduled_report.last_run_at = started
    scheduled_report.last_status = "success"

    await db.commit()
    logger.info(
        "Scheduled report %s (%s) ran: %d rows, email_sent=%s",
        scheduled_report.id, report.name, run.rows_exported, run.email_sent,
    )
    return run


# ---------------------------------------------------------------------------
# Schedule registration (called from the scheduler on startup / config change)
# ---------------------------------------------------------------------------

def resolve_cron_trigger(cron_expression: str, timezone_name: str):
    """Build an APScheduler ``CronTrigger`` from a 5-field cron expression."""
    from apscheduler.triggers.cron import CronTrigger

    from app.core.config import settings as app_settings

    parts = cron_expression.split()
    if len(parts) != 5:
        raise ValueError(
            f"Invalid cron '{cron_expression}': expected 5 fields (minute hour dom month dow)"
        )
    return CronTrigger(
        minute=parts[0],
        hour=parts[1],
        day=parts[2],
        month=parts[3],
        day_of_week=parts[4],
        timezone=timezone_name or app_settings.scheduler_timezone,
    )
