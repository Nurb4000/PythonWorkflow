# Git-Friendly Workflow Export and CI CLI

Workflows can be exported as XML, JSON or YAML. The YAML format keeps one clear
field per line, so a workflow file is easy to review and diff in Git. A workflow
package (XML, JSON or YAML) contains the workflow, its steps, schedules, forms,
groups and permissions, with symbolic references such as `step-12` or
`form-3` that the importer resolves to real IDs.

## Export

- **UI:** Workflow detail page → **Export** → **Export XML**, **Export JSON** or
  **Export YAML**.
- **API:** `GET /workflows/{workflow_id}/export?fmt=yaml` (also `fmt=json` and
  `fmt=xml`; other values return HTTP 400). YAML responses use
  `Content-Type: application/yaml`.
- **UI import:** Workflow import page accepts `.xml`, `.json`, `.yaml` and
  `.yml` files.

The YAML and JSON packages contain the same data:

```yaml
version: '1.0'
sourceSystem: PythonWorkflow
workflow:
  name: Incident Management
  environment: test
  config:
    start_step_ids:
      - step-12
steps:
  - refId: step-12
    type: delay
    position: 0
    definition:
      seconds: 5
      next_step_ids:
        - step-13
```

## CLI for CI

The CLI is part of the backend package. Run it from the `backend` directory or
inside the backend container:

```bash
# Offline lint: no database or API call
python -m app.cli lint workflows/incident.yaml
python -m app.cli validate workflows/incident.json --json

# Dry run: lint, then stop before the API call
python -m app.cli import workflows/incident.yaml --dry-run

# Import through the API
python -m app.cli import workflows/incident.yaml \
  --api-url http://localhost:8000 \
  --token "$API_TOKEN" \
  --tenant 1 \
  --on-conflict copy
```

`lint` and `validate` are aliases. The linter parses the package (XML, JSON or
YAML), then checks:

- the workflow has a name;
- every step has a unique `refId` and a `type`;
- `next_step_id`, `next_step_ids`, `default_target_step_id`,
  `data_source_step_id`, `routes[].target_step_id`, join `sources[].step_id`
  and `config.start_step_ids` point to a declared step;
- `form_id` and `entryFormRefId` point to a declared form;
- `assigned_group_id` and `permissions` point to a declared group;
- every schedule has a `cronExpression`.

Errors make the command exit with code 1. Warnings (for example a workflow with
no steps or a user reference with no matching `users` entry) do not fail the
lint. Missing or unreadable files exit with code 2.

`import` sends the file to `POST /workflows/import-body` with a bearer token and
an optional `X-Tenant-Id` header. It exits with code 1 when the API returns an
error or reports import errors. Use `--json` for machine-readable output in both
commands.

Example CI step:

```bash
cd backend
python -m app.cli lint ../workflows/incident.yaml
```

## Related Documentation

- [Workflow Designer](./designer.md)
- [API Reference](../../development/api-reference.md)
