# Chat Notifications (Slack and Microsoft Teams)

**Version:** 1.0+
**Last Updated:** 2026-12-31

---

## Overview

External notification channels push selected events to email, Slack, Microsoft
Teams incoming webhooks, and a generic signed webhook. Chat channels receive
task, SLA/OLA, workflow failure, mention, and export alert notifications.
Failed and timed-out runs also create in-app `workflow_failed` notifications
for the triggering user, workflow owner and tenant admins; these appear in the
navbar bell and the Notifications inbox.

Delivery is best-effort. A failing webhook never blocks the workflow, task, or
API action that triggered the notification. Each delivery attempt is written to
the webhook execution log (`/admin/webhook-logs`); Slack deliveries use event
type `notification_slack` and Teams deliveries use `notification_teams`.

---

## Configure Channels

Set the webhook URLs in the environment (see `.env.example`):

| Variable | Description |
|----------|-------------|
| `SLACK_WEBHOOK_URL` | Slack incoming webhook URL |
| `TEAMS_WEBHOOK_URL` | Microsoft Teams incoming webhook URL |
| `WEBHOOK_URL` | Generic outgoing webhook URL |
| `WEBHOOK_SECRET` | Signing secret for the generic webhook |

Admins can also set them at **Notifications → Channels**
(`/notifications`). Values saved there are stored in system settings and applied
at startup, so they survive a restart. The `webhook_secret` value is encrypted
at rest.

---

## Routing

Routing maps a notification type to channel types. Defaults include:

| Notification type | Default channels |
|-------------------|------------------|
| `task_assigned` | `email`, `slack`, `teams` |
| `task_reminder` | `email`, `slack`, `teams` |
| `task_escalated` | `email`, `slack`, `teams` |
| `sla_breach` | `email`, `slack`, `teams`, `webhook` |
| `ola_breach` | `email`, `slack`, `teams` |
| `workflow_failed` | `email`, `slack`, `teams`, `webhook` |
| `mention` | `email`, `slack`, `teams` |
| `export_cap_reached`, `export_rate_limited` | `email`, `slack`, `teams`, `webhook` |

Only configured channels are called. Admins can override the routing map in the
Notifications channels tab. Task assignments, reminders, reassignments,
escalations, and auto-decisions all dispatch through this routing map.

**Teams payload:** a MessageCard with `summary`, `title`, `text`, and facts for
the notification type and related entity.

---

## Test a Channel

Use the **Test** button on a channel card in the Notifications channels tab, or
call the test endpoint. The response lists each delivery result with a detail
message when delivery fails.

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/notifications/channels` | Channel status and current routing (admin/developer) |
| `PUT` | `/notifications/channels` | Update Slack/Teams/webhook URLs and routing (admin) |
| `POST` | `/notifications/channels/test` | Send a test notification through one channel (admin); query parameter `channel` |
