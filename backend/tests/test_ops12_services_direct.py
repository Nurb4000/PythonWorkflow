"""Ops #12: direct tests for previously untested services and API modules.

Covers:
- where_used_service + api/where_used.py (field reference scan, tenant scope)
- field_library_service (field ref resolution and schema expansion)
- field_library_migration (inline-field candidate scans and migration plan)
- promotion_service (environment promotion pre-flight checks, tenant scope)
- workflow_version_service (snapshot, list, get, restore)
- api/bulk_operations.py (bulk changes stay inside the caller's tenant)
"""
import os
import tempfile
from types import SimpleNamespace

import app.models  # noqa: F401 -- register all models
import pytest
import pytest_asyncio
from app.api import bulk_operations as bulk_api
from app.api import forms as forms_api
from app.api import where_used as where_used_api
from app.core.database import Base
from app.models.auth import User
from app.models.cmdb import CIType
from app.models.field_library import FieldDefinition
from app.models.forms import Form
from app.models.schemas import Workflow, WorkflowStep
from app.models.tenancy import Tenant
from app.services.field_library_migration import field_library_migration_service
from app.services.field_library_service import (
    get_field_definitions_map,
    resolve_field_ref,
    resolve_schema_refs,
)
from app.services.form_service import form_service
from app.services.promotion_service import promotion_service
from app.services.where_used_service import where_used_service
from app.services.workflow_version_service import (
    build_snapshot,
    get_version,
    list_versions,
    restore_version,
    snapshot_workflow,
)
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


async def _reload(s, *objs):
    return [await s.get(type(obj), obj.id) for obj in objs]


