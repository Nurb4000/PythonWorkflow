"""Tests for T2.1: scheduled report exports.

Covers the whole feature surface:

* SQL building/validation (``build_report_sql``) — structural identifiers are
  allow-listed, filter values are bound (findings #25 parity with reports.py).
* Export formatting (CSV/JSON) and email-template rendering.
* The ``run_scheduled_report`` orchestrator against a REAL PostgreSQL schema:
  success path records a run row + sends email; a bad view records a failed run
  without raising; no-recipients skips email.
* The admin API endpoints called directly with a stub principal: create/upsert,
  list, update, delete, run-now, history, and validation errors (cron shape,
  required recipients, unsupported format).

No test touches the network; SMTP is faked like test_email_settings.py. All
persistence uses the fresh-schema PostgreSQL ``db_engine`` fixture.
"""
import csv
import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.core.config as config_mod
from app.api import scheduled_reports as api
from app.models.auth import User
from app.models.reports import ReportDefinition, ScheduledReport, ScheduledReportRun
from app.models.tenancy import Tenant
from app.services import email_service as email_service_mod
from app.services import scheduled_report_service as srs


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #
@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest_asyncio.fixture
async def source_table(db_engine):
    """A plain table the report can SELECT from (mirrors a SQL view)."""
    async with db_engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS sr_test_source"))
        await conn.execute(text(
            "CREATE TABLE sr_test_source (id INTEGER PRIMARY KEY, name TEXT, amount INTEGER)"
        ))
        await conn.execute(text(
            "INSERT INTO sr_test_source (id, name, amount) VALUES "
            "(1, 'alpha', 10), (2, 'beta', 20), (3, 'gamma', 30)"
        ))
    yield
    # run_scheduled_report commits cleanly at the end of a successful run, so it
    # releases its lock on sr_test_source before teardown. The test's final read
    # targets scheduled_report_run, not sr_test_source, so nothing holds a lock
    # blocking this drop. Drop directly without terminating other backends.
    async with db_engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS sr_test_source"))


