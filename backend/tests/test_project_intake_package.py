"""Regression tests for the production-ready non-ITSM project intake package.

The package doubles as an importable marketplace demo and a learning
reference, so these tests protect its user-facing contract:

- offline lint is clean (parsing, references, route targets, schema shape);
- every form field uses a supported type and consistent schema;
- every step, form, group and route target resolves;
- condition expressions are valid and match declared select values;
- email placeholders refer to fields that exist in the workflow's forms;
- the marketplace metadata, demo groups and import remapping stay aligned.
"""
import os
import re
import tempfile
from pathlib import Path

import pytest

from app.cli import lint_package
from app.main import DEMO_METADATA
from app.services.demo_data_service import GROUPS
from app.services.form_service import VALID_FIELD_TYPES
from app.services.safe_eval import safe_eval
from app.services.workflow_import_service import ImportResult, WorkflowImportService

FILENAME = "project-intake-management.xml"
PACKAGE_DIR = Path(__file__).resolve().parents[1] / "app" / "data" / "demo-workflows"
ROUTE_RE = re.compile(r"^data\['([^']+)'\] == '([^']*)'$")
PLACEHOLDER_RE = re.compile(r"\$input\.([A-Za-z_][A-Za-z0-9_]*)")


def _load():
    content = (PACKAGE_DIR / FILENAME).read_text(encoding="utf-8")
    result = ImportResult()
    data = WorkflowImportService().parse_package(content, FILENAME, result)
    assert not result.errors, f"{FILENAME}: {result.errors}"
    assert data, f"{FILENAME}: parser returned no package data"
    return content, data


def _steps_by_ref(data):
    return {step["refId"]: step for step in data["steps"]}


def test_project_package_is_registered_and_lints_clean():
    content, data = _load()
    report = lint_package(content, FILENAME)

    assert report["ok"] is True, f"{FILENAME}: {report['errors']}"
    assert report["errors"] == [], f"{FILENAME}: {report['errors']}"
    assert report["warnings"] == [], f"{FILENAME}: {report['warnings']}"
    assert report["steps"] == len(data["steps"]) >= 15
    assert report["forms"] == len(data["forms"]) >= 6
    assert report["groups"] == len(data["groups"]) >= 5

    metadata = DEMO_METADATA[FILENAME]
    assert metadata["name"] == data["workflow"]["name"]
    assert metadata["category"] == "Business Operations"
    assert {"project", "intake", "reference"}.issubset(set(metadata["tags"]))
    assert metadata["description"].strip()


def test_project_forms_use_valid_schema():
    _, data = _load()
    form_ids = [form["refId"] for form in data["forms"]]
    assert len(form_ids) == len(set(form_ids)), "form refIds must be unique"

    for form in data["forms"]:
        assert form["name"].strip(), form["refId"]
        assert form["description"].strip(), form["refId"]
        schema = form["schema"]
        assert schema.get("type") == "object"
        assert schema.get("columns") == 2
        properties = schema.get("properties")
        assert isinstance(properties, dict) and properties
        required = schema.get("required", [])
        assert isinstance(required, list)

        for field_name, field_def in properties.items():
            assert field_def.get("name") == field_name, (form["refId"], field_name)
            assert field_def.get("type") in VALID_FIELD_TYPES, (
                f"{form['refId']}.{field_name} has invalid type {field_def.get('type')!r}"
            )
            assert field_def.get("type") != "datetime", "use date-time, not datetime"
            assert str(field_def.get("title", "")).strip(), (form["refId"], field_name)
            if field_def["type"] != "info":
                assert field_def.get("column") in (0, 1)
            if field_def["type"] == "select":
                options = field_def.get("options")
                assert isinstance(options, list) and options, (form["refId"], field_name)
                assert len(options) == len(set(options)), (form["refId"], field_name)
                if field_def.get("required"):
                    assert "default" not in field_def or field_def["default"] in options

        for required_name in required:
            assert required_name in properties, (form["refId"], required_name)
            assert properties[required_name]["type"] != "info", (
                f"{form['refId']}.{required_name}: info fields cannot be required"
            )