@pytest_asyncio.fixture()
async def ctx():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path}", poolclass=StaticPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as s:
            acme = Tenant(name="Acme", slug="acme", is_active=True)
            globex = Tenant(name="Globex", slug="globex", is_active=True)
            s.add_all([acme, globex])
            await s.commit()
            await s.refresh(acme)
            await s.refresh(globex)

            acme_admin = User(
                username="acme-admin", email="admin@acme.test", password_hash="x",
                role="admin", is_active=True, is_verified=True, tenant_id=acme.id,
            )
            globex_admin = User(
                username="globex-admin", email="admin@globex.test", password_hash="x",
                role="admin", is_active=True, is_verified=True, tenant_id=globex.id,
            )
            acme_dev = User(
                username="acme-dev", email="dev@acme.test", password_hash="x",
                role="developer", is_active=True, is_verified=True, tenant_id=acme.id,
            )
            s.add_all([acme_admin, globex_admin, acme_dev])
            await s.commit()
            for user in (acme_admin, globex_admin, acme_dev):
                await s.refresh(user)

            acme_field = FieldDefinition(
                tenant_id=acme.id, key="cost_center", label="Cost Center",
                description="Acme cost center", field_type="select",
                options=[{"value": "a", "label": "A"}],
                validation_rules={"required": True}, help_text="Pick one",
                is_active=True, is_deprecated=False, owner_user_id=acme_admin.id,
            )
            globex_field = FieldDefinition(
                tenant_id=globex.id, key="globex_field", label="Globex Field",
                field_type="string", is_active=True, is_deprecated=False,
                owner_user_id=globex_admin.id,
            )
            deprecated_field = FieldDefinition(
                tenant_id=acme.id, key="old_field", label="Old Field",
                field_type="string", is_active=True, is_deprecated=True,
            )
            s.add_all([acme_field, globex_field, deprecated_field])
            await s.commit()
            for field in (acme_field, globex_field, deprecated_field):
                await s.refresh(field)

            acme_form1 = Form(
                tenant_id=acme.id, name="Acme Form 1",
                schema_json={"properties": {
                    "cost_center": {"type": "string", "field_def_id": acme_field.id},
                    "shared": {"type": "string"},
                }},
                is_active=True, created_by=acme_admin.id,
            )
            acme_form2 = Form(
                tenant_id=acme.id, name="   ",
                schema_json={"properties": {"shared": {"type": "string"}}},
                is_active=True, created_by=acme_admin.id,
            )
            globex_form = Form(
                tenant_id=globex.id, name="Globex Form",
                schema_json={"properties": {
                    "cost_center": {"type": "string", "field_def_id": acme_field.id},
                    "shared": {"type": "string"},
                }},
                is_active=True, created_by=globex_admin.id,
            )
            s.add_all([acme_form1, acme_form2, globex_form])
            await s.commit()
            for form in (acme_form1, acme_form2, globex_form):
                await s.refresh(form)

            acme_type1 = CIType(
                tenant_id=acme.id, name="Acme Server", key="acme_server",
                field_schema=[
                    {"field_def_id": acme_field.id, "key": "cost_center"},
                    {"key": "rack", "type": "string"},
                ],
                is_active=True,
            )
            acme_type2 = CIType(
                tenant_id=acme.id, name="Acme Switch", key="acme_switch",
                field_schema=[{"key": "rack", "type": "string"}],
                is_active=True,
            )
            globex_type = CIType(
                tenant_id=globex.id, name="Globex Server", key="globex_server",
                field_schema=[
                    {"field_def_id": acme_field.id, "key": "cost_center"},
                    {"key": "rack", "type": "string"},
                ],
                is_active=True,
            )
            s.add_all([acme_type1, acme_type2, globex_type])
            await s.commit()
            for ci_type in (acme_type1, acme_type2, globex_type):
                await s.refresh(ci_type)

            acme_wf = Workflow(
                tenant_id=acme.id, name="Promo Flow", description="Acme promo",
                config={"mode": "fast"}, tags=["ops"], version=1,
                environment="test", owner_user_id=acme_admin.id,
                created_by=acme_admin.id, is_active=True,
            )
            globex_wf = Workflow(
                tenant_id=globex.id, name="Promo Flow", description="Globex promo",
                config={}, tags=["ops"], version=1, environment="test",
                owner_user_id=globex_admin.id, created_by=globex_admin.id,
                is_active=True,
            )
            acme_dup1 = Workflow(
                tenant_id=acme.id, name="Dup Flow", tags=["ops"], version=1,
                environment="test", owner_user_id=acme_admin.id, created_by=acme_admin.id,
                is_active=True,
            )
            acme_dup2 = Workflow(
                tenant_id=acme.id, name="dup flow", tags=["ops"], version=1,
                environment="test", owner_user_id=acme_admin.id, created_by=acme_admin.id,
                is_active=True,
            )
            acme_badform_wf = Workflow(
                tenant_id=acme.id, name="Bad Form Flow", tags=["ops"], version=1,
                environment="test", entry_form_id=globex_form.id,
                owner_user_id=acme_admin.id, created_by=acme_admin.id, is_active=True,
            )
            acme_goodform_wf = Workflow(
                tenant_id=acme.id, name="Good Form Flow", tags=["ops"], version=1,
                environment="test", entry_form_id=acme_form1.id,
                owner_user_id=acme_admin.id, created_by=acme_admin.id, is_active=True,
            )
            acme_notags_wf = Workflow(
                tenant_id=acme.id, name="No Tags Flow", tags=[], version=1,
                environment="test", owner_user_id=acme_admin.id, created_by=acme_admin.id,
                is_active=True,
            )
            s.add_all([
                acme_wf, globex_wf, acme_dup1, acme_dup2,
                acme_badform_wf, acme_goodform_wf, acme_notags_wf,
            ])
            await s.commit()
            for wf in (acme_wf, globex_wf, acme_dup1, acme_dup2,
                       acme_badform_wf, acme_goodform_wf, acme_notags_wf):
                await s.refresh(wf)

            step = WorkflowStep(
                tenant_id=acme.id, workflow_id=acme_wf.id, step_type="delay",
                title="V1 Step", description="first step",
                definition={"seconds": 1}, position=0,
                condition_expr="", is_enabled=True, max_retries=0,
                retry_delay_seconds=0, failure_hook_url="",
            )
            s.add(step)
            await s.commit()

            yield SimpleNamespace(
                session_factory=factory,
                acme=acme, globex=globex,
                acme_admin=acme_admin, globex_admin=globex_admin, acme_dev=acme_dev,
                acme_field=acme_field, globex_field=globex_field,
                deprecated_field=deprecated_field,
                acme_form1=acme_form1, acme_form2=acme_form2, globex_form=globex_form,
                acme_type1=acme_type1, acme_type2=acme_type2, globex_type=globex_type,
                acme_wf=acme_wf, globex_wf=globex_wf,
                acme_dup1=acme_dup1, acme_dup2=acme_dup2,
                acme_badform_wf=acme_badform_wf, acme_goodform_wf=acme_goodform_wf,
                acme_notags_wf=acme_notags_wf,
            )
    finally:
        await engine.dispose()
        try:
            os.remove(path)
        except OSError:
            pass


