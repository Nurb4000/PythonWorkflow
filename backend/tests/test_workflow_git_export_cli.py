"""Git-friendly YAML workflow export/import and the CI workflow CLI."""
import io
import json
import urllib.error
import urllib.request

import pytest
import pytest_asyncio
import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import cli
from app.models.auth import User
from app.models.schemas import Schedule, Workflow, WorkflowStep
from app.services.workflow_export_service import WorkflowExportService
from app.services.workflow_import_service import ImportResult, WorkflowImportService


@pytest_asyncio.fixture
async def session(db_engine):
    async with async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)() as s:
        yield s


async def _seed_workflow(session):
    user = User(
        username="cli-importer", email="cli@test.local", password_hash="x", role="admin"
    )
    session.add(user)
    await session.flush()

    wf = Workflow(
        name="YAML Export Workflow",
        description="Git friendly",
        created_by=user.id,
        config={},
    )
    session.add(wf)
    await session.flush()

    first = WorkflowStep(
        workflow_id=wf.id, step_type="delay", definition={"seconds": 0}, position=0
    )
    second = WorkflowStep(
        workflow_id=wf.id, step_type="end", definition={}, position=1
    )
    session.add_all([first, second])
    await session.flush()
    first.definition = {"seconds": 0, "next_step_ids": [second.id]}
    wf.config = {"start_step_ids": [first.id]}
    session.add(
        Schedule(workflow_id=wf.id, cron_expression="0 9 * * *", is_enabled=True)
    )
    await session.flush()
    return user, wf, first, second


@pytest.mark.asyncio
async def test_yaml_export_is_git_friendly_and_lints_clean(session):
    _, wf, first, second = await _seed_workflow(session)

    content, filename = await WorkflowExportService().export_workflow(
        session, wf.id, format="yaml"
    )

    assert filename == f"workflow-yaml-export-workflow-{wf.id}.yaml"
    assert "name: YAML Export Workflow" in content
    data = yaml.safe_load(content)
    assert data["workflow"]["name"] == "YAML Export Workflow"
    assert [step["refId"] for step in data["steps"]] == [
        f"step-{first.id}",
        f"step-{second.id}",
    ]
    assert data["steps"][0]["definition"]["next_step_ids"] == [f"step-{second.id}"]
    assert data["workflow"]["config"]["start_step_ids"] == [f"step-{first.id}"]

    report = cli.lint_package(content, filename)
    assert report["ok"] is True, report["errors"]
    assert report["workflow"] == "YAML Export Workflow"
    assert report["steps"] == 2
    assert report["schedules"] == 1


@pytest.mark.asyncio
async def test_export_json_and_xml_still_work(session):
    _, wf, _, _ = await _seed_workflow(session)
    service = WorkflowExportService()

    json_content, json_name = await service.export_workflow(session, wf.id, format="json")
    assert json_name.endswith(".json")
    assert json.loads(json_content)["workflow"]["name"] == "YAML Export Workflow"

    xml_content, xml_name = await service.export_workflow(session, wf.id, format="xml")
    assert xml_name.endswith(".xml")
    assert "<WorkflowPackage" in xml_content

    with pytest.raises(ValueError, match="Unsupported export format"):
        await service.export_workflow(session, wf.id, format="toml")


@pytest.mark.asyncio
async def test_yaml_export_imports_and_remaps_step_references(session):
    user, wf, _, _ = await _seed_workflow(session)
    content, filename = await WorkflowExportService().export_workflow(
        session, wf.id, format="yaml"
    )

    result = await WorkflowImportService().import_workflow(
        session, content, filename, user.id, {"on_conflict": "copy"}
    )

    assert result.errors == [], result.errors
    assert result.steps_count == 2
    assert result.schedules_count == 1
    assert result.workflows_created == ["YAML Export Workflow (Copy 1)"]

    imported = await session.get(Workflow, result.workflows_created_ids[0])
    assert imported is not None
    from sqlalchemy import select

    steps = (
        await session.execute(
            select(WorkflowStep)
            .where(WorkflowStep.workflow_id == imported.id)
            .order_by(WorkflowStep.position)
        )
    ).scalars().all()
    assert steps[0].definition["next_step_ids"] == [steps[1].id]
    assert imported.config["start_step_ids"] == [steps[0].id]


def _valid_package():
    return {
        "version": "1.0",
        "workflow": {
            "name": "Lint Demo",
            "config": {"start_step_ids": ["step-1"]},
        },
        "steps": [
            {
                "refId": "step-1",
                "type": "delay",
                "position": 0,
                "definition": {"seconds": 1, "next_step_ids": ["step-2"]},
            },
            {
                "refId": "step-2",
                "type": "end",
                "position": 1,
                "definition": {},
            },
        ],
        "forms": [],
        "groups": [],
        "schedules": [],
        "permissions": [],
        "users": {},
    }


def test_yaml_parse_and_lint_accept_valid_package():
    from app.services.workflow_import_service import WorkflowImportService

    content = yaml.safe_dump(_valid_package(), sort_keys=False)
    result = ImportResult()
    data = WorkflowImportService()._parse_yaml(content, result)
    assert result.errors == []
    assert data["workflow"]["name"] == "Lint Demo"

    report = cli.lint_package(content, "lint.yaml")
    assert report["ok"] is True, report["errors"]
    assert report["format"] == "yaml"