@pytest_asyncio.fixture
async def admin(session):
    """A persisted admin user (ScheduledReport.created_by has a FK to users).

    Also creates its tenant so the users.tenant_id FK is satisfied.
    """
    tenant = Tenant(id=1, name="Test Tenant", slug="test-tenant", is_active=True)
    session.add(tenant)
    await session.flush()
    u = User(
        id=1, username="admin", email="admin@test.local", password_hash="x",
        role="admin", tenant_id=tenant.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
def clean_smtp(monkeypatch):
    """Isolate global SMTP config + fake the SMTP client for every test."""
    for key, value in [
        ("smtp_host", "smtp.test.local"), ("smtp_port", 587), ("smtp_username", ""),
        ("smtp_password", ""), ("smtp_from", "no-reply@test.local"), ("smtp_tls", True),
    ]:
        monkeypatch.setattr(config_mod.settings, key, value, raising=False)

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            self.ok = bool(host)

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def send_message(self, msg):
            self.sent_to = msg["To"]

        def quit(self):
            pass

    fake = FakeSMTP("mail.test", 587)
    monkeypatch.setattr(email_service_mod.smtplib, "SMTP", lambda *a, **k: fake)
    return fake


@pytest.fixture
def export_tmp(monkeypatch, tmp_path):
    """Redirect export file output into a temp dir."""
    monkeypatch.setattr(config_mod.settings, "data_dir", str(tmp_path), raising=False)
    return tmp_path


# --------------------------------------------------------------------------- #
# SQL building / validation (pure)
# --------------------------------------------------------------------------- #
class _R:
    def __init__(self, **kw):
        defaults = dict(
            view_name="sr_test_source", columns=[], filters=[], sort_by="",
            sort_order="asc", limit=100,
        )
        defaults.update(kw)
        self.__dict__.update(defaults)


def test_build_report_sql_basic():
    sql, params = srs.build_report_sql(_R())
    assert 'FROM "sr_test_source"' in sql
    assert "SELECT *" in sql
    assert 'ORDER BY "id" ASC' in sql
    assert "LIMIT 100" in sql
    assert params == {}


def test_build_report_sql_columns_and_filters_bound():
    sql, params = srs.build_report_sql(_R(
        columns=[{"field": "name", "label": "Name"}, {"field": "amount", "label": "Amt"}],
        filters=[{"field": "amount", "operator": ">", "value": 15}],
        sort_by="amount",
        sort_order="desc",
    ))
    assert '"name" as "Name"' in sql
    assert '"amount" as "Amt"' in sql
    assert '"amount" > :amount' in sql
    assert params == {"amount": 15}
    assert 'ORDER BY "amount" DESC' in sql


def test_build_report_sql_rejects_injection():
    with pytest.raises(ValueError):
        srs.build_report_sql(_R(view_name='sr_test_source; DROP TABLE x'))
    with pytest.raises(ValueError):
        srs.build_report_sql(_R(sort_by="id; DROP TABLE x"))
    with pytest.raises(ValueError):
        srs.build_report_sql(_R(filters=[{"field": "id; DROP TABLE x", "operator": "=", "value": 1}]))


def test_build_report_sql_rejects_bad_operator():
    with pytest.raises(ValueError):
        srs.build_report_sql(_R(filters=[{"field": "amount", "operator": "BOGUS", "value": 1}]))


# --------------------------------------------------------------------------- #
# Export + template helpers (pure)
# --------------------------------------------------------------------------- #
def test_export_csv():
    rows = [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
    content, suffix = srs.export_content(rows, "csv")
    assert suffix == "csv"
    text = content.decode()
    reader = list(csv.reader(io.StringIO(text)))
    assert reader[0] == ["a", "b"]
    assert reader[1] == ["1", "x"]


def test_export_json():
    rows = [{"a": 1}]
    content, suffix = srs.export_content(rows, "json")
    assert suffix == "json"
    assert json.loads(content.decode()) == [{"a": 1}]


def test_export_excel_falls_back_to_csv():
    content, suffix = srs.export_content([{"a": 1}], "excel")
    assert suffix == "csv"
    assert content.startswith(b"a\n")


def test_export_empty_rows():
    content, suffix = srs.export_content([], "csv")
    assert content == b""
    assert suffix == "csv"


def test_render_template_and_recipients():
    ctx = {"report_name": "R", "date": "2026-01-01", "record_count": 3}
    rendered = srs.render_template("{report_name} - {date} ({record_count})", ctx)
    assert rendered == "R - 2026-01-01 (3)"
    assert srs._parse_recipients("a@b.c, c@d.com ") == ["a@b.c", "c@d.com"]
    assert srs._parse_recipients("") == []


def test_resolve_cron_trigger_valid_and_invalid():
    trigger = srs.resolve_cron_trigger("0 9 * * 1", "UTC")
    assert trigger is not None
    with pytest.raises(ValueError):
        srs.resolve_cron_trigger("bad cron", "UTC")


# --------------------------------------------------------------------------- #
# Orchestrator against real PostgreSQL
# --------------------------------------------------------------------------- #
async def _make_report(session, view_name="sr_test_source", tenant_id=None):
    report = ReportDefinition(
        tenant_id=tenant_id,
        name="Source Report", view_name=view_name, columns=[
            {"field": "id", "label": "ID"}, {"field": "name", "label": "Name"},
        ], sort_by="id", sort_order="asc", limit=100,
    )
    session.add(report)
    await session.flush()
    return report


async def _make_schedule(session, report, **kw):
    defaults = dict(
        tenant_id=report.tenant_id,
        cron_expression="0 9 * * 1", format="csv",
        recipients="dest@example.com", subject_template="{report_name} - {date}",
        body_template="", include_attachment=True, enabled=True,
    )
    defaults.update(kw)
    sched = ScheduledReport(report_definition_id=report.id, **defaults)
    session.add(sched)
    await session.flush()
    return sched


@pytest.mark.asyncio
async def test_run_scheduled_report_success_sends_email(
    session, source_table, clean_smtp, export_tmp, monkeypatch
):
    report = await _make_report(session)
    sched = await _make_schedule(session, report)

    run = await srs.run_scheduled_report(session, sched, triggered_by="manual")

    assert run.status == "success"
    assert run.rows_exported == 3
    assert run.email_sent is True
    assert clean_smtp.sent_to == "dest@example.com"
    assert run.output_path and run.output_path.endswith(".csv")
    assert sched.last_status == "success"
    assert sched.last_run_at is not None

    # A history row was persisted.
    rows = (await session.execute(
        select(ScheduledReportRun).where(ScheduledReportRun.scheduled_report_id == sched.id)
    )).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "success"


@pytest.mark.asyncio
async def test_run_scheduled_report_no_recipients_skips_email(
    session, source_table, clean_smtp, export_tmp
):
    report = await _make_report(session)
    sched = await _make_schedule(session, report, recipients="")
    run = await srs.run_scheduled_report(session, sched)
    assert run.status == "success"
    assert run.rows_exported == 3
    assert run.email_sent is False


@pytest.mark.asyncio
async def test_run_scheduled_report_records_failure_on_bad_view(
    session, source_table, clean_smtp, export_tmp
):
    report = await _make_report(session, view_name="sr_does_not_exist")
    sched = await _make_schedule(session, report)
    # Must NOT raise; failure is captured on the run row.
    run = await srs.run_scheduled_report(session, sched)
    assert run.status == "failed"
    assert run.rows_exported == 0
    assert run.error and "does_not_exist" in run.error
    assert sched.last_status == "failed"


@pytest.mark.asyncio
async def test_run_scheduled_report_json_format(
    session, source_table, clean_smtp, export_tmp
):
    report = await _make_report(session)
    sched = await _make_schedule(session, report, format="json")
    run = await srs.run_scheduled_report(session, sched)
    assert run.status == "success"
    assert run.output_path.endswith(".json")
    with open(run.output_path) as fh:
        assert json.load(fh) == [
            {"ID": 1, "Name": "alpha"},
            {"ID": 2, "Name": "beta"},
            {"ID": 3, "Name": "gamma"},
        ]


# --------------------------------------------------------------------------- #
# API endpoints (called directly with a stub principal)
# --------------------------------------------------------------------------- #
async def _seed_report(session, **kw):
    kw.setdefault("tenant_id", 1)
    report = ReportDefinition(name="R", view_name="sr_test_source", **kw)
    session.add(report)
    await session.flush()
    return report


@pytest.mark.asyncio
async def test_api_create_then_list(session, admin):
    report = await _seed_report(session)
    resp = await api.create_schedule(
        report.id,
        data=dict(cron_expression="0 9 * * 1", recipients="a@b.c", format="csv"),
        db=session, current_user=admin,
    )
    assert resp["message"] == "Scheduled report created"
    sched_id = resp["schedule"]["id"]

    listed = await api.list_scheduled_reports(db=session, current_user=admin)
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == sched_id
    assert listed["items"][0]["report_name"] == "R"


@pytest.mark.asyncio
async def test_api_create_is_upsert(session, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    resp = await api.create_schedule(report.id, dict(cron_expression="30 8 * * *", recipients="c@d.com"),
                                      db=session, current_user=admin)
    assert resp["message"] == "Scheduled report updated"
    listed = await api.list_scheduled_reports(db=session, current_user=admin)
    assert listed["total"] == 1
    assert listed["items"][0]["cron_expression"] == "30 8 * * *"
    assert listed["items"][0]["recipients"] == "c@d.com"


@pytest.mark.asyncio
async def test_api_create_requires_recipients(session, admin):
    report = await _seed_report(session)
    with pytest.raises(HTTPException) as exc:
        await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients=""),
                                  db=session, current_user=admin)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_api_create_requires_valid_cron(session, admin):
    report = await _seed_report(session)
    with pytest.raises(HTTPException) as exc:
        await api.create_schedule(report.id, dict(cron_expression="bad", recipients="a@b.c"),
                                  db=session, current_user=admin)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_api_create_unknown_report(session, admin):
    with pytest.raises(HTTPException) as exc:
        await api.create_schedule(9999, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                                  db=session, current_user=admin)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_api_update(session, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    resp = await api.update_schedule(
        report.id, dict(recipients="new@b.c", include_attachment=False),
        db=session, current_user=admin,
    )
    assert resp["schedule"]["recipients"] == "new@b.c"
    assert resp["schedule"]["include_attachment"] is False


@pytest.mark.asyncio
async def test_api_update_unknown(session, admin):
    """Updating a report that has no schedule returns 404."""
    report = await _seed_report(session)
    with pytest.raises(HTTPException) as exc:
        await api.update_schedule(report.id, dict(recipients="x@y.z"),
                                  db=session, current_user=admin)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_api_delete_unknown(session, admin):
    with pytest.raises(HTTPException) as exc:
        await api.delete_schedule(9999, db=session, current_user=admin)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_api_update_bad_cron(session, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    with pytest.raises(HTTPException) as exc:
        await api.update_schedule(report.id, dict(cron_expression="not five fields"),
                                  db=session, current_user=admin)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_api_update_empty_recipients_rejected(session, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    with pytest.raises(HTTPException) as exc:
        await api.update_schedule(report.id, dict(recipients="   "),
                                  db=session, current_user=admin)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_api_delete(session, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    resp = await api.delete_schedule(report.id, db=session, current_user=admin)
    assert resp["message"] == "Scheduled report deleted"
    listed = await api.list_scheduled_reports(db=session, current_user=admin)
    assert listed["total"] == 0


@pytest.mark.asyncio
async def test_api_run_now(session, source_table, clean_smtp, export_tmp, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    resp = await api.run_now(report.id, db=session, current_user=admin)
    assert resp["run"]["status"] == "success"
    assert resp["run"]["triggered_by"] == "manual"
    assert resp["run"]["rows_exported"] == 3


@pytest.mark.asyncio
async def test_api_history(session, source_table, clean_smtp, export_tmp, admin):
    report = await _seed_report(session)
    await api.create_schedule(report.id, dict(cron_expression="0 9 * * 1", recipients="a@b.c"),
                              db=session, current_user=admin)
    await api.run_now(report.id, db=session, current_user=admin)
    hist = await api.run_history(report.id, db=session, current_user=admin)
    assert hist["total"] == 1
    assert hist["items"][0]["status"] == "success"


@pytest.mark.asyncio
async def test_api_run_now_unknown(session, admin):
    with pytest.raises(HTTPException) as exc:
        await api.run_now(9999, db=session, current_user=admin)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_api_history_unknown(session, admin):
    with pytest.raises(HTTPException) as exc:
        await api.run_history(9999, db=session, current_user=admin)
    assert exc.value.status_code == 404
