# Reporting Overview

**Version:** 1.0+  
**Last Updated:** 2026-08-25

---

## Overview

The **Reporting System** provides tools for creating, scheduling, and exporting reports from workflow data, form submissions, and CI items.

### Report Types

| Type | Description | Use Case |
|------|-------------|----------|
| **SQL View Reports** | Based on auto-generated SQL VIEWs | Standard operational reports |
| **Custom Reports** | User-defined queries via Data Explorer | Ad-hoc analysis |
| **Scheduled Exports** | Automated CSV/JSON delivery | Regular stakeholder updates |
| **Dashboard Cards** | Saved dashboards with KPI cards from reports | Real-time monitoring |

---

## Creating a Report

### 1. Define Report

Navigate to **Admin → Reports → + New Report**.

**Configuration:**

| Field | Description |
|-------|-------------|
| **Name** | Display name (e.g., "Weekly Server Inventory") |
| **Description** | Purpose and audience |
| **Source** | SQL VIEW, custom query, or form submission |
| **Columns** | Fields to include |
| **Filters** | WHERE conditions |
| **Sort** | ORDER BY clause |
| **Limit** | Maximum rows |

### 2. Configure Output

- **Format:** CSV, JSON, Excel
- **Schedule:** Cron expression for automated runs
- **Recipients:** Email addresses for delivery
- **Attachment:** Include report as email attachment

### 3. Save and Test

Click **Save Report**. Test by running manually.

---

## Report Sources

### SQL VIEW Reports

Use auto-generated views from forms and CI types.

**Example:** Report on all active servers.

```sql
SELECT name, ip_address, os, location 
FROM v_ci_server 
WHERE status = 'active' 
ORDER BY name;
```

**Benefits:**
- Pre-structured data
- Consistent column names
- Automatic regeneration on schema changes

### Custom Query Reports

Build queries using the Visual Query Builder.

**Access:** `/data-explorer` → Saved Queries → Export as report

**Benefits:**
- Flexible filtering
- Aggregations
- Join multiple tables

### Form Submission Reports

Aggregate data from form submissions.

**Example:** Monthly request volume by type.

```sql
SELECT form_id, COUNT(*) as submission_count, 
       AVG(rating) as avg_rating
FROM v_form_request_submission
WHERE submitted_at > NOW() - INTERVAL '30 days'
GROUP BY form_id;
```

---

## Scheduled Exports

Scheduled delivery is configured through the admin API (there is no dedicated schedule screen in the UI yet). See [Scheduled Exports](./scheduled-exports.md) for the endpoints and payload fields.

### Delivery

On each cron run the server:
1. Executes the report's SQL VIEW query
2. Writes the result to `exports/reports/` under `DATA_DIR` (default `backend_data`)
3. Emails the recipients, attaching the file when `include_attachment` is true and rows exist
4. Records a run row (`status`, `rows_exported`, `email_sent`, `output_path`) visible through `GET /{report_id}/history`

### Email Template

`subject_template` and `body_template` support `{report_name}`, `{date}`, `{period_start}`, `{period_end}` and `{record_count}`. `period_start` and `period_end` currently both resolve to the run date. Example:

```
Subject: {report_name} - {date}

Body:
Please find attached the {report_name} report for {period_start} to {period_end}.
Total records: {record_count}.
```

---

## Run & Visualize (F1)

From **Admin → Report Builder**, use **Run** on any saved report to execute it and
render the result immediately in the same page.

- Choose **Bar**, **Line**, or **Donut**; charts are plain SVG, so no chart library is required.
- Pick a **Label** column and a **Value** column, or leave **Value** on *Auto* to sum the first numeric column. *Count rows* groups by label without a numeric column.
- Repeated labels are aggregated before charting. The first 50 raw rows remain available under **View raw rows**.
- Execution uses the existing read-only report query; no report definition or database schema changes are needed.

---

## Dashboards and KPI Cards (T2.2)

Open **Admin → Dashboards** (`/admin/dashboards`) to save dashboards made of KPI
cards. Each card runs a report definition and shows one value:

| Metric | Value shown |
|--------|-------------|
| **Count rows** | Number of report rows |
| **Sum / Average / Minimum / Maximum** | Numeric aggregate over the chosen field |
| **First value / Last value** | First or last row value of the chosen field |

- Card formats: **Number**, **Decimal (2 places)**, **Percent** (number with `%`), **Text**.
- A card title is optional; if empty, the report name is used.
- **Refresh** runs every card again. A broken card shows its own error and does not stop the other cards.
- Dashboards and their cards are saved per tenant. Admin and developer roles can create, edit and delete dashboards; all signed-in users can view and run them.
- Both the UI and the keys `dashboards.*` are translated in English and German.


---

## Report Permissions

| Role | Access |
|------|--------|
| **Admin** | Create, edit, delete, schedule all reports |
| **Developer** | View and run own reports |
| **Staff/User** | View shared reports only |

**Share reports:** Admin can mark reports as "shared" for specific groups.

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/reports/` | List reports |
| `GET` | `/reports/{id}` | Get a report definition |
| `POST` | `/reports/` | Create report (admin) |
| `PUT` | `/reports/{id}` | Update report (admin) |
| `DELETE` | `/reports/{id}` | Delete report (admin) |
| `POST` | `/reports/{id}/execute` | Execute report manually (used by Run & Visualize) |
| `GET` | `/scheduled` | List scheduled deliveries (admin) |
| `POST` | `/{report_id}/schedule` | Create or replace the schedule for a report (admin) |
| `PUT` | `/{report_id}/schedule` | Update the schedule (admin) |
| `DELETE` | `/{report_id}/schedule` | Delete the schedule (admin) |
| `POST` | `/{report_id}/run-now` | Run the schedule immediately (admin) |
| `GET` | `/{report_id}/history` | Paginated run history (admin) |
| `GET` | `/reports/dashboards` | List saved dashboards |
| `POST` | `/reports/dashboards` | Create a dashboard (admin/developer) |
| `GET` | `/reports/dashboards/{id}` | Get a dashboard with its cards |
| `PUT` | `/reports/dashboards/{id}` | Update a dashboard (admin/developer) |
| `DELETE` | `/reports/dashboards/{id}` | Delete a dashboard (admin/developer) |
| `POST` | `/reports/dashboards/{id}/execute` | Run all cards and return one value per card |

`schedule_cron` and `export_format` remain on the report definition as legacy fields; scheduled deliveries are stored in the separate `scheduled_reports` table.

---

## Best Practices

1. **Name clearly:** "Weekly Server Inventory - Active" not "Report 1"
2. **Document purpose:** Add description for each report
3. **Test schedules:** Run manually before automating
4. **Limit recipients:** Only share with those who need it
5. **Monitor delivery:** Check email logs for failures
6. **Archive old reports:** Delete unused scheduled exports
7. **Version control:** Track report definitions in git

---

## Related Documentation

- [SQL Views](../data-explorer/sql-views.md)
- [Visual Query Builder](../data-explorer/visual-builder.md)
- [Scheduled Exports](./scheduled-exports.md)

---

*Next: [Scheduled Exports](./scheduled-exports.md)*
