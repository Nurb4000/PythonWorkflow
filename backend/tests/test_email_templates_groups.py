"""Tests for reusable email templates and named recipient groups."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.email_templates import (
    create_email_template,
    create_recipient_group,
    delete_email_template,
    delete_recipient_group,
    get_email_template,
    get_recipient_group,
    list_email_templates,
    list_recipient_groups,
    normalize_emails,
    update_email_template,
    update_recipient_group,
)
from app.models.email_templates import EmailTemplate, RecipientGroup
from app.models.schemas import WorkflowRun
from app.models.tenancy import Tenant
from app.services.step_executors import EmailExecutor


@pytest_asyncio.fixture
async def session(db_engine):
    factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest_asyncio.fixture
async def tenant(session):
    t = Tenant(name="Acme", slug="acme-email-test", is_active=True)
    session.add(t)
    await session.flush()
    return t


@pytest_asyncio.fixture
async def admin(tenant):
    return SimpleNamespace(id=1, role="admin", username="admin", tenant_id=tenant.id)


class TestApiCrud:
    @pytest.mark.asyncio
    async def test_template_crud_and_validation(self, session, admin):
        created = await create_email_template(
            {
                "name": "Project Updated",
                "description": "Project status mail",
                "subject": "Project $input.project_title",
                "body": "Hello $input.requester_name",
            },
            current_user=admin,
            db=session,
        )
        assert created["name"] == "Project Updated"
        assert created["is_active"] is True

        listed = await list_email_templates(None, 1, 50, current_user=admin, db=session)
        assert [t["name"] for t in listed["items"]] == ["Project Updated"]

        fetched = await get_email_template(created["id"], current_user=admin, db=session)
        assert fetched["subject"] == "Project $input.project_title"

        updated = await update_email_template(
            created["id"],
            {"subject": "Updated $input.project_title", "description": "New"},
            current_user=admin,
            db=session,
        )
        assert updated["subject"] == "Updated $input.project_title"
        assert updated["description"] == "New"

        with pytest.raises(HTTPException) as exc:
            await create_email_template(
                {"name": "Project Updated", "subject": "s", "body": "b"},
                current_user=admin,
                db=session,
            )
        assert exc.value.status_code == 409

        with pytest.raises(HTTPException) as exc:
            await create_email_template(
                {"name": "", "subject": "s", "body": "b"},
                current_user=admin,
                db=session,
            )
        assert exc.value.status_code == 400

        deleted = await delete_email_template(created["id"], current_user=admin, db=session)
        assert deleted["id"] == created["id"]
        active = await list_email_templates(True, 1, 50, current_user=admin, db=session)
        assert active["items"] == []

    @pytest.mark.asyncio
    async def test_recipient_group_crud_and_email_normalization(self, session, admin):
        assert normalize_emails("a@x.com; b@x.com\nc@x.com ,") == [
            "a@x.com", "b@x.com", "c@x.com"
        ]
        created = await create_recipient_group(
            {
                "name": "Project PMO",
                "description": "PMO mailbox",
                "emails": "pmo@example.com, sponsor@example.com",
            },
            current_user=admin,
            db=session,
        )
        assert created["emails"] == ["pmo@example.com", "sponsor@example.com"]

        listed = await list_recipient_groups(None, 1, 50, current_user=admin, db=session)
        assert [g["name"] for g in listed["items"]] == ["Project PMO"]
        fetched = await get_recipient_group(created["id"], current_user=admin, db=session)
        assert fetched["emails"] == ["pmo@example.com", "sponsor@example.com"]

        updated = await update_recipient_group(
            created["id"],
            {"emails": ["ops@example.com", "pmo@example.com"]},
            current_user=admin,
            db=session,
        )
        assert updated["emails"] == ["ops@example.com", "pmo@example.com"]

        with pytest.raises(HTTPException) as exc:
            await create_recipient_group(
                {"name": "Bad", "emails": "not-an-email"},
                current_user=admin,
                db=session,
            )
        assert exc.value.status_code == 400

        with pytest.raises(HTTPException) as exc:
            await create_recipient_group(
                {"name": "Empty", "emails": ""},
                current_user=admin,
                db=session,
            )
        assert exc.value.status_code == 400

        deleted = await delete_recipient_group(created["id"], current_user=admin, db=session)
        assert deleted["id"] == created["id"]
        active = await list_recipient_groups(True, 1, 50, current_user=admin, db=session)
        assert active["items"] == []

    @pytest.mark.asyncio
    async def test_tenant_isolation(self, session, tenant, admin):
        other = Tenant(name="Globex", slug="globex-email-test", is_active=True)
        session.add(other)
        await session.flush()
        other_user = SimpleNamespace(id=2, role="admin", username="other", tenant_id=other.id)

        await create_email_template(
            {"name": "A Only", "subject": "A", "body": "A body"},
            current_user=admin,
            db=session,
        )
        b_template = await create_email_template(
            {"name": "A Only", "subject": "B", "body": "B body"},
            current_user=other_user,
            db=session,
        )

        listed = await list_email_templates(None, 1, 50, current_user=admin, db=session)
        assert [t["name"] for t in listed["items"]] == ["A Only"]
        assert listed["items"][0]["subject"] == "A"

        with pytest.raises(HTTPException) as exc:
            await get_email_template(b_template["id"], current_user=admin, db=session)
        assert exc.value.status_code == 404

        await create_recipient_group(
            {"name": "A Group", "emails": "a@example.com"},
            current_user=admin,
            db=session,
        )
        b_group = await create_recipient_group(
            {"name": "A Group", "emails": "b@example.com"},
            current_user=other_user,
            db=session,
        )
        with pytest.raises(HTTPException) as exc:
            await get_recipient_group(b_group["id"], current_user=admin, db=session)
        assert exc.value.status_code == 404


class TestEmailTemplateExecutor:
    @pytest.mark.asyncio
    async def test_template_and_recipient_groups_merge_and_interpolate(self, session, tenant):
        run = WorkflowRun(status="running", triggered_by="manual", tenant_id=tenant.id)
        session.add(run)
        await session.flush()
        template = EmailTemplate(
            tenant_id=tenant.id,
            name="Closed Template",
            subject="Closed: $input.project_title",
            body="Hello $input.requester_name, project $input.project_title closed.",
            is_active=True,
        )
        pmo = RecipientGroup(
            tenant_id=tenant.id,
            name="PMO",
            emails="pmo@example.com, requester@example.com",
            is_active=True,
        )
        cc_group = RecipientGroup(
            tenant_id=tenant.id,
            name="Sponsors",
            emails="sponsor@example.com, pmo@example.com",
            is_active=True,
        )
        bcc_group = RecipientGroup(
            tenant_id=tenant.id,
            name="Audit",
            emails="audit@example.com",
            is_active=True,
        )
        session.add_all([template, pmo, cc_group, bcc_group])
        await session.commit()

        with patch("app.services.email_service.send_email") as mock_send:
            mock_send.return_value = {
                "to": "requester@example.com, pmo@example.com",
                "cc": ["sponsor@example.com", "pmo@example.com"],
                "bcc": ["audit@example.com"],
                "subject": "Closed: Portal",
                "sent": True,
                "executed_at": "2027-01-01T00:00:00",
            }
            result = await EmailExecutor().execute(
                {
                    "_workflow_run_id": run.id,
                    "project_title": "Portal",
                    "requester_name": "Alice",
                },
                {
                    "template_name": "Closed Template",
                    "to": "requester@example.com",
                    "recipient_group_ids": [pmo.id],
                    "cc_group_names": "Sponsors",
                    "bcc_groups": "Audit",
                },
                db=session,
            )

        assert result["sent"] is True
        kwargs = mock_send.call_args.kwargs
        assert kwargs["to"] == "requester@example.com, pmo@example.com"
        assert kwargs["cc"] == ["sponsor@example.com", "pmo@example.com"]
        assert kwargs["bcc"] == ["audit@example.com"]
        assert kwargs["subject"] == "Closed: Portal"
        assert kwargs["body"] == "Hello Alice, project Portal closed."

    @pytest.mark.asyncio
    async def test_template_id_and_explicit_subject_override(self, session, tenant):
        run = WorkflowRun(status="running", triggered_by="manual", tenant_id=tenant.id)
        session.add(run)
        await session.flush()
        template = EmailTemplate(
            tenant_id=tenant.id,
            name="T",
            subject="Template subject",
            body="Template body $input.name",
            is_active=True,
        )
        session.add(template)
        await session.commit()

        with patch("app.services.email_service.send_email") as mock_send:
            mock_send.return_value = {"sent": True, "to": "a@example.com"}
            await EmailExecutor().execute(
                {"_workflow_run_id": run.id, "name": "Bob"},
                {
                    "template_id": template.id,
                    "to": "a@example.com",
                    "subject": "Explicit subject",
                },
                db=session,
            )
        kwargs = mock_send.call_args.kwargs
        assert kwargs["subject"] == "Explicit subject"
        assert kwargs["body"] == "Template body Bob"

    @pytest.mark.asyncio
    async def test_missing_template_uses_explicit_fallback_or_fails(self, session):
        with patch("app.services.email_service.send_email") as mock_send:
            mock_send.return_value = {"sent": True, "to": "a@example.com"}
            await EmailExecutor().execute(
                {},
                {
                    "template_name": "Gone",
                    "to": "a@example.com",
                    "subject": "Fallback subject",
                    "body": "Fallback body",
                },
                db=session,
            )
        assert mock_send.call_args.kwargs["subject"] == "Fallback subject"

        with pytest.raises(ValueError, match="Email template 'Gone' not found"):
            await EmailExecutor().execute(
                {},
                {"template_name": "Gone", "to": "a@example.com"},
                db=session,
            )

    @pytest.mark.asyncio
    async def test_missing_group_fails_with_clear_error(self, session):
        with pytest.raises(ValueError, match="Recipient group 'Missing' not found"):
            await EmailExecutor().execute(
                {},
                {
                    "to": "a@example.com",
                    "recipient_group_names": "Missing",
                    "subject": "S",
                    "body": "B",
                },
                db=session,
            )