def test_import_parse_rejects_bad_yaml():
    from app.services.workflow_import_service import WorkflowImportService

    result = ImportResult()
    data = WorkflowImportService()._parse_yaml("workflow: [unclosed", result)
    assert data == {}
    assert result.errors and "Invalid YAML" in result.errors[0]


def test_lint_reports_unknown_references():
    package = _valid_package()
    package["steps"][0]["definition"]["next_step_ids"] = ["step-missing"]
    package["steps"][0]["definition"]["form_id"] = "form-missing"
    package["workflow"]["entryFormRefId"] = "form-missing"
    package["permissions"] = ["group-missing"]
    package["schedules"] = [{"cronExpression": ""}]
    package["workflow"]["config"]["start_step_ids"] = ["step-nope"]

    report = cli.lint_package(yaml.safe_dump(package), "bad.yaml")

    assert report["ok"] is False
    text = "\n".join(report["errors"])
    assert "next_step_ids references unknown step 'step-missing'" in text
    assert "form_id references unknown form 'form-missing'" in text
    assert "entryFormRefId references unknown form 'form-missing'" in text
    assert "permissions references unknown group 'group-missing'" in text
    assert "missing a cronExpression" in text
    assert "start_step_ids references unknown step 'step-nope'" in text


def test_lint_reports_duplicate_step_refs_and_missing_name():
    package = _valid_package()
    package["workflow"]["name"] = ""
    package["steps"][1]["refId"] = "step-1"

    report = cli.lint_package(json.dumps(package), "dup.json")

    assert report["ok"] is False
    assert any("Workflow name is required" in e for e in report["errors"])
    assert any("Duplicate step refId 'step-1'" in e for e in report["errors"])


def test_cli_lint_exit_codes(tmp_path, capsys):
    good = tmp_path / "good.yaml"
    good.write_text(yaml.safe_dump(_valid_package()), encoding="utf-8")
    assert cli.main(["lint", str(good)]) == 0
    assert "OK good.yaml" in capsys.readouterr().out

    bad = tmp_path / "bad.yaml"
    bad_package = _valid_package()
    bad_package["steps"][0]["definition"]["next_step_ids"] = ["nope"]
    bad.write_text(yaml.safe_dump(bad_package), encoding="utf-8")
    assert cli.main(["validate", str(bad), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert any("unknown step 'nope'" in e for e in payload["errors"])

    assert cli.main(["lint", str(tmp_path / "missing.yaml")]) == 2


def test_cli_import_dry_run(tmp_path, capsys):
    path = tmp_path / "dry.yaml"
    path.write_text(yaml.safe_dump(_valid_package()), encoding="utf-8")
    assert cli.main(["import", str(path), "--dry-run"]) == 0
    assert "OK dry.yaml" in capsys.readouterr().out


def test_cli_import_posts_package_to_api(tmp_path, monkeypatch, capsys):
    path = tmp_path / "package.yaml"
    path.write_text(yaml.safe_dump(_valid_package()), encoding="utf-8")
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({
                "workflowsCreated": ["Lint Demo"],
                "workflowsCreatedIds": [42],
                "workflowsSkipped": [],
                "stepsCount": 2,
                "schedulesCount": 0,
                "warnings": [],
                "errors": [],
            }).encode()

    def fake_urlopen(request, timeout=60):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    rc = cli.main([
        "import", str(path),
        "--api-url", "http://localhost:8000/",
        "--token", "tok-123",
        "--tenant", "7",
        "--on-conflict", "copy",
    ])

    assert rc == 0
    request = captured["request"]
    assert request.full_url == "http://localhost:8000/workflows/import-body"
    assert request.headers["Authorization"] == "Bearer tok-123"
    assert request.headers["X-tenant-id"] == "7"
    body = json.loads(request.data.decode())
    assert body["filename"] == "package.yaml"
    assert "Lint Demo" in body["file_content"]
    assert body["on_conflict"] == "copy"
    out = capsys.readouterr().out
    assert "Created: Lint Demo (ids: [42])" in out


def test_cli_import_reports_api_errors(tmp_path, monkeypatch, capsys):
    path = tmp_path / "package.yaml"
    path.write_text(yaml.safe_dump(_valid_package()), encoding="utf-8")

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({
                "workflowsCreated": [],
                "workflowsCreatedIds": [],
                "workflowsSkipped": [],
                "stepsCount": 0,
                "schedulesCount": 0,
                "warnings": [],
                "errors": ["boom"],
            }).encode()

    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout=60: FakeResponse())
    assert cli.main(["import", str(path), "--api-url", "http://api", "--token", "t"]) == 1
    assert "error: boom" in capsys.readouterr().out


def test_cli_import_http_error_returns_one(tmp_path, monkeypatch, capsys):
    path = tmp_path / "package.yaml"
    path.write_text(yaml.safe_dump(_valid_package()), encoding="utf-8")

    def raise_error(request, timeout=60):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"detail":"denied"}')
        )

    monkeypatch.setattr(urllib.request, "urlopen", raise_error)
    assert cli.main(["import", str(path), "--api-url", "http://api", "--token", "t"]) == 1
    assert "HTTP 403" in capsys.readouterr().err

    assert cli.main(["import", str(path)]) == 2
    assert "needs --api-url and --token" in capsys.readouterr().err
