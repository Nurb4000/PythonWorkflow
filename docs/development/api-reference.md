# API Reference

Instant Workflow exposes a REST API through FastAPI. The stable API is under
`/api/v1`; every route below is relative to that versioned API root. See the
[API Versioning and Deprecation Policy](./api-versioning.md) for legacy `/api`
alias rules and the sunset date. All JSON list endpoints share one pagination
contract (`page`, `page_size`, `{items, total, page, page_size, pages}`); see
[List Pagination Contract](./api-pagination.md). The interactive OpenAPI documentation for a
running backend is at `/docs` (default local URL:
http://localhost:6000/docs).

Most routes need a bearer token from `POST /auth/login`. Admin routes need an
admin user. Content routes are scoped to the caller's tenant (send `X-Tenant-Id`
to switch tenants). See the [System Architecture](./architecture.md) for the
service layout and the [Security and Tenancy guide](../administration/security-and-tenancy.md)
for access rules.

## API Endpoints

### Workflows
```
POST   /workflows                    # Create workflow
GET    /workflows                    # List workflows
GET    /workflows/{id}               # Get workflow details
PUT    /workflows/{id}               # Update workflow
DELETE /workflows/{id}               # Delete workflow
POST   /workflows/{id}/run           # Trigger run
GET    /workflows/{id}/export        # Export XML/JSON/YAML package (?fmt=yaml)
POST   /workflows/import-body        # Import XML/JSON/YAML package
```

### Runs
```
GET    /workflows/{workflow_id}/runs                 # List runs (paginated, items envelope)
GET    /workflows/{workflow_id}/runs/{run_id}        # Get run details
GET    /workflows/{workflow_id}/runs/{run_id}/steps  # Get step instances
DELETE /workflows/{workflow_id}/runs/{run_id}        # Cancel run
```

### Tasks
```
GET    /tasks                        # List tasks (role-filtered, paginated, items envelope)
GET    /tasks/{id}                   # Get task details
POST   /tasks/{id}/open              # Reopen task
POST   /tasks/{id}/review            # Move to review
POST   /tasks/{id}/take              # Take ownership
POST   /tasks/{id}/complete          # Complete with results (resumes the paused run)
POST   /tasks/{id}/resume            # Resume a paused task (clears pause state)
POST   /tasks/{id}/close             # Close task
POST   /tasks/{id}/reject            # Reject with reason
PUT    /tasks/{id}                   # Update task (admin)
DELETE /tasks/{id}                   # Delete task (admin)
```

### Portal
```
GET    /portal/workflows             # Available workflows (with entry forms)
POST   /portal/workflows/{id}/run    # Run workflow (with form data)
GET    /portal/my-runs               # User's recent runs
GET    /portal/failed-runs           # Failed runs the user can access in the active tenant
POST   /portal/failed-runs/retry     # Retry one or more failed runs with original input
GET    /portal/my-tasks              # User's pending tasks
```

### Webhooks
```
POST   /webhook/{workflow_id}        # Trigger via webhook (requires secret)
POST   /api/trigger/{workflow_id}    # External API trigger
GET    /schedules/status             # Active schedule status
```

### Admin
```
GET    /admin/stats                  # Workflow statistics
GET    /admin/runs                   # All workflow runs with node summary
GET    /admin/schedules              # List schedules
POST   /admin/schedules              # Create schedule
PUT    /admin/schedules/{schedule_id} # Update schedule
DELETE /admin/schedules/{schedule_id} # Delete schedule
POST   /admin/schedules/{schedule_id}/test # Test schedule trigger
GET    /admin/inbound-webhooks       # List active workflows and inbound webhook URLs
POST   /admin/inbound-webhooks/{workflow_id}/test # Send a sample inbound webhook payload
POST   /settings/imap/test           # Test the IMAP connection and preview unseen email
POST   /settings/imap/poll-now       # Force an immediate IMAP poll
POST   /settings/imap/simulate       # Trigger a workflow with a simulated incoming email (no IMAP connection)
```

### Tenants
Admin-only provisioning + membership management for shared-schema multi-tenancy. A user may belong to several tenants; send the `X-Tenant-Id` header on any request to operate as a member of another tenant (validated against their membership, then applied to every scoped query).
```
GET    /tenants                        # List tenants (filter: include_inactive)
POST   /tenants                        # Create tenant (unique slug; 409 on collision)
GET    /tenants/{tenant_id}            # Get a single tenant (404 if missing)
PUT    /tenants/{tenant_id}            # Update tenant name / active status / run quotas (max_concurrent_runs, max_run_duration_seconds, max_steps_per_run, max_run_input_bytes; 0 = unlimited)
GET    /tenants/{tenant_id}/members    # List members of a tenant
POST   /tenants/{tenant_id}/members    # Add a user to a tenant
DELETE /tenants/{tenant_id}/members/{user_id}  # Remove a user from a tenant
```