@pytest.mark.asyncio
async def test_where_used_service_scans_forms_and_ci_types_by_tenant(ctx):
    async with ctx.session_factory() as s:
        key = str(ctx.acme_field.id)

        acme_forms = await where_used_service.find_form_references(
            s, key, tenant_id=ctx.acme.id
        )
        assert [r["name"] for r in acme_forms] == ["Acme Form 1"]
        assert acme_forms[0]["type"] == "form"
        assert acme_forms[0]["field_name"] == "cost_center"
        assert acme_forms[0]["reference_type"] == "field_def_id"

        all_forms = await where_used_service.find_form_references(s, key)
        assert sorted(r["name"] for r in all_forms) == ["Acme Form 1", "Globex Form"]

        acme_cis = await where_used_service.find_ci_type_references(
            s, key, tenant_id=ctx.acme.id
        )
        assert [r["name"] for r in acme_cis] == ["Acme Server"]

        all_refs = await where_used_service.find_all_references(
            s, ctx.acme_field.id, tenant_id=ctx.acme.id
        )
        assert all_refs["field_id"] == ctx.acme_field.id
        assert len(all_refs["forms"]) == 1
        assert len(all_refs["ci_types"]) == 1
        assert all_refs["total_references"] == 2

        # Key-based reference without field_def_id is not reported by the scan.
        assert await where_used_service.find_form_references(s, "cost_center") == []


@pytest.mark.asyncio
async def test_where_used_api_routes_scope_to_caller_tenant(ctx):
    async with ctx.session_factory() as s:
        result = await where_used_api.get_field_where_used(
            field_id=ctx.acme_field.id, current_user=ctx.acme_admin, db=s
        )
        assert [f["name"] for f in result["forms"]] == ["Acme Form 1"]
        assert [c["name"] for c in result["ci_types"]] == ["Acme Server"]

        with pytest.raises(HTTPException) as exc:
            await where_used_api.get_field_where_used(
                field_id=ctx.acme_field.id, current_user=ctx.globex_admin, db=s
            )
        assert exc.value.status_code == 404

        key = str(ctx.acme_field.id)
        forms_for_acme = await where_used_api.get_form_references(
            field_key=key, current_user=ctx.acme_admin, db=s
        )
        assert [r["name"] for r in forms_for_acme["references"]] == ["Acme Form 1"]
        forms_for_globex = await where_used_api.get_form_references(
            field_key=key, current_user=ctx.globex_admin, db=s
        )
        assert [r["name"] for r in forms_for_globex["references"]] == ["Globex Form"]

        cis = await where_used_api.get_ci_type_references(
            field_key=key, current_user=ctx.globex_admin, db=s
        )
        assert [r["name"] for r in cis["references"]] == ["Globex Server"]


@pytest.mark.asyncio
async def test_field_library_service_resolves_and_expands_fields(ctx):
    async with ctx.session_factory() as s:
        resolved = await resolve_field_ref(s, "field:cost_center", tenant_id=ctx.acme.id)
        assert resolved["key"] == "cost_center"
        assert resolved["label"] == "Cost Center"
        assert resolved["type"] == "select"
        assert resolved["options"] == [{"value": "a", "label": "A"}]
        assert resolved["validation"] == {"required": True}
        assert resolved["help_text"] == "Pick one"
        assert resolved["description"] == "Acme cost center"

        assert await resolve_field_ref(s, "field:cost_center", tenant_id=ctx.globex.id) is None
        assert await resolve_field_ref(s, "field:old_field", tenant_id=ctx.acme.id) is None
        assert await resolve_field_ref(s, "other:cost_center") is None
        assert await resolve_field_ref(s, "field:missing") is None

        field_map = await get_field_definitions_map(
            s, ["cost_center", "globex_field", "old_field"], tenant_id=ctx.acme.id
        )
        assert set(field_map) == {"cost_center"}
        assert "id" not in field_map["cost_center"]
        assert await get_field_definitions_map(s, []) == {}

        schema = {
            "type": "object",
            "properties": {
                "cc": {"$ref": "field:cost_center"},
                "list": [{"$ref": "field:cost_center"}],
                "unknown": {"$ref": "field:missing"},
            },
        }
        expanded = resolve_schema_refs(schema, field_map)
        assert expanded["properties"]["cc"]["label"] == "Cost Center"
        assert "id" not in expanded["properties"]["cc"]
        assert expanded["properties"]["list"][0]["key"] == "cost_center"
        assert expanded["properties"]["unknown"] == {"$ref": "field:missing"}


