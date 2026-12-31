# Task System and Submission Portal

Human steps in a workflow create tasks. Users work on these tasks in the app or
in the portal. This guide covers the task lifecycle, task dashboards, roles, and
the submission portal.

## Task System

The workflow engine supports human-in-the-loop execution through `human_task` and `approval` step types. When a workflow reaches one of these steps, it:

1. **Creates a task** assigned to a user or group
2. **Pauses execution** until the task is completed
3. **Resumes** automatically when the task is marked complete

### Task Lifecycle

Tasks follow this status flow:
- **open** → Task created, awaiting assignment
- **review** → Task reviewed by another user
- **owned** → User has taken ownership
- **completed** → Task work finished with results
- **closed** → Task finalized (admin/developer/staff only)

### Step Enable/Disable

Workflow steps have an `is_enabled` flag:
- **Enabled**: Steps execute normally during workflow runs
- **Disabled**: Steps are skipped (marked as "skipped" in step_instances), but workflow continues to connected next steps

This allows temporarily disabling parts of a workflow without deleting them or breaking connections.

### Roles & Permissions

| Role | Workflow Access | Task Access | Portal Access |
|------|----------------|-------------|---------------|
| **Admin** | Full CRUD, all environments | All tasks, can reopen/close any | Full access |
| **Developer** | Create/edit workflows and forms | Own tasks + group tasks (closed hidden by default) | Full access |
| **Staff** | View workflows | Own tasks + group tasks (closed hidden by default), spawn based on group membership | Spawn workflows based on group membership |
| **User** | View published workflows | Own tasks only (closed hidden by default), spawn based on group membership | Spawn workflows based on group membership |

### Task Dashboard

- **Admin**: `/admin/tasks` — view all tasks, filter by status, complete/close
- **Developer/Staff**: `/tasks` — view own + group tasks, take ownership, complete
- **User**: `/my-tasks` — view assigned tasks, complete with results

## Submission Portal

The portal provides a user-friendly interface for discovering and running workflows:

- **Workflow Cards**: Displayed with icons, descriptions, and environment badges
- **Run Button**: One-click workflow execution
- **My Runs**: Track recently started workflows
- **Group-Based Access**: Staff/users can only run workflows their groups have permission to access

---

## Chat notifications

Task assignments, reminders, reassignments, escalations, and auto-decisions create in-app notifications and dispatch through configured external channels. Slack and Microsoft Teams webhooks receive these task events when routing includes them. See [Chat Notifications](../administration/chat-notifications.md).