### AI Assist
```
POST   /ai/assist-node               # Generate/explain/fix/optimize a workflow node
POST   /ai/assist-query              # Generate/explain/fix SQL for the query builder
POST   /ai/assist-form               # Suggest form fields from a description
POST   /ai/explain-error             # Diagnose workflow run failures
POST   /ai/generate-step             # Generate a single step config from natural language
POST   /ai/generate-workflow         # Generate a whole workflow from a description
POST   /ai/generate-form             # Generate a form from a description
POST   /ai/assist-report             # AI assist for report definitions
POST   /ai/assist-cron               # AI assist for cron/schedule expressions
POST   /ai/assist-webhook            # AI assist for webhook step config
POST   /ai/assist-ci-type            # AI assist for CMDB CI-type definitions
POST   /ai/assist-task               # AI assist for task configuration
POST   /ai/assist-ldap               # AI assist for LDAP configuration
POST   /ai/assist-marketplace        # AI assist for marketplace items
POST   /ai/assist-email-template     # AI assist for email templates
POST   /ai/validate-standards        # Validate against documented standards
GET    /ai/knowledge-base            # Domain KB steering prompts
GET    /ai/health                    # AI service health
```

### Marketplace
```
GET    /marketplace/items            # List items (filter: type, search, category, tag, sort)
GET    /marketplace/items/{id}       # Item detail with author name
POST   /marketplace/items            # Publish workflow or node (Admin/Dev)
PUT    /marketplace/items/{id}       # Update metadata/version (Author/Admin)
DELETE /marketplace/items/{id}       # Delete or archive (Author/Admin)
POST   /marketplace/items/{id}/install  # Install (workflow→import; node→payload+My Nodes)
GET    /marketplace/items/{id}/package    # Raw package content download
POST   /marketplace/items/{id}/preview    # Security audit summary
GET    /marketplace/my-nodes         # List personal node templates
POST   /marketplace/my-nodes         # Save node to personal library
DELETE /marketplace/my-nodes/{id}    # Remove from personal library
GET    /marketplace/categories       # Category catalog + tag cloud
```

