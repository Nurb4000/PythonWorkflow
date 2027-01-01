"""Workflow package CLI for CI: lint, validate and import workflow files.

Usage (from the backend directory or inside the backend container):

    python -m app.cli lint workflow.yaml
    python -m app.cli validate workflow.json --json
    python -m app.cli import workflow.yaml --api-url http://localhost:8000 \
        --token "$TOKEN" --tenant 1 --on-conflict copy

``lint`` and ``validate`` are aliases: they parse the package offline (XML,
JSON or YAML), check step/form/group references and report errors without a
database. The exit code is 0 when there are no errors, 1 when lint errors are
found (or the import API reports errors) and 2 for usage/file errors.

``import`` sends the package to ``POST /workflows/import-body`` with a bearer
token. Use ``--dry-run`` to lint the file without calling the API.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.services.workflow_import_service import ImportResult, WorkflowImportService

SENTINEL_STEP_REFS = {None, "", "-1", -1, "END_TARGET"}


def detect_format(filename: str, content: str) -> str:
    """Return 'yaml', 'json' or 'xml' for a package file/content."""
    name = (filename or "").lower()
    stripped = content.lstrip()
    if name.endswith((".yaml", ".yml")):
        return "yaml"
    if name.endswith(".json") or stripped.startswith("{"):
        return "json"
    if name.endswith(".xml") or stripped.startswith("<") or not stripped:
        return "xml"
    return "yaml"


def _is_step_ref_known(ref: Any, step_refs: set) -> bool:
    if ref in SENTINEL_STEP_REFS:
        return True
    return isinstance(ref, str) and ref in step_refs


def lint_package(content: str, filename: str) -> Dict[str, Any]:
    """Validate a workflow package offline and return a lint report."""
    service = WorkflowImportService()
    result = ImportResult()
    data = service.parse_package(content, filename, result)
    errors: List[str] = list(result.errors)
    warnings: List[str] = list(result.warnings)

    report: Dict[str, Any] = {
        "file": filename,
        "format": detect_format(filename, content),
        "workflow": "",
        "steps": 0,
        "forms": 0,
        "groups": 0,
        "schedules": 0,
        "errors": errors,
        "warnings": warnings,
        "ok": False,
    }
    if not data:
        return report

    wf = data.get("workflow") or {}
    if not isinstance(wf, dict):
        errors.append("'workflow' must be an object")
        return report
    name = str(wf.get("name") or "").strip()
    report["workflow"] = name
    if not name:
        errors.append("Workflow name is required")

    steps = data.get("steps") or []
    forms = data.get("forms") or []
    groups = data.get("groups") or []
    schedules = data.get("schedules") or []
    users = data.get("users") or {}
    report["steps"] = len(steps) if isinstance(steps, list) else 0
    report["forms"] = len(forms) if isinstance(forms, list) else 0
    report["groups"] = len(groups) if isinstance(groups, list) else 0
    report["schedules"] = len(schedules) if isinstance(schedules, list) else 0

    step_refs: set = set()
    if not isinstance(steps, list):
        errors.append("'steps' must be a list")
        steps = []
    if not steps:
        warnings.append("Workflow has no steps")

    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"Step #{index + 1} must be an object")
            continue
        ref_id = step.get("refId")
        if not isinstance(ref_id, str) or not ref_id:
            errors.append(f"Step #{index + 1} is missing a string refId")
        elif ref_id in step_refs:
            errors.append(f"Duplicate step refId '{ref_id}'")
        else:
            step_refs.add(ref_id)
        if not str(step.get("type") or "").strip():
            errors.append(f"Step '{ref_id or index + 1}' is missing a type")
        if "definition" in step and not isinstance(step.get("definition"), dict):
            errors.append(f"Step '{ref_id or index + 1}' definition must be an object")

    form_refs = {f.get("refId") for f in forms if isinstance(f, dict) and f.get("refId")}
    group_refs = {g.get("refId") for g in groups if isinstance(g, dict) and g.get("refId")}
    user_refs = set(users.keys()) if isinstance(users, dict) else set()

    # Check every step reference points to a declared step.
    for step in steps:
        if not isinstance(step, dict):
            continue
        ref_id = step.get("refId") or "?"
        definition = step.get("definition") or {}
        if not isinstance(definition, dict):
            continue

        for field in ("next_step_id", "default_target_step_id", "data_source_step_id"):
            if field in definition and not _is_step_ref_known(definition[field], step_refs):
                errors.append(
                    f"Step '{ref_id}' {field} references unknown step '{definition[field]}'"
                )

        next_ids = definition.get("next_step_ids")
        if isinstance(next_ids, list):
            for ref in next_ids:
                if not _is_step_ref_known(ref, step_refs):
                    errors.append(
                        f"Step '{ref_id}' next_step_ids references unknown step '{ref}'"
                    )

        routes = definition.get("routes")
        if isinstance(routes, list):
            for route in routes:
                if not isinstance(route, dict):
                    errors.append(f"Step '{ref_id}' has a route that is not an object")
                    continue
                target = route.get("target_step_id")
                if target is not None and not _is_step_ref_known(target, step_refs):
                    errors.append(
                        f"Step '{ref_id}' route references unknown step '{target}'"
                    )

        sources = definition.get("sources")
        if isinstance(sources, list):
            for source in sources:
                if isinstance(source, dict) and source.get("step_id") is not None:
                    if not _is_step_ref_known(source["step_id"], step_refs):
                        errors.append(
                            f"Step '{ref_id}' join source references unknown step '{source['step_id']}'"
                        )

        form_id = definition.get("form_id")
        if form_id not in (None, ""):
            if not isinstance(form_id, str) or form_id not in form_refs:
                errors.append(f"Step '{ref_id}' form_id references unknown form '{form_id}'")

        group_id = definition.get("assigned_group_id")
        if group_id not in (None, ""):
            if not isinstance(group_id, str) or group_id not in group_refs:
                errors.append(
                    f"Step '{ref_id}' assigned_group_id references unknown group '{group_id}'"
                )

        user_id = definition.get("assigned_to_user_id")
        if user_id not in (None, "") and isinstance(user_id, str) and user_id not in user_refs:
            warnings.append(
                f"Step '{ref_id}' assigned_to_user_id '{user_id}' has no matching user entry"
            )

    # Workflow-level references
    config = wf.get("config") or {}
    if isinstance(config, dict):
        start_ids = config.get("start_step_ids") or []
        if not isinstance(start_ids, list):
            errors.append("workflow.config.start_step_ids must be a list")
        else:
            for ref in start_ids:
                if not _is_step_ref_known(ref, step_refs):
                    errors.append(f"workflow.config.start_step_ids references unknown step '{ref}'")

    entry_ref = wf.get("entryFormRefId")
    if entry_ref not in (None, ""):
        if not isinstance(entry_ref, str) or entry_ref not in form_refs:
            errors.append(f"workflow entryFormRefId references unknown form '{entry_ref}'")

    permissions = data.get("permissions") or []
    if not isinstance(permissions, list):
        errors.append("'permissions' must be a list")
    else:
        for ref in permissions:
            if not isinstance(ref, str) or ref not in group_refs:
                errors.append(f"permissions references unknown group '{ref}'")

    if not isinstance(schedules, list):
        errors.append("'schedules' must be a list")
        schedules = []
    for index, sched in enumerate(schedules):
        if not isinstance(sched, dict):
            errors.append(f"Schedule #{index + 1} must be an object")
        elif not str(sched.get("cronExpression") or "").strip():
            errors.append(f"Schedule #{index + 1} is missing a cronExpression")

    report["errors"] = errors
    report["warnings"] = warnings
    report["ok"] = not errors
    return report


def _print_report(report: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2))
        return
    if report["ok"]:
        print(
            f"OK {report['file']}: workflow '{report['workflow']}' "
            f"({report['steps']} steps, {report['forms']} forms, "
            f"{report['groups']} groups, {report['schedules']} schedules)"
        )
    else:
        print(f"FAILED {report['file']}: {len(report['errors'])} error(s)")
    for warning in report["warnings"]:
        print(f"warning: {warning}")
    for error in report["errors"]:
        print(f"error: {error}")


def cmd_lint(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"Cannot read {path}: {exc}", file=sys.stderr)
        return 2
    report = lint_package(content, path.name)
    _print_report(report, args.json)
    return 0 if report["ok"] else 1


def cmd_import(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"Cannot read {path}: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        report = lint_package(content, path.name)
        _print_report(report, args.json)
        return 0 if report["ok"] else 1

    if not args.api_url or not args.token:
        print("import needs --api-url and --token (or use --dry-run)", file=sys.stderr)
        return 2

    payload = {
        "file_content": content,
        "filename": path.name,
        "environment": args.environment,
        "on_conflict": args.on_conflict,
        "create_forms": not args.no_create_forms,
        "create_groups": not args.no_create_groups,
        "match_users_by_email": not args.no_match_users,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {args.token}",
    }
    if args.tenant is not None:
        headers["X-Tenant-Id"] = str(args.tenant)
    url = args.api_url.rstrip("/") + "/workflows/import-body"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"Import failed with HTTP {exc.code}: {detail}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print(f"Import request failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        created = result.get("workflowsCreated") or []
        ids = result.get("workflowsCreatedIds") or []
        skipped = result.get("workflowsSkipped") or []
        if created:
            print(f"Created: {', '.join(created)} (ids: {ids})")
        if skipped:
            print(f"Skipped: {', '.join(skipped)}")
        print(
            f"Steps: {result.get('stepsCount', 0)}, "
            f"Schedules: {result.get('schedulesCount', 0)}"
        )
        for warning in result.get("warnings") or []:
            print(f"warning: {warning}")
        for error in result.get("errors") or []:
            print(f"error: {error}")
    return 1 if result.get("errors") else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Lint, validate and import workflow packages (XML, JSON, YAML).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("lint", "validate"):
        lint = sub.add_parser(name, help="Validate a workflow package offline")
        lint.add_argument("file", help="Workflow package (.xml, .json, .yaml or .yml)")
        lint.add_argument("--json", action="store_true", help="Print the report as JSON")
        lint.set_defaults(func=cmd_lint)

    imp = sub.add_parser("import", help="Import a workflow package through the API")
    imp.add_argument("file", help="Workflow package (.xml, .json, .yaml or .yml)")
    imp.add_argument("--api-url", default="", help="Backend base URL, for example http://localhost:8000")
    imp.add_argument("--token", default="", help="Bearer access token")
    imp.add_argument("--tenant", type=int, default=None, help="Optional X-Tenant-Id value")
    imp.add_argument("--environment", default="preserve", choices=["preserve", "test", "production"])
    imp.add_argument("--on-conflict", default="copy", choices=["copy", "skip", "overwrite"])
    imp.add_argument("--no-create-forms", action="store_true", help="Do not create missing forms")
    imp.add_argument("--no-create-groups", action="store_true", help="Do not create missing groups")
    imp.add_argument("--no-match-users", action="store_true", help="Do not match users by email")
    imp.add_argument("--dry-run", action="store_true", help="Lint the file without calling the API")
    imp.add_argument("--json", action="store_true", help="Print the result as JSON")
    imp.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout in seconds")
    imp.set_defaults(func=cmd_import)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
