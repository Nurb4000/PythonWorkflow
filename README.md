# Instant Workflow

A production-ready workflow automation platform with a visual designer, AI-assisted step generation, human-in-the-loop tasks, forms, a service catalog, and a CMDB.

> **⚠️ Work in Progress:** This project is still being actively developed and is only about two-thirds complete. It functions at this point in time, but there are still major bugs and missing or confusing features. Expect breaking changes as we move forward.

## Screenshots

| Dashboard | Workflow Designer |
|---|---|
| ![Dashboard](docs/images/screenshots/dashboard.png) | ![Workflow Designer](docs/images/screenshots/designer.png) |

| Workflows | Run Monitor |
|---|---|
| ![Workflows](docs/images/screenshots/workflows.png) | ![Run Monitor](docs/images/screenshots/run-monitor.png) |

| Workflow Entry Form | Form Designer |
|---|---|
| ![Workflow Entry Form](docs/images/screenshots/workflow-form.png) | ![Form Designer](docs/images/screenshots/form-designer.png) |

![Login](docs/images/screenshots/login.png)

## Overview

Instant Workflow is a FastAPI backend with a React frontend and a PostgreSQL database. Users design workflows in the browser, run them manually, by schedule, by webhook, or from portal forms, and follow each run step by step. Human steps pause a run and create tasks for users or groups. Admins manage users, roles, tenants, forms, the service catalog, the CMDB, and integrations from the web UI.

- **Tech Stack**: Python 3.13+ and FastAPI, SQLAlchemy 2.0 (async) and Alembic; React 18 and TypeScript; PostgreSQL 15; optional AI provider (`llama.cpp`, OpenAI, or Anthropic); SMTP; Docker Compose.
- **Architecture**: One backend service, one frontend service, and PostgreSQL. See the [System Architecture](docs/development/architecture.md) for the diagram, data flow, and database schema.
- **API**: REST endpoints with interactive OpenAPI docs at `/docs` on a running backend. See the [API Reference](docs/development/api-reference.md).

## Features

### Workflow Engine and Designer
- **Visual Designer**: drag-and-drop steps, condition routes, graph execution, loops, try/catch blocks, join nodes, and sub-workflows (sync or async).
- **Run Control**: timeouts, per-step retries, failure hooks, pause/resume, skip, force-complete, and partial replay from a failed step.
- **Triggers**: manual runs, schedules, webhooks, portal forms, and an IMAP email monitor.
- Details: [Workflow Engine and Executors](docs/features/workflow-engine.md).

