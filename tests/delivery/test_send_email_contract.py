"""send_email contract: fail-soft default + raise_on_error and CF v5.11 lists."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import email_manager
from email_manager import EmailDeliveryError, send_email


def _response(**overrides):
    fields = {
        "delivered": [],
        "queued": [],
        "permanent_bounces": [],
        "suppressed_recipients": [],
        "message_id": "msg_1",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _send_with(response=None, error=None, **kwargs):
    with patch.object(email_manager, "Cloudflare") as client_cls:
        send_mock = client_cls.return_value.email_sending.send
        if error is not None:
            send_mock.side_effect = error
        else:
            send_mock.return_value = response
        result = send_email(
            "<p>Hello</p>",
            "Subject",
            "to@example.com",
            **kwargs,
        )
        return result, send_mock, client_cls


def test_delivered_recipient_is_accepted():
    result, send_mock, _ = _send_with(
        _response(delivered=["to@example.com"])
    )

    assert result is True
    assert send_mock.call_count == 1


def test_queued_recipient_is_accepted_case_insensitive():
    result, _, _ = _send_with(
        _response(queued=["TO@Example.com"])
    )

    assert result is True


def test_permanent_bounce_is_not_accepted_fail_soft():
    result, _, _ = _send_with(
        _response(permanent_bounces=["to@example.com"])
    )

    assert result is False


def test_permanent_bounce_raises_when_requested():
    with pytest.raises(EmailDeliveryError):
        _send_with(
            _response(permanent_bounces=["to@example.com"]),
            raise_on_error=True,
        )


def test_suppressed_recipient_is_not_accepted_and_raises_when_requested():
    result, _, _ = _send_with(
        _response(suppressed_recipients=["to@example.com"])
    )
    assert result is False

    with pytest.raises(EmailDeliveryError):
        _send_with(
            _response(suppressed_recipients=["to@example.com"]),
            raise_on_error=True,
        )


def test_suppressed_wins_even_if_also_delivered():
    result, _, _ = _send_with(
        _response(
            delivered=["to@example.com"],
            suppressed_recipients=["to@example.com"],
        )
    )

    assert result is False


def test_recipient_missing_from_lists_is_not_accepted():
    result, _, _ = _send_with(
        _response(delivered=["someone-else@example.com"])
    )

    assert result is False


def test_exception_default_is_fail_soft():
    result, _, _ = _send_with(error=RuntimeError("smtp down"))

    assert result is False


def test_exception_reraises_when_requested():
    with pytest.raises(RuntimeError, match="smtp down"):
        _send_with(error=RuntimeError("smtp down"), raise_on_error=True)


def test_email_delivery_error_is_runtime_error():
    assert issubclass(EmailDeliveryError, RuntimeError)


def test_positional_arguments_and_sender_override_still_work(monkeypatch):
    monkeypatch.setenv("cloudflare_email_welcome_from", "welcome@x.test")
    monkeypatch.setenv("cloudflare_email_notification_from", "note@x.test")
    monkeypatch.setenv("cloudflare_email_token", "tok")
    monkeypatch.setenv("cloudflare_account_id", "acct")

    with patch.object(email_manager, "Cloudflare") as client_cls:
        client_cls.return_value.email_sending.send.return_value = _response(
            delivered=["to@example.com"]
        )
        assert send_email(
            "<p>Hi</p>", "Subj", "to@example.com", True, "custom@x.test"
        ) is True
        kwargs = client_cls.return_value.email_sending.send.call_args.kwargs
        assert kwargs["from_"] == "custom@x.test"
        assert kwargs["to"] == "to@example.com"
        assert kwargs["subject"] == "Subj"
        assert kwargs["html"] == "<p>Hi</p>"
        assert kwargs["text"] == "Hi"

        assert send_email(
            "<p>Hi</p>", "Subj", "to@example.com"
        ) is True
        kwargs = client_cls.return_value.email_sending.send.call_args.kwargs
        assert kwargs["from_"] == "welcome@x.test"


def test_non_html_body_sends_text_only(monkeypatch):
    monkeypatch.setenv("cloudflare_account_id", "acct")

    with patch.object(email_manager, "Cloudflare") as client_cls:
        client_cls.return_value.email_sending.send.return_value = _response(
            delivered=["to@example.com"]
        )
        assert send_email(
            "plain body", "Subj", "to@example.com", is_html=False
        ) is True
        kwargs = client_cls.return_value.email_sending.send.call_args.kwargs
        assert kwargs["html"] is None
        assert kwargs["text"] == "plain body"


def test_response_without_structured_lists_is_treated_as_accepted():
    result, _, _ = _send_with(SimpleNamespace(message_id="legacy"))

    assert result is True
