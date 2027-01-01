"""Email CC/BCC and multi-recipient support."""
from unittest.mock import patch

import pytest

from app.services import email_service
from app.services.email_service import _build_msg, send_email
from app.services.step_executors import EmailExecutor


class TestEmailServiceCcBcc:
    def test_build_msg_sets_cc_and_bcc_from_string_and_list(self):
        msg = _build_msg(
            "from@example.com",
            "to@example.com",
            "Subject",
            "Body",
            cc="cc1@example.com, cc2@example.com",
            bcc=["bcc1@example.com", " bcc2@example.com ", ""],
        )
        assert msg["To"] == "to@example.com"
        assert msg["Cc"] == "cc1@example.com, cc2@example.com"
        assert msg["Bcc"] == "bcc1@example.com, bcc2@example.com"

    def test_build_msg_omits_empty_cc_and_bcc_headers(self):
        msg = _build_msg("from@example.com", "to@example.com", "Subject", "Body")
        assert msg["Cc"] is None
        assert msg["Bcc"] is None

    def test_send_email_returns_normalized_cc_and_bcc(self, monkeypatch):
        captured = {}

        def fake_deliver(msg):
            captured["msg"] = msg
            return {"ok": True, "stage": None, "error": None}

        monkeypatch.setattr(email_service, "_smtp_deliver", fake_deliver)

        result = send_email(
            to="to@example.com",
            subject="Hi",
            body="Body",
            cc="cc@example.com; cc2@example.com",
            bcc=["bcc@example.com"],
        )

        assert result["sent"] is True
        assert result["to"] == "to@example.com"
        assert result["cc"] == ["cc@example.com", "cc2@example.com"]
        assert result["bcc"] == ["bcc@example.com"]
        assert captured["msg"]["Cc"] == "cc@example.com, cc2@example.com"
        assert captured["msg"]["Bcc"] == "bcc@example.com"


class TestEmailExecutorRecipients:
    @pytest.mark.asyncio
    async def test_multiple_to_cc_and_bcc_are_interpolated_and_split(self):
        with patch("app.services.email_service.send_email") as mock_send:
            mock_send.return_value = {
                "to": "a@example.com, b@example.com",
                "cc": ["ops@example.com", "pmo@example.com"],
                "bcc": ["audit@example.com"],
                "subject": "Project update",
                "sent": True,
                "executed_at": "2026-08-01T00:00:00",
            }
            result = await EmailExecutor().execute(
                {
                    "primary": "a@example.com",
                    "secondary": "b@example.com",
                    "cc": "ops@example.com, pmo@example.com",
                    "bcc": "audit@example.com",
                },
                {
                    "to": "$input.primary, $input.secondary",
                    "cc": "$input.cc",
                    "bcc": "$input.bcc",
                    "subject": "Project update",
                    "body": "Hello",
                },
            )

        assert result["sent"] is True
        kwargs = mock_send.call_args.kwargs
        assert kwargs["to"] == "a@example.com, b@example.com"
        assert kwargs["cc"] == ["ops@example.com", "pmo@example.com"]
        assert kwargs["bcc"] == ["audit@example.com"]

    @pytest.mark.asyncio
    async def test_list_recipients_and_blank_values_are_cleaned(self):
        with patch("app.services.email_service.send_email") as mock_send:
            mock_send.return_value = {
                "to": "a@example.com, b@example.com",
                "subject": "Hi",
                "sent": True,
                "executed_at": "2026-08-01T00:00:00",
            }
            await EmailExecutor().execute(
                {},
                {
                    "to": ["a@example.com", " ", "b@example.com"],
                    "cc": " , ",
                    "bcc": [None, "bcc@example.com"],
                    "subject": "Hi",
                    "body": "Hello",
                },
            )

        kwargs = mock_send.call_args.kwargs
        assert kwargs["to"] == "a@example.com, b@example.com"
        assert "cc" not in kwargs
        assert kwargs["bcc"] == ["bcc@example.com"]

    @pytest.mark.asyncio
    async def test_single_to_without_cc_bcc_keeps_old_call_shape(self):
        with patch("app.services.email_service.send_email") as mock_send:
            mock_send.return_value = {
                "to": "bob@example.com",
                "subject": "Hi Bob",
                "sent": True,
                "executed_at": "2026-08-01T00:00:00",
            }
            result = await EmailExecutor().execute(
                {"recipient": "bob@example.com", "name": "Bob"},
                {"to": "$input.recipient", "subject": "Hi $input.name", "body": "Hello!"},
            )

        assert result["to"] == "bob@example.com"
        kwargs = mock_send.call_args.kwargs
        assert kwargs == {
            "to": "bob@example.com",
            "subject": "Hi Bob",
            "body": "Hello!",
        }

    @pytest.mark.asyncio
    async def test_blank_to_is_rejected(self):
        with pytest.raises(ValueError, match="requires a 'to' recipient"):
            await EmailExecutor().execute({}, {"to": " , ", "subject": "Hi", "body": "Hello"})
