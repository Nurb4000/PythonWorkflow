"""Contract tests for the production-ready business operations workflow packages.

These packages are importable marketplace demos. The tests protect the shared
contract: clean offline lint, valid form schemas, resolved step/group/form refs,
reachable steps, safe routing expressions, valid email placeholders, matching
demo metadata/groups, and working XML import with reference remapping.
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

PACKAGE_DIR = Path(__file__).resolve().parents[1] / "app" / "data" / "demo-workflows"

PACKAGES = {
    "vendor-onboarding-risk-review.xml": {
        "name": "Vendor Onboarding and Risk Review",
        "category": "Business Operations",
        "tags": {"vendor", "onboarding", "risk", "procurement", "reference"},
        "min_steps": 14,
        "min_forms": 6,
        "loops": True,
    },
    "employee-onboarding-offboarding.xml": {
        "name": "Employee Onboarding and Offboarding",
        "category": "Human Resources",
        "tags": {"employee", "onboarding", "offboarding", "hr", "reference"},
        "min_steps": 12,
        "min_forms": 6,
        "loops": False,
    },
    "access-request-review.xml": {
        "name": "Access Request and Review",
        "category": "IT Operations",
        "tags": {"access", "identity", "review", "approval", "reference"},
        "min_steps": 12,
        "min_forms": 5,
        "loops": False,
    },
    "contract-legal-review.xml": {
        "name": "Contract and Legal Review",
        "category": "Legal & Compliance",
        "tags": {"contract", "legal", "review", "rework", "reference"},
        "min_steps": 13,
        "min_forms": 6,
        "loops": True,
    },
    "privacy-request-dsar.xml": {
        "name": "Privacy Request Handling",
        "category": "Legal & Compliance",
        "tags": {"privacy", "dsar", "data", "legal", "reference"},
        "min_steps": 13,
        "min_forms": 6,
        "loops": False,
    },
    "procurement-purchase-request.xml": {
        "name": "Procurement Purchase Request",
        "category": "Business Operations",
        "tags": {"procurement", "purchase", "approval", "receiving", "reference"},
        "min_steps": 18,
        "min_forms": 8,
        "loops": True,
    },
}

PLACEHOLDER_RE = re.compile(r"\$input\.([A-Za-z_][A-Za-z0-9_]*)")
EQUALITY_RE = re.compile(r"^data\['([^']+)'\] == '([^']*)'$")
NUMERIC_RE = re.compile(r"^data\['([^']+)'\] (>=|>|<=|<) (\d+(?:\.\d+)?)$")
FIELD_REF_RE = re.compile(r"^data\['([^']+)'\]$")


def _load(filename):
    content = (PACKAGE_DIR / filename).read_text(encoding="utf-8")
    result = ImportResult()
    data = WorkflowImportService().parse_package(content, filename, result)
    assert not result.errors, f"{filename}: {result.errors}"
    assert data, f"{filename}: parser returned no package data"
    return content, data


def _steps_by_ref(data):
    return {step["refId"]: step for step in data["steps"]}


def _form_fields(data):
    fields = {}
    for form in data["forms"]:
        for prop in form["schema"]["properties"].values():
            fields.setdefault(prop.get("name"), []).append(prop)
    return fields


@pytest.mark.parametrize("filename", sorted(PACKAGES))
def test_business_package_lints_and_matches_metadata(filename):
    spec = PACKAGES[filename]
    content, data = _load(filename)
    report = lint_package(content, filename)

    assert report["ok"] is True, f"{filename}: {report['errors']}"
    assert report["errors"] == [], f"{filename}: {report['errors']}"
    assert report["warnings"] == [], f"{filename}: {report['warnings']}"
    assert report["steps"] == len(data["steps"]) >= spec["min_steps"]
    assert report["forms"] == len(data["forms"]) >= spec["min_forms"]
    assert report["groups"] == len(data["groups"]) >= 4

    metadata = DEMO_METADATA[filename]
    assert metadata["name"] == data["workflow"]["name"] == spec["name"]
    assert metadata["category"] == spec["category"]
    assert spec["tags"].issubset(set(metadata["tags"]))
    assert metadata["description"].strip()


@pytest.mark.parametrize("filename", sorted(PACKAGES))
def test_business_package_forms_use_valid_schema(filename):
    _, data = _load(filename)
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


@pytest.mark.parametrize("filename", sorted(PACKAGES))
def test_business_package_steps_forms_groups_and_routes_resolve(filename):
    _, data = _load(filename)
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


@pytest.mark.parametrize("filename", sorted(PACKAGES))
def test_business_package_conditions_and_loops_are_safe(filename):
    _, data = _load(filename)
    fields = _form_fields(data)
    loop_count = 0

    for step in data["steps"]:
        for route in step["definition"].get("routes") or []:
            expression = route["expression"]
            if expression == "True":
                assert safe_eval(expression, {}) is True
            elif match := EQUALITY_RE.match(expression):
                key, expected = match.groups()
                assert safe_eval(expression, {key: expected}) is True, expression
                assert safe_eval(expression, {key: "__other__"}) is False, expression
                candidates = fields.get(key, [])
                select_fields = [field for field in candidates if field.get("type") == "select"]
                assert select_fields, f"{step['refId']} field {key!r} is not select in any form"
                assert any(expected in field.get("options", []) for field in select_fields), (
                    f"{step['refId']} value {expected!r} is not an option for {key!r}"
                )
            elif match := NUMERIC_RE.match(expression):
                key, operator, raw_value = match.groups()
                value = float(raw_value) if "." in raw_value else int(raw_value)
                sample = value + 1 if operator in {">", ">="} else value - 1
                if operator in {">=", "<="}:
                    sample = value
                assert safe_eval(expression, {key: sample}) is True, expression
                candidates = fields.get(key, [])
                assert candidates, f"{step['refId']} references unknown field {key!r}"
                assert any(
                    field.get("type") in {"number", "currency", "integer"}
                    for field in candidates
                ), f"{step['refId']} field {key!r} is not numeric in any form"
            else:
                pytest.fail(f"{step['refId']} has unexpected expression: {expression}")

            if route.get("max_traversals") is not None:
                loop_count += 1
                assert isinstance(route["max_traversals"], int)
                assert route["max_traversals"] >= 1

    # A bounded route target must also have an unbounded incoming edge. Otherwise
    # the scheduler intercepts the bounded edge as a loop request and no path can
    # enter the cycle on the first pass (the procurement deadlock fixed earlier).
    bounded_targets = set()
    targets_with_unbounded_pred = set()
    for step in data["steps"]:
        definition = step["definition"]
        for target in definition.get("next_step_ids") or []:
            targets_with_unbounded_pred.add(target)
        if definition.get("default_target_step_id"):
            targets_with_unbounded_pred.add(definition["default_target_step_id"])
        for route in definition.get("routes") or []:
            target = route["target_step_id"]
            if route.get("max_traversals") is None:
                targets_with_unbounded_pred.add(target)
            else:
                bounded_targets.add(target)
    for target in bounded_targets:
        assert target in targets_with_unbounded_pred, (
            f"{filename}: bounded route target {target!r} has no unbounded entry edge"
        )

    if PACKAGES[filename]["loops"]:
        assert loop_count >= 1, f"{filename} should demonstrate a bounded loop"


@pytest.mark.parametrize("filename", sorted(PACKAGES))
def test_business_package_email_placeholders_and_date_targets(filename):
    _, data = _load(filename)
    fields = _form_fields(data)
    email_steps = [step for step in data["steps"] if step["type"] == "email"]
    assert email_steps, "package must have email steps"

    for step in email_steps:
        definition = step["definition"]
        for part in ("to", "cc", "bcc", "subject", "body"):
            for placeholder in PLACEHOLDER_RE.findall(str(definition.get(part, ""))):
                assert placeholder in fields, (
                    f"{step['refId']} {part} uses unknown placeholder {placeholder!r}"
                )

    required_field_names = set()
    for form in data["forms"]:
        schema = form["schema"]
        required_field_names.update(schema.get("required", []))
        for field_name, field_def in schema["properties"].items():
            if field_def.get("required") or field_def.get("required_if"):
                required_field_names.add(field_name)

    calculations = [step for step in data["steps"] if step["type"] == "calculation"]
    assert calculations, "package must create date targets"
    for step in calculations:
        definition = step["definition"]
        targets = list(definition.get("date_targets") or [])
        if definition.get("date_target_key"):
            targets.append({"key": definition["date_target_key"], "expression": definition.get("expression", "")})
        assert targets, f"{step['refId']} must define date targets"
        for target in targets:
            match = FIELD_REF_RE.match(target.get("expression", ""))
            assert match, f"{step['refId']} has unexpected date target expression"
            candidates = fields.get(match.group(1), [])
            assert candidates, f"{step['refId']} references unknown field {match.group(1)!r}"
            assert any(field.get("type") == "date-time" for field in candidates), (
                f"{step['refId']} field {match.group(1)!r} is not date-time in any form"
            )
            assert match.group(1) in required_field_names, (
                f"{step['refId']} date target field {match.group(1)!r} is not required on any form"
            )


@pytest.mark.parametrize("filename", sorted(PACKAGES))
def test_business_package_groups_exist_in_demo_seed_data(filename):
    seeded_group_names = {group["name"] for group in GROUPS}
    _, data = _load(filename)
    for group in data["groups"]:
        assert group["name"] in seeded_group_names, group["name"]


@pytest.mark.asyncio
async def test_business_packages_import_published_forms_and_remap_refs():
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
                username="business-importer",
                email="business-importer@test.local",
                password_hash="x",
                role="admin",
                is_active=True,
                is_verified=True,
            )
            session.add(user)
            await session.flush()

            for filename in sorted(PACKAGES):
                content, parsed = _load(filename)
                result = await WorkflowImportService().import_workflow(
                    session, content, filename, user.id, {"on_conflict": "copy"}
                )
                assert result.errors == [], (filename, result.errors)
                assert result.workflows_created == [parsed["workflow"]["name"]], filename
                assert result.forms_created, filename

                for form in parsed["forms"]:
                    imported_form = (
                        await session.execute(select(Form).where(Form.name == form["name"]))
                    ).scalar_one_or_none()
                    assert imported_form is not None, (filename, form["name"])
                    assert imported_form.is_published is True, (filename, form["name"])
                for group in parsed["groups"]:
                    existing_group = (
                        await session.execute(select(Group).where(Group.name == group["name"]))
                    ).scalar_one_or_none()
                    assert existing_group is not None, (filename, group["name"])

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
                assert len(steps) == len(parsed["steps"]), filename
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