@pytest.mark.asyncio
async def test_field_library_migration_scans_candidates_by_tenant(ctx):
    async with ctx.session_factory() as s:
        acme_forms = await field_library_migration_service.scan_forms(
            s, min_uses=2, tenant_id=ctx.acme.id
        )
        # "shared" is in two Acme forms; the Globex form must not count.
        assert len(acme_forms) == 1
        assert acme_forms[0]["field_name"] == "shared"
        assert acme_forms[0]["type"] == "string"
        assert acme_forms[0]["count"] == 2
        assert {f["form_name"] for f in acme_forms[0]["forms"]} == {
            "Acme Form 1", "   "
        }
        # Library references (field_def_id) are skipped.
        assert all(f["field_name"] != "cost_center" for f in acme_forms)

        all_forms = await field_library_migration_service.scan_forms(s, min_uses=2)
        assert all_forms[0]["count"] == 3

        acme_cis = await field_library_migration_service.scan_ci_types(
            s, min_uses=2, tenant_id=ctx.acme.id
        )
        assert len(acme_cis) == 1
        assert acme_cis[0]["field_key"] == "rack"
        assert acme_cis[0]["count"] == 2
        assert {c["ci_type_name"] for c in acme_cis[0]["ci_types"]} == {
            "Acme Server", "Acme Switch"
        }

        plan = await field_library_migration_service.generate_migration_plan(
            s, acme_forms, acme_cis
        )
        assert plan["forms"]["candidates"] == acme_forms
        assert plan["ci_types"]["candidates"] == acme_cis
        assert plan["summary"]["total_candidates"] == 2


