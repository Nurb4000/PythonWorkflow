# Email Templates and Recipient Groups

Workflow email steps can use shared email templates and named recipient groups.
Templates and groups are tenant-scoped. Names must be unique within a tenant.

## Email templates

An email template stores a reusable subject and body. Both support `$input.field`
placeholders in the same way as inline email steps.

API endpoints (mounted under `/api/v1`):

- `GET /email-templates` — list templates. Optional `is_active`, `page`, `page_size`.
- `GET /email-templates/{id}` — get one template.
- `POST /email-templates` — create a template. Admin or developer access.
- `PUT /email-templates/{id}` — update a template. Admin or developer access.
- `DELETE /email-templates/{id}` — deactivate a template. Admin or developer access.

Create example:

```json
{
  "name": "Project Closure",
  "description": "Sent when a project closes",
  "subject": "Project closed: $input.project_title",
  "body": "Hello $input.requester_name,\n\nProject $input.project_title is closed."
}
```

Use a template in an email step by name or ID:

```json
{
  "template_name": "Project Closure",
  "to": "$input.requester_email",
  "cc": "$input.sponsor_email"
}
```

If the step also defines its own `subject` or `body`, the inline value wins.
If the template is missing and the step has no inline subject/body fallback, the
step fails with a clear error. When both inline subject and body exist, they act as
a fallback for a missing template.

## Recipient groups

A recipient group stores a named list of email addresses. API endpoints:

- `GET /recipient-groups` — list groups. Optional `is_active`, `page`, `page_size`.
- `GET /recipient-groups/{id}` — get one group.
- `POST /recipient-groups` — create a group. Admin or developer access.
- `PUT /recipient-groups/{id}` — update a group. Admin or developer access.
- `DELETE /recipient-groups/{id}` — deactivate a group. Admin or developer access.

Create example:

```json
{
  "name": "Project PMO",
  "description": "PMO and sponsor mailboxes",
  "emails": ["pmo@example.com", "sponsor@example.com"]
}
```

`emails` accepts a list or a comma/semicolon/newline separated string. Responses
always return a list. Invalid addresses and empty lists are rejected with HTTP 400.

Use groups in an email step:

```json
{
  "template_name": "Project Closure",
  "to": "$input.requester_email",
  "recipient_group_ids": [2],
  "cc_group_names": "Project PMO",
  "bcc_groups": "Audit Archive"
}
```

Supported keys:

- `recipient_group_ids`, `recipient_group_names`, or `recipient_groups` merge into `to`.
- `cc_group_ids`, `cc_group_names`, or `cc_groups` merge into `cc`.
- `bcc_group_ids`, `bcc_group_names`, or `bcc_groups` merge into `bcc`.

Generic keys such as `recipient_groups` accept a numeric ID or a group name.
Explicit `to`, `cc`, and `bcc` values are kept. Group addresses are merged and
duplicates are removed. Group lookups are scoped to the workflow run's tenant.
A missing or inactive requested group fails the step with a clear error.
