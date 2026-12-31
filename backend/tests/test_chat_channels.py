"""Slack/Teams chat channel tests (Teams webhook + task notification routing)."""
import json

import pytest

from app.core.config import settings
from app.services.notification_channels import (
    DEFAULT_ROUTING,
    ChannelType,
    NotificationChannel,
    NotificationDispatcher,
    NotificationTarget,
    TeamsChannel,
)


class FakeResponse:
    def __init__(self, status_code=200, text="ok"):
        self.status_code = status_code
        self.text = text


class FakeAsyncClient:
    def __init__(self, response=None):
        self._response = response or FakeResponse(200, "ok")
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, *, content=None, headers=None, timeout=None):
        self.requests.append({"url": url, "content": content, "headers": headers, "timeout": timeout})
        return self._response


class FakeChannel(NotificationChannel):
    def __init__(self, ctype):
        self.type = ctype
        self.sent = []

    async def is_configured(self):
        return True

    async def send(self, target):
        self.sent.append(target)
        from app.services.notification_channels import DeliveryResult

        return [DeliveryResult(self.type.value, "<webhook>", True, "ok")]


def _set(name, value):
    saved = getattr(settings, name)
    object.__setattr__(settings, name, value)
    return saved


async def test_teams_channel_posts_message_card():
    client = FakeAsyncClient(FakeResponse(200, "1"))
    saved = _set("teams_webhook_url", "https://outlook.office.com/webhook/test")
    try:
        target = NotificationTarget(
            type="task_escalated",
            title="Task escalated: Review",
            message="Please act",
            entity_type="task",
            entity_id=12,
            context={"tenant_id": 3},
        )
        res = await TeamsChannel(client=client).send(target)
        assert res[0].ok
        assert res[0].channel == "teams"
        req = client.requests[0]
        assert req["url"] == "https://outlook.office.com/webhook/test"
        assert req["headers"]["Content-Type"] == "application/json"
        payload = json.loads(req["content"])
        assert payload["@type"] == "MessageCard"
        assert payload["summary"] == "Task escalated: Review"
        assert payload["title"] == "Task escalated: Review"
        assert payload["text"] == "Please act"
        facts = {f["name"]: f["value"] for f in payload["sections"][0]["facts"]}
        assert facts["Type"] == "task_escalated"
        assert facts["Entity"] == "task #12"
    finally:
        _set("teams_webhook_url", saved)


async def test_teams_channel_not_configured_and_http_error():
    saved = _set("teams_webhook_url", "")
    try:
        res = await TeamsChannel(client=FakeAsyncClient()).send(
            NotificationTarget(type="workflow_failed", title="Boom")
        )
        assert res[0].ok is False
        assert "not configured" in res[0].detail
    finally:
        _set("teams_webhook_url", saved)

    saved = _set("teams_webhook_url", "https://outlook.office.com/webhook/test")
    try:
        res = await TeamsChannel(client=FakeAsyncClient(FakeResponse(500, "boom"))).send(
            NotificationTarget(type="workflow_failed", title="Boom")
        )
        assert res[0].ok is False
        assert "500" in res[0].detail
    finally:
        _set("teams_webhook_url", saved)


def test_default_routing_includes_chat_channels_for_task_events():
    for event in ("task_assigned", "task_reminder", "task_escalated"):
        assert "slack" in DEFAULT_ROUTING[event]
        assert "teams" in DEFAULT_ROUTING[event]
    assert "teams" in DEFAULT_ROUTING["ola_breach"]
    assert "teams" in DEFAULT_ROUTING["workflow_failed"]


async def test_dispatcher_sends_task_event_to_slack_and_teams():
    d = NotificationDispatcher(routing={"task_reminder": ["slack", "teams"]})
    slack = FakeChannel(ChannelType.SLACK)
    teams = FakeChannel(ChannelType.TEAMS)
    d.register(slack)
    d.register(teams)
    results = await d.dispatch(
        NotificationTarget(type="task_reminder", title="Task reminder: X", message="soon")
    )
    assert set(results) == {"slack", "teams"}
    assert len(slack.sent) == 1
    assert len(teams.sent) == 1


async def test_notify_user_id_creates_in_app_and_dispatches_chat(db_session, monkeypatch):
    from app.models.auth import User
    from app.services import notification_service as ns

    user = User(
        username="chat_assignee",
        email="chat@x.com",
        password_hash="sha256:stub",
        role="user",
    )
    db_session.add(user)
    await db_session.flush()

    captured = {}

    async def fake_dispatch(target):
        captured["target"] = target
        return {"slack": [], "teams": []}

    monkeypatch.setattr(ns.notification_dispatcher, "dispatch", fake_dispatch)
    notification, results = await ns.notify_user_id(
        db_session,
        user.id,
        "task_assigned",
        "Task assigned: X",
        "You own this task",
        related_entity_type="task",
        related_entity_id=55,
        tenant_id=user.tenant_id,
    )
    assert notification.id is not None
    assert results == {"slack": [], "teams": []}
    target = captured["target"]
    assert target.type == "task_assigned"
    assert target.recipients == ["chat@x.com"]
    assert target.entity_id == 55
    await db_session.commit()


@pytest.mark.asyncio
async def test_escalation_notify_uses_chat_capable_helper(monkeypatch):
    from app.services import task_escalation_service as svc

    captured = {}

    async def fake_notify(db, user_id, type_, title, message, **kw):
        captured.update(user_id=user_id, type=type_, title=title, message=message, **kw)

    monkeypatch.setattr(svc, "notify_user_id", fake_notify)
    task = type("T", (), {"id": 9, "tenant_id": 2})()
    await svc._notify(None, task, 4, type="task_reminder", title="Reminder", message="soon")
    assert captured["user_id"] == 4
    assert captured["type"] == "task_reminder"
    assert captured["related_entity_id"] == 9
    assert captured["tenant_id"] == 2