def test_project_steps_forms_groups_and_routes_resolve():
    _, data = _load()
    wf = data["workflow"]
    steps = _steps_by_ref(data)
    forms = {form["refId"] for form in data["forms"]}
    groups = {group["refId"] for group in data["groups"]}

    assert wf["name"].strip()
    assert wf["portal"]["visible"] is True
    assert wf["config"]["start_step_ids"]
    for start_id in wf["config"]["start_step_ids"]:
        assert start_id in steps
    assert wf["entryFormRefId"] in forms
    assert len(steps) == len(data["steps"]), "step refIds must be unique"
    assert len(groups) == len(data["groups"]), "group refIds must be unique"
    for group in data["groups"]:
        assert group["name"].strip() and group["description"].strip()

    for ref_id, step in steps.items():
        assert step["title"].strip() and step["description"].strip()
        definition = step["definition"]
        assert isinstance(definition, dict)
        if "form_id" in definition:
            assert definition["form_id"] in forms, (ref_id, definition["form_id"])
        if "assigned_group_id" in definition:
            assert definition["assigned_group_id"] in groups, (
                ref_id,
                definition["assigned_group_id"],
            )

        targets = list(definition.get("next_step_ids") or [])
        for route in definition.get("routes") or []:
            targets.append(route.get("target_step_id"))
            assert route.get("expression", "").strip(), ref_id
        if "default_target_step_id" in definition:
            targets.append(definition["default_target_step_id"])
        for target in targets:
            assert target in steps, f"{ref_id} targets unknown step {target!r}"

        if step["type"] in {"human_task", "approval"}:
            assert definition.get("form_id"), f"{ref_id} must open a form"
            assert definition.get("assigned_group_id"), f"{ref_id} must have an owner group"
        if step["type"] == "condition":
            assert definition.get("routes"), f"{ref_id} must have at least one route"
            assert definition.get("default_target_step_id") in steps, (
                f"{ref_id} must declare a default target"
            )
        if step["type"] == "email":
            assert definition.get("to", "").strip()
            assert definition.get("subject", "").strip()
            assert definition.get("body", "").strip()

    # Every step must be reachable from the configured start step(s).
    reachable = set(wf["config"]["start_step_ids"])
    queue = list(reachable)
    while queue:
        ref_id = queue.pop()
        definition = steps[ref_id]["definition"]
        next_refs = list(definition.get("next_step_ids") or [])
        next_refs.extend(route["target_step_id"] for route in definition.get("routes") or [])
        if definition.get("default_target_step_id"):
            next_refs.append(definition["default_target_step_id"])
        for target in next_refs:
            if target not in reachable:
                reachable.add(target)
                queue.append(target)
    assert reachable == set(steps), f"unreachable steps: {sorted(set(steps) - reachable)}"

    final_email_steps = [
        step
        for step in data["steps"]
        if step["type"] == "email" and step["definition"].get("next_step_ids") == []
    ]
    assert len(final_email_steps) >= 2, "closure and decline notifications must be terminal"


def test_project_condition_routes_are_valid_and_match_select_values():
    _, data = _load()
    conditions = [step for step in data["steps"] if step["type"] == "condition"]
    assert conditions, "package must demonstrate condition routing"

    for step in conditions:
        for route in step["definition"]["routes"]:
            expression = route["expression"]
            match = ROUTE_RE.match(expression)
            assert match, f"{step['refId']} has unexpected expression: {expression}"
            key, expected = match.groups()
            assert safe_eval(expression, {key: expected}) is True, expression
            assert safe_eval(expression, {key: "__other__"}) is False, expression

            matching_fields = [
                prop
                for form in data["forms"]
                for prop in form["schema"]["properties"].values()
                if prop.get("name") == key
            ]
            assert matching_fields, f"{step['refId']} references unknown field {key!r}"
            select_fields = [prop for prop in matching_fields if prop.get("type") == "select"]
            assert select_fields, f"{step['refId']} field {key!r} is not a select field"
            assert any(expected in prop.get("options", []) for prop in select_fields), (
                f"{step['refId']} value {expected!r} is not an option for {key!r}"
            )


def test_project_email_placeholders_exist_in_forms():
    _, data = _load()
    field_names = {
        prop.get("name")
        for form in data["forms"]
        for prop in form["schema"]["properties"].values()
    }
    email_steps = [step for step in data["steps"] if step["type"] == "email"]
    assert email_steps, "package must have email steps"

    for step in email_steps:
        definition = step["definition"]
        for part in ("to", "subject", "body"):
            for placeholder in PLACEHOLDER_RE.findall(definition[part]):
                assert placeholder in field_names, (
                    f"{step['refId']} {part} uses unknown placeholder {placeholder!r}"
                )


