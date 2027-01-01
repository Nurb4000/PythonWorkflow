# Scheduling & Triggers - Phase 4

## Overview
Phase 4 adds comprehensive scheduling and trigger capabilities to the workflow system, including cron-based scheduling, webhook triggers, and external API triggers.

## Features Implemented

### 1. Cron-Based Scheduling
- **5-part cron expressions**: `minute hour day month day_of_week`
- **Validation**: Server-side validation of cron expressions
- **Management**: Create, update, enable/disable, delete schedules
- **Testing**: Manual test trigger for schedules

### 2. Webhook Triggers
- **Endpoint**: `POST /api/webhook/{workflow_id}`
- **Authentication**: Required `X-Webhook-Secret` header. A workflow can have its own encrypted secret (set by an admin or rotated from Admin → Webhook Logs → Inbound); when set, the header must match that workflow secret. Otherwise it must match the shared `WEBHOOK_SECRET`. Fails closed: 401 when no secret is configured or the header is missing, 403 when it does not match.
- **Payload**: Any JSON payload is passed to the workflow as input data
- **Use Case**: External system notifications, event-driven workflows
- **Idempotency**: Send `X-Idempotency-Key` to replay the stored `run_id` for 15 minutes

### 3. External API Triggers
- **Endpoint**: `POST /api/trigger/{workflow_id}`
- **Authentication**: Required `X-Api-Key` header carrying a valid personal API token (401 when missing or invalid)
- **Input Data**: Custom JSON payload
- **Use Case**: Integration with other systems, programmatic triggers

### 4. Schedule Management
- **List**: View all schedules with status
- **Create**: Add new schedules with cron expressions
- **Update**: Modify cron expressions and enable/disable
- **Delete**: Remove schedules
- **Test**: Manually trigger a schedule to test configuration

## API Endpoints

### Webhooks
```
POST /api/webhook/{workflow_id}
Headers: X-Webhook-Secret: <secret>
Body: { "event": "...", "data": {...} }
```

### External API
```
POST /api/trigger/{workflow_id}
Headers: X-Api-Key: <token>
Body: { "input_data": {...} }
```

### Schedule Management
```
GET    /api/admin/schedules              - List all schedules
POST   /api/admin/schedules              - Create schedule
PUT    /api/admin/schedules/{id}         - Update schedule
DELETE /api/admin/schedules/{id}         - Delete schedule
POST   /api/admin/schedules/{id}/test    - Test trigger schedule
GET    /api/schedules/status             - Get active schedule status
```

## Cron Expression Examples

| Expression | Description |
|------------|-------------|
| `0 0 * * *` | Daily at midnight |
| `0 8 * * 1-5` | Weekdays at 8 AM |
| `*/15 * * * *` | Every 15 minutes |
| `0 0 * * 0` | Sundays at midnight |
| `30 9 1 * *` | 1st of every month at 9:30 AM |
| `0 */2 * * *` | Every 2 hours |

## Schedule Status

Schedules can be in two states:
- **Enabled**: Actively scheduled and will run automatically
- **Disabled**: Won't run until re-enabled

## Testing Workflows

### Test via Web UI
1. Navigate to Admin Dashboard
2. Click "+ New Schedule"
3. Enter workflow ID and cron expression
4. Click "Test" to trigger immediately

For inbound webhooks, open **Admin → Webhook Logs → Inbound** to copy the
workflow URL, edit a sample JSON payload, send a test request, or rotate the
shared signing secret.

### Test via API
```bash
# Test webhook
curl -X POST http://localhost:8000/api/webhook/1 \
  -H "Content-Type: application/json" \
  -H "X-Webhook-Secret: mysecret" \
  -d '{"test": true}'

# Test external API
curl -X POST http://localhost:8000/api/trigger/1 \
  -H "Content-Type: application/json" \
  -H "X-Api-Key: <personal-api-token>" \
  -d '{"input_data": {"manual": true}}'
```

## Security Considerations

1. **Webhook Authentication**: Set `WEBHOOK_SECRET` and send the same value in `X-Webhook-Secret`; requests fail closed when the secret is not configured
2. **API Key Authentication**: Use `X-Api-Key` with a personal API token for external triggers. Tokens need the `workflow_trigger` permission. When a token is created with one or more `workflow_ids`, it can trigger only those workflows; other workflows return 403. A token without `workflow_ids` can trigger any workflow the token owner can access in their tenants.
3. **Workflow Validation**: Only active workflows can be triggered
4. **Rate Limiting**: Inbound `/webhook/*` and `/api/trigger/*` calls are rate limited per source IP (120 requests per 60 seconds, in-process)

## Integration Examples

### GitHub Webhook
```json
{
  "event": "push",
  "repository": "user/repo",
  "ref": "refs/heads/main"
}
```

### Stripe Webhook
```json
{
  "event": "payment.success",
  "data": {
    "customer_id": "cus_123",
    "amount": 100.00
  }
}
```

### Custom Integration
```json
{
  "action": "create_user",
  "email": "user@example.com",
  "name": "John Doe"
}
```

## Next Steps

- [ ] Add rate limiting for webhook endpoints
- [ ] Implement webhook signature verification
- [ ] Add schedule execution history
- [ ] Create UI for visual cron expression builder
- [ ] Add email notifications for schedule failures