@pytest.mark.asyncio
async def test_promotion_service_preflight_and_tenant_scope(ctx):
    async with ctx.session_factory() as s:
        (ctx.acme_wf, ctx.globex_wf, ctx.acme_dup1, ctx.acme_badform_wf,
         ctx.acme_goodform_wf, ctx.acme_notags_wf, ctx.acme_form1,
         ctx.globex_form, ctx.acme_form2) = await _reload(
            s, ctx.acme_wf, ctx.globex_wf, ctx.acme_dup1, ctx.acme_badform_wf,
            ctx.acme_goodform_wf, ctx.acme_notags_wf, ctx.acme_form1,
            ctx.globex_form, ctx.acme_form2,
        )
        # Same workflow name in another tenant must not block promotion.
        ok = await promotion_service.promote_workflow(
            s, ctx.acme_wf.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert ok["success"] is True
        assert ok["environment"] == "production"
        await s.refresh(ctx.acme_wf)
        assert ctx.acme_wf.environment == "production"
        assert ctx.acme_wf.is_published is True

        # Cross-tenant promotion is rejected as not found.
        denied = await promotion_service.promote_workflow(
            s, ctx.globex_wf.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert denied == {"success": False, "error": "Workflow not found"}
        await s.refresh(ctx.globex_wf)
        assert ctx.globex_wf.environment == "test"

        # Duplicate name in the same tenant blocks promotion.
        dup = await promotion_service.promote_workflow(
            s, ctx.acme_dup1.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert dup["success"] is False
        assert any("already exists" in issue for issue in dup["issues"])

        # Entry form must be in the same tenant.
        bad_form = await promotion_service.promote_workflow(
            s, ctx.acme_badform_wf.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert bad_form["success"] is False
        assert any("Entry form" in issue for issue in bad_form["issues"])

        good_form = await promotion_service.promote_workflow(
            s, ctx.acme_goodform_wf.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert good_form["success"] is True

        # Missing tags are reported as an issue.
        no_tags = await promotion_service.promote_workflow(
            s, ctx.acme_notags_wf.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert no_tags["success"] is False
        assert any("no tags" in issue for issue in no_tags["issues"])

        # Form promotion: own tenant succeeds, cross-tenant is not found.
        form_ok = await promotion_service.promote_form(
            s, ctx.acme_form1.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert form_ok["success"] is True
        await s.refresh(ctx.acme_form1)
        assert ctx.acme_form1.is_published is True

        form_denied = await promotion_service.promote_form(
            s, ctx.globex_form.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert form_denied == {"success": False, "error": "Form not found"}

        blank_form = await promotion_service.promote_form(
            s, ctx.acme_form2.id, "production", ctx.acme_admin.id, tenant_id=ctx.acme.id
        )
        assert blank_form["success"] is False
        assert "Form has no name" in blank_form["issues"]


@pytest.mark.asyncio
async def test_workflow_version_service_snapshot_list_and_restore(ctx):
    async with ctx.session_factory() as s:
        wf = await s.get(Workflow, ctx.acme_wf.id)
        await s.refresh(wf, attribute_names=["steps"])
        snap = build_snapshot(wf, wf.steps)
        assert snap["name"] == "Promo Flow"
        assert snap["config"] == {"mode": "fast"}
        assert snap["tags"] == ["ops"]
        assert snap["steps"][0]["title"] == "V1 Step"
        assert snap["steps"][0]["definition"] == {"seconds": 1}

        v1 = await snapshot_workflow(
            s, wf, version_number=1, label="Initial", created_by=ctx.acme_admin.id
        )
        await s.commit()
        await s.refresh(v1)
        assert v1.workflow_id == wf.id
        assert v1.snapshot["name"] == "Promo Flow"

        versions = await list_versions(s, wf.id)
        assert [v["version_number"] for v in versions] == [1]
        assert versions[0]["step_count"] == 1
        assert versions[0]["label"] == "Initial"
        assert await get_version(s, v1.id) is not None
        assert await get_version(s, 99999) is None

        # Change the live workflow and capture version 2.
        wf.name = "Changed Flow"
        wf.description = "changed"
        wf.config = {"mode": "slow"}
        wf.tags = []
        wf.version = 2
        old_steps = (await s.execute(
            __import__("sqlalchemy").select(WorkflowStep).where(
                WorkflowStep.workflow_id == wf.id
            )
        )).scalars().all()
        for step in old_steps:
            await s.delete(step)
        s.add(WorkflowStep(
            tenant_id=wf.tenant_id, workflow_id=wf.id, step_type="delay",
            title="V2 Step", definition={"seconds": 9}, position=0,
        ))
        await s.commit()
        v2 = await snapshot_workflow(s, wf, version_number=2, label="Second")
        await s.commit()
        await s.refresh(v2)
        versions = await list_versions(s, wf.id)
        assert [v["version_number"] for v in versions] == [2, 1]

        # Restore version 1: fields, steps and a new snapshot version.
        restored = await restore_version(
            s, wf.id, v1.id, created_by=ctx.acme_admin.id
        )
        assert restored is not None
        assert restored.name == "Promo Flow"
        assert restored.description == "Acme promo"
        assert restored.config == {"mode": "fast"}
        assert restored.tags == ["ops"]
        assert restored.version == 3
        assert [st.title for st in restored.steps] == ["V1 Step"]
        assert restored.steps[0].tenant_id == ctx.acme.id
        versions = await list_versions(s, wf.id)
        assert versions[0]["version_number"] == 3
        assert versions[0]["label"] == "Restored from v1"

        # A version from another workflow cannot be restored.
        assert await restore_version(s, ctx.globex_wf.id, v1.id) is None
        assert await restore_version(s, wf.id, 99999) is None


@pytest.mark.asyncio
async def test_bulk_operations_scope_updates_to_caller_tenant(ctx):
    async with ctx.session_factory() as s:
        (ctx.acme_wf, ctx.globex_wf, ctx.acme_form1, ctx.globex_form,
         ctx.acme_type1, ctx.globex_type) = await _reload(
            s, ctx.acme_wf, ctx.globex_wf, ctx.acme_form1, ctx.globex_form,
            ctx.acme_type1, ctx.globex_type,
        )
        # Workflows: deprecate, reactivate, reassign owner.
        await bulk_api.bulk_deprecate_workflows(
            workflow_ids=[ctx.acme_wf.id, ctx.globex_wf.id],
            suggested_replacement_id=ctx.acme_dup1.id,
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_wf)
        await s.refresh(ctx.globex_wf)
        assert ctx.acme_wf.is_deprecated is True
        assert ctx.acme_wf.deprecated_by_id == ctx.acme_admin.id
        assert ctx.acme_wf.suggested_replacement_id == ctx.acme_dup1.id
        assert ctx.globex_wf.is_deprecated is False
        assert ctx.globex_wf.deprecated_by_id is None

        # Make both deprecated, then reactivate through Acme only.
        ctx.globex_wf.is_deprecated = True
        await s.commit()
        await bulk_api.bulk_reactivate_workflows(
            workflow_ids=[ctx.acme_wf.id, ctx.globex_wf.id],
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_wf)
        await s.refresh(ctx.globex_wf)
        assert ctx.acme_wf.is_deprecated is False
        assert ctx.globex_wf.is_deprecated is True

        await bulk_api.bulk_reassign_owner(
            workflow_ids=[ctx.acme_wf.id, ctx.globex_wf.id],
            new_owner_id=ctx.acme_dev.id,
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_wf)
        await s.refresh(ctx.globex_wf)
        assert ctx.acme_wf.owner_user_id == ctx.acme_dev.id
        assert ctx.globex_wf.owner_user_id == ctx.globex_admin.id

        # Forms: deprecate and reactivate.
        await bulk_api.bulk_deprecate_forms(
            form_ids=[ctx.acme_form1.id, ctx.globex_form.id],
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_form1)
        await s.refresh(ctx.globex_form)
        assert ctx.acme_form1.is_deprecated is True
        assert ctx.globex_form.is_deprecated is False

        ctx.globex_form.is_deprecated = True
        await s.commit()
        await bulk_api.bulk_reactivate_forms(
            form_ids=[ctx.acme_form1.id, ctx.globex_form.id],
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_form1)
        await s.refresh(ctx.globex_form)
        assert ctx.acme_form1.is_deprecated is False
        assert ctx.globex_form.is_deprecated is True

        # CI types: deactivate and reactivate.
        await bulk_api.bulk_deprecate_ci_types(
            ci_type_ids=[ctx.acme_type1.id, ctx.globex_type.id],
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_type1)
        await s.refresh(ctx.globex_type)
        assert ctx.acme_type1.is_active is False
        assert ctx.globex_type.is_active is True

        ctx.globex_type.is_active = False
        await s.commit()
        await bulk_api.bulk_reactivate_ci_types(
            ci_type_ids=[ctx.acme_type1.id, ctx.globex_type.id],
            current_user=ctx.acme_admin,
            db=s,
        )
        await s.refresh(ctx.acme_type1)
        await s.refresh(ctx.globex_type)
        assert ctx.acme_type1.is_active is True
        assert ctx.globex_type.is_active is False


@pytest.mark.asyncio
async def test_form_submit_resolves_field_refs_with_caller_tenant(ctx):
    """Caller path: form submission uses the caller's tenant for $ref lookup."""
    async with ctx.session_factory() as s:
        form = Form(
            tenant_id=ctx.globex.id, name="Ref Form",
            schema_json={
                "type": "object",
                "properties": {"cost_center": {"$ref": "field:cost_center"}},
                "required": [],
            },
            is_active=True, is_published=True, created_by=ctx.globex_admin.id,
        )
        s.add(form)
        await s.commit()
        await s.refresh(form)

        # Globex caller: Acme's cost_center (type select) is not visible, so
        # the $ref stays unresolved and an integer value passes validation.
        ok = await forms_api.submit_form(
            form_id=form.id, data={"cost_center": 123},
            current_user=ctx.globex_admin, db=s,
        )
        assert ok["form_id"] == form.id
        assert ok["status"] == "submitted"

        # Service fallback: no tenant_id -> use the form's tenant (Globex).
        submission = await form_service.submit_form(
            s, form.id, {"cost_center": 456}, user_id=ctx.globex_admin.id
        )
        assert submission.id is not None

        # Acme caller: the field resolves to type select, so an integer value
        # is rejected by the resolved schema.
        with pytest.raises(HTTPException) as exc:
            await forms_api.submit_form(
                form_id=form.id, data={"cost_center": 123},
                current_user=ctx.acme_admin, db=s,
            )
        assert exc.value.status_code == 400
        assert "must be a string" in exc.value.detail