def test_project_package_uses_dates_numbers_and_calculation_target():
    _, data = _load()
    forms = {form["refId"]: form for form in data["forms"]}
    entry = forms["form-intake"]["schema"]["properties"]
    assert entry["target_start_date"]["type"] == "date-time"
    assert entry["target_end_date"]["type"] == "date-time"
    assert entry["estimated_budget"]["type"] == "currency"
    assert entry["estimated_budget"]["currency"] == "USD"
    assert forms["form-plan"]["schema"]["properties"]["approved_budget"]["type"] == "currency"
    assert forms["form-closure"]["schema"]["properties"]["actual_cost"]["type"] == "currency"
    plan_props = forms["form-plan"]["schema"]["properties"]
    assert plan_props["milestone_uat_date"]["type"] == "date-time"
    assert plan_props["milestone_go_live_date"]["type"] == "date-time"

    all_types = {
        prop["type"]
        for form in data["forms"]
        for prop in form["schema"]["properties"].values()
    }
    assert "datetime" not in all_types

    calculations = [step for step in data["steps"] if step["type"] == "calculation"]
    assert len(calculations) == 1
    calc_def = calculations[0]["definition"]
    assert calc_def["date_target_key"] == "project_target_completion"
    assert calc_def["date_targets"] == [
        {"key": "project_milestone_uat", "expression": "data['milestone_uat_date']"},
        {"key": "project_milestone_go_live", "expression": "data['milestone_go_live_date']"},
    ]
    assert calc_def["next_step_ids"]


def test_project_package_groups_exist_in_demo_seed_data():
    seeded_group_names = {group["name"] for group in GROUPS}
    _, data = _load()
    for group in data["groups"]:
        assert group["name"] in seeded_group_names, group["name"]


@pytest.mark.asyncio
async def test_project_package_imports_published_forms_and_remaps_refs():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
    from sqlalchemy.pool import StaticPool

    import app.models  # noqa: F401 - register models
    from app.core.database import Base
    from app.models.auth import Group, User
    from app.models.forms import Form
    from app.models.schemas import Workflow, WorkflowStep

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=StaticPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            user = User(
                username="project-importer",
                email="project-importer@test.local",
                password_hash="x",
                role="admin",
                is_active=True,
                is_verified=True,
            )
            session.add(user)
            await session.flush()

            content, parsed = _load()
            result = await WorkflowImportService().import_workflow(
                session, content, FILENAME, user.id, {"on_conflict": "copy"}
            )
            assert result.errors == []
            assert result.workflows_created == [parsed["workflow"]["name"]]
            assert result.forms_created
            for form in parsed["forms"]:
                imported_form = (
                    await session.execute(select(Form).where(Form.name == form["name"]))
                ).scalar_one_or_none()
                assert imported_form is not None, form["name"]
                assert imported_form.is_published is True, form["name"]
            for group in parsed["groups"]:
                existing_group = (
                    await session.execute(select(Group).where(Group.name == group["name"]))
                ).scalar_one_or_none()
                assert existing_group is not None, group["name"]

            wf = (
                await session.execute(
                    select(Workflow).where(Workflow.name == parsed["workflow"]["name"])
                )
            ).scalar_one()
            assert wf.is_published is False
            assert wf.environment == "test"
            steps = (
                await session.execute(
                    select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id)
                )
            ).scalars().all()
            assert len(steps) == len(parsed["steps"])
            step_ids = {step.id for step in steps}
            assert set(wf.config["start_step_ids"]).issubset(step_ids)

            for step in steps:
                definition = step.definition or {}
                if "form_id" in definition:
                    assert isinstance(definition["form_id"], int)
                    assert await session.get(Form, definition["form_id"])
                if "assigned_group_id" in definition:
                    assert isinstance(definition["assigned_group_id"], int)
                    assert await session.get(Group, definition["assigned_group_id"])
                for target in definition.get("next_step_ids") or []:
                    assert isinstance(target, int) and target in step_ids
                for route in definition.get("routes") or []:
                    assert isinstance(route["target_step_id"], int)
                    assert route["target_step_id"] in step_ids
                if definition.get("default_target_step_id") is not None:
                    assert isinstance(definition["default_target_step_id"], int)
                    assert definition["default_target_step_id"] in step_ids
    finally:
        await engine.dispose()
        os.unlink(path)
