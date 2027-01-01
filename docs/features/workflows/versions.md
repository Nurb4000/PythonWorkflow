# Workflow Versions: Compare and Restore

The workflow detail page shows the version history. Each save creates a
point-in-time snapshot of the workflow fields and steps.

## Compare versions

1. Open the workflow detail page and go to the version history.
2. In **Compare versions**, select the **From** version and the **To** version.
   The oldest version is selected first, and the newest version is selected
   second.
3. Click **Compare**.

The result shows:

- the workflow field changes by key and nested path (for example `name`,
  `config.retries`), with added, removed and changed keys;
- each step by position: unchanged, changed, added or removed;
- for changed steps, the changed step fields such as `title` or
  `definition.seconds`.

The summary line shows the number of field changes and steps changed, added or
removed, or says that no differences were found.

## Restore a version

The **Restore** action exists for developer and admin users. Restoring copies
the snapshot back to the workflow and saves the result as a new version with
the label `Restored from vN`.

## API

`GET /workflows/{workflow_id}/versions/compare?from_version_id=1&to_version_id=2`

Requires developer or admin access to the workflow.

- `404` if a version ID does not exist or belongs to another workflow.
- `403` if the user cannot access the workflow.

Response fields:

- `workflow_id`, `from_version`, `to_version`: version metadata;
- `field_changes`: list of `{path, kind, before, after}` for workflow fields;
- `steps`: list of `{index, status, title, step_type, changes}`;
- `summary`: `identical`, `fields_changed`, `steps_added`, `steps_removed`,
  `steps_changed`, `steps_unchanged`, `steps_total`.