### Credentials Vault

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/credentials` | List tenant credentials (metadata only) |
| `POST` | `/credentials` | Create a named credential (bearer, basic, api_key or oauth2) |
| `GET` | `/credentials/{credential_id}` | Get one credential (metadata only) |
| `PUT` | `/credentials/{credential_id}` | Update metadata or replace secret |
| `POST` | `/credentials/{credential_id}/rotate` | Rotate the credential secret |
| `DELETE` | `/credentials/{credential_id}` | Delete a credential |

### Field Library
```
GET    /field-library                       # List field definitions
POST   /field-library                       # Create a field definition
GET    /field-library/{field_id}            # Get a field definition
PUT    /field-library/{field_id}            # Update a field definition
POST   /field-library/{field_id}/deprecate  # Deprecate a field definition
DELETE /field-library/{field_id}            # Delete a field definition
GET    /field-library/{field_id}/where-used # Forms/CI-types referencing this field
GET    /field-library/scan/forms            # Audit forms for field usage
GET    /field-library/scan/ci-types         # Audit CI-types for field usage
GET    /field-library/migration-plan        # Generate a migration plan for a field
```

### Where-Used (Admin)
```
GET    /admin/where-used/field/{field_id}      # Fields referenced by this field id
GET    /admin/where-used/forms/{field_key}     # Forms using this field key
GET    /admin/where-used/ci-types/{field_key}  # CI-types using this field key
```

### SQL Views
```
GET    /sql-views                    # List views
POST   /sql-views                    # Create a view
PUT    /sql-views/{view_id}          # Update a view
DELETE /sql-views/{view_id}          # Delete a view
GET    /admin/views                  # Admin: list views
POST   /admin/views/regenerate/form/{form_id}      # Regenerate a view from a form
POST   /admin/views/regenerate/ci-type/{ci_type_id}# Regenerate a view from a CI-type
DELETE /admin/views/{view_name}      # Admin: delete a view
```

### Data Explorer & Data Fields
```
GET    /data-query/tables            # Queryable tables
POST   /data-query/build             # Visual filter-builder query (field-level RBAC)
POST   /data-query/sql               # Raw SQL query (field-level RBAC)
PUT    /data-query/records/{table_name}/{record_id}/custom-data
POST   /data-query/bulk-update/custom-data
GET    /data-fields                  # List data field definitions
POST   /data-fields                  # Create a data field definition
GET    /data-fields/{field_id}       # Get a data field definition
PUT    /data-fields/{field_id}       # Update a data field definition
DELETE /data-fields/{field_id}       # Delete a data field definition
```

### LDAP
```
GET    /admin/ldap/config            # Get LDAP config
PUT    /admin/ldap/config            # Update LDAP config
POST   /admin/ldap/test-connection   # Test the LDAP connection
POST   /admin/ldap/sync              # Sync users/groups from LDAP
POST   /admin/ldap/authenticate      # Authenticate against LDAP
```

### Search, Lookup & Audit
```
GET    /search                       # Unified search (workflows/runs/tasks/forms/fields/CMDB)
GET    /lookup/users                 # Resolve users by field
GET    /lookup/ci-items              # Resolve CI items by field
POST   /lookup/perform               # Custom lookup
GET    /audit/{entity_type}/{entity_id}      # Entity-level audit trail
GET    /audit/user/{user_id}         # User-level audit trail
```

### Data Export
```
GET    /data-export/table/{table_name}  # Dump a table to CSV (secret columns stripped, RBAC)
POST   /data-export/query            # Export a query result to CSV
```

### Reports
```
GET    /reports                      # List reports
GET    /reports/{report_id}          # Get a report
POST   /reports                      # Create a report
PUT    /reports/{report_id}          # Update a report
POST   /reports/{report_id}/execute  # Execute a report (table/graph)
DELETE /reports/{report_id}          # Delete a report
```

### Roles & Field-Level Permissions
```
GET    /admin/roles                   # List roles
POST   /admin/roles                   # Create a role
GET    /admin/roles/{role_id}         # Get a role
PUT    /admin/roles/{role_id}         # Update a role
DELETE /admin/roles/{role_id}         # Delete a role
GET    /admin/role-permissions        # List role-permission policies
POST   /admin/role-permissions        # Create a role-permission policy
PUT    /admin/role-permissions/{permission_id}
DELETE /admin/role-permissions/{permission_id}
GET    /admin/role-permissions/check/{table_name}          # Can this role view/edit this table?
GET    /admin/role-permissions/visible-fields/{table_name} # Fields the role can view
GET    /admin/role-permissions/editable-fields/{table_name}# Fields the role can edit
```

### Bulk Operations (Admin)
```
POST   /bulk/workflows/deprecate      # Batch-deprecate workflows
POST   /bulk/workflows/reactivate     # Batch-reactivate workflows
POST   /bulk/workflows/reassign-owner # Batch-reassign workflow owners
POST   /bulk/forms/deprecate          # Batch-deprecate forms
POST   /bulk/forms/reactivate         # Batch-reactivate forms
POST   /bulk/ci-types/deprecate       # Batch-deprecate CI-types
POST   /bulk/ci-types/reactivate      # Batch-reactivate CI-types
POST   /bulk/runs/cancel              # Batch-cancel active runs (partial results)
POST   /bulk/runs/retry               # Batch-retry failed runs (partial results)
```

### Branding & Portal Customization
```
GET    /branding                     # Get branding (system name, logo)
PUT    /settings/branding            # Update branding
GET    /settings/banner              # Get portal banner
PUT    /settings/banner              # Update portal banner
GET    /portal/banner                # Effective portal banner (client-side)
GET    /settings/priority-matrix     # Priority matrix (admin)
PUT    /settings/priority-matrix     # Update priority matrix
GET    /portal/priority-matrix       # Priority matrix (portal-facing)
```

### SLA / OLA Stats
```
GET    /services/sla-stats           # SLA statistics
GET    /services/ola-stats           # OLA statistics
```

### Admin Diagnostics & Lifecycle
```
GET    /admin/hygiene-report         # Data-hygiene report
GET    /admin/logs                   # View audit logs
GET    /admin/logs/export            # Export audit logs
POST   /admin/promote/workflow/{workflow_id}   # Promote a workflow across environments
POST   /admin/promote/form/{form_id}           # Promote a form across environments
GET    /admin/form-uploads           # Manage uploaded form files
```

### CMDB Extras
```
GET    /cmdb/items/export            # Export CI items
GET    /cmdb/items/{item_id}/history # CI item field-change history
POST   /cmdb/types/{type_id}/webhook     # Per-CI-type webhook config
GET    /cmdb/types/{type_id}/webhook     # Get per-CI-type webhook config
GET    /cmdb/templates                   # CI item templates
POST   /cmdb/templates/{template_key}/apply  # Apply a CI item template
GET    /cmdb/stats                   # CMDB statistics
GET    /cmdb/search                  # Search CI items
GET    /cmdb/items/{item_id}/graph   # Dependency graph for a CI item
```