### Executors (20 types)
`api_call`, `database_query`, `email`, `condition`, `delay`, `form`, `webhook`, `custom_code`, `calculation`, `ai_condition`, `report`, `readonly_form`, `programmable_delay`, `cmdb_lookup`, `cmdb_update`, `sub_workflow`, `loop`, `transform`, `try_catch`, and `join`. Each step type is described in [Workflow Engine and Executors](docs/features/workflow-engine.md#executors-20-types).

### Human Tasks and Portal
- **Tasks**: open, review, owned, completed, closed lifecycle with user or group assignment, delegation, comments, attachments, and SLA/OLA tracking.
- **Portal**: workflow cards with entry forms, My Runs, and My Tasks.
- Details: [Task System and Submission Portal](docs/features/task-system.md) and [Entry Forms & Form Tasks](docs/entry-forms-and-tasks.md).

### AI Assist
- Generate, explain, fix, or optimize steps, queries, forms, and error diagnoses from natural language.
- Choose a local model (`llama.cpp`), OpenAI, or Anthropic, with an optional fallback chain.
- See [AI Configuration](docs/administration/ai-configuration.md).

### Security
- SSRF protection, HMAC webhook secrets, role-based access, and sandboxed custom code (restricted interpreter in a forked child process with a cleared environment, an audit hook that blocks network/process/file access, and CPU/memory limits).
- **Rate Limiting & Brute-Force Protection** (shipped): username lockout and per-IP limits on login, plus per-IP limits on `/ai/*`, `/data-query/*`, and `/data-export/*`.
- CSV export strips secret columns and applies table-level and field-level access checks.
- Details: [Security, Tenancy, and Permissions](docs/administration/security-and-tenancy.md).

### Multi-Tenancy
- Shared-schema isolation: tenant-owned rows carry `tenant_id`, and content queries are scoped to the caller's tenant.
- Content is scoped across workflows, runs, forms, CMDB, KB, services, schedules, fields, reports, SQL views, marketplace, custom fields, date targets, and the email log.
- Users can belong to more than one tenant. Send `X-Tenant-Id` to switch the active tenant; the navbar has a tenant switcher.

### Marketplace
- Publish and install workflows and step templates, browse and search, keep a personal My Nodes library, and review a security audit before install.

### SSO, LDAP, and Users
- **Single Sign-On**: OIDC and SAML 2.0 login with auto-provisioning, allowed domains, and admin settings cards. See [OIDC SSO](docs/administration/sso-oidc.md) and [SAML SSO](docs/administration/sso-saml.md).
- **LDAP**: configure, test the connection, sync users and groups, and authenticate. See [LDAP Integration](docs/administration/ldap-integration.md).
- **Users, roles, and field permissions**: role management and per-table visible/editable field policies. See [User Management](docs/administration/user-management.md).

### Data, CMDB, and Catalog
- **CMDB**: CI types with custom fields, CI items, relationships, dependency graph, templates, bulk import, and change history.
- **Service Catalog & SLA/OLA**: services, offerings, priority matrix, SLA/OLA targets, and date targets.
- **Forms**: form builder, submissions, reusable templates, and file uploads.
- **Knowledge Base and Email**: articles with search; IMAP monitor, SMTP settings, and email steps.
- **Field Library, SQL Views, and Data Explorer**: reusable fields with where-used scans, named SQL views, and a visual or raw SQL query tool.
- **Search, Lookup & Audit**: `GET /search` across workflows, runs, tasks, forms, fields, CI types and CI items; lookup APIs; entity and user audit trails.
- **Data Export and Reports**: CSV table/query export with limits and alerts; report builder and saved KPI dashboards.
- **Branding & Portal Customization**: system name, logo, portal banner, and priority matrix.
- **Bulk Operations, Admin Diagnostics & Lifecycle**: batch actions; hygiene report, logs, environment promotion, uploads, and webhook logs.
- **Languages and Theme**: English and German UI, plus a light/dark theme toggle.

## Getting Started

### Prerequisites
- Docker + Docker Compose (v2)
- PostgreSQL 15 (or use `docker-compose.yml`)
- Python 3.13+ and Node.js 20+ (only for commands outside Docker)

### Quick Start

```bash
git clone <repo>
cd PythonWorkflow

# docker compose needs SECRET_KEY. Create a local .env with a random value.
printf 'SECRET_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" > .env

docker compose up -d
docker compose exec backend alembic upgrade head

make ci              # local CI gate
make test-backend    # backend tests
make test-e2e        # E2E tests
```

Services:
- Frontend: http://localhost:9000
- Backend API: http://localhost:6000
- API Docs: http://localhost:6000/docs
- Default admin (created on first run): username `admin`, password a random `token_urlsafe(18)` value logged **once, masked**. Change it after first login with `PUT /auth/users/{id}`. Retrieve it with `python scripts/setup_admin.py --show`, or reset it with `python scripts/setup_admin.py --reset`.

### Local Development
```bash
# Backend
cd backend && pip install -r requirements.txt && python run.py

# Frontend
cd frontend && npm install && npm run dev
```
See the [Contributor Guide](docs/development/contributor-guide.md) for setup, repository layout, and standards, and the [Testing Guide](docs/development/testing.md) for the test suites.

## Configuration

Copy `.env.example` to `.env` and set the database URL and optional services (SMTP, webhook secret, AI provider). See the [Configuration Reference](docs/deployment/configuration.md) for all environment variables, and the [Production Guide](docs/deployment/production.md) for a production deployment.

## API

The API uses bearer tokens from `POST /auth/login`. Admin routes need an admin user. The full endpoint list is in the [API Reference](docs/development/api-reference.md); the interactive docs are at `/docs` on a running backend.

## Documentation

- **Developer**: [Architecture](docs/development/architecture.md), [API Reference](docs/development/api-reference.md), [Contributor Guide](docs/development/contributor-guide.md), [Adding Features](docs/development/adding-features.md), [Testing](docs/development/testing.md), [i18n](docs/development/i18n.md), [Project History](docs/development/project-history.md), [Known Issues](docs/development/known-issues.md), [CHANGELOG](CHANGELOG.md)
- **Administration**: [Configuration](docs/deployment/configuration.md), [Production](docs/deployment/production.md), [Security, Tenancy, and Permissions](docs/administration/security-and-tenancy.md), [User Management](docs/administration/user-management.md), [OIDC SSO](docs/administration/sso-oidc.md), [SAML SSO](docs/administration/sso-saml.md), [LDAP](docs/administration/ldap-integration.md), [AI Configuration](docs/administration/ai-configuration.md), [Monitoring](docs/administration/monitoring.md), [Backups](docs/administration/backups.md)
- **Features**: [Workflow Engine](docs/features/workflow-engine.md), [Task System and Portal](docs/features/task-system.md), [Entry Forms & Tasks](docs/entry-forms-and-tasks.md), [ITSM Workflow Package](docs/features/itsm-package.md), [Project Intake Package](docs/features/project-intake-package.md), [Vendor Onboarding Package](docs/features/vendor-onboarding-package.md), [Employee Onboarding Package](docs/features/employee-onboarding-package.md), [Access Request Package](docs/features/access-request-package.md), [Contract Legal Review Package](docs/features/contract-legal-review-package.md), [Privacy Request Package](docs/features/privacy-request-package.md), [Procurement Request Package](docs/features/procurement-request-package.md), [Scheduling](docs/scheduling.md), [Bulk Operations](docs/features/bulk-operations.md), [Docker Deployment](docs/docker-deployment.md)

## Project Status

The platform is in active development. See [Known Issues](docs/development/known-issues.md) for open problems and [Project History](docs/development/project-history.md) for completed phases. Notable changes are recorded in the [CHANGELOG](CHANGELOG.md).

## License

Distributed under the terms of the Apache License 2.0. This project is open source and available for use and modification. See LICENSE for details.
