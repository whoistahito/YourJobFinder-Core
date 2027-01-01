"""Backoffice email tester: templates, validation, cooldown, DB safety."""
from unittest.mock import patch

import pytest

from backoffice import service as backoffice_service
from db.models import SentEmail, User
from extension import db
from infrastructure.job_match_repository import OrmMatchedJob
from tests.backoffice.utils import get_authed_csrf

WELCOME_SENDER = "welcome@yourjobfinder.website"
NOTIFICATION_SENDER = "notification@yourjobfinder.website"
PLACEHOLDER_URL = "https://yourjobfinder.website/#test-email"


def _send(client, token, **fields):
    data = {"csrf_token": token, **fields}
    return client.post("/backoffice/emails/send", data=data)


def _flash_text(response):
    return response.get_data(as_text=True)


def test_emails_page_renders_tester_form(authed_client):
    response = authed_client.get("/backoffice/emails")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'name="csrf_token"' in html
    assert 'name="email"' in html
    assert 'value="welcome"' in html
    assert 'value="found_jobs"' in html


def test_send_welcome_test_email(authed_client):
    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email", return_value=True) as mail:
        response = _send(
            authed_client,
            token,
            email="tester@example.com",
            template="welcome",
        )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/emails"
    assert mail.call_count == 1
    body, subject, receiver = mail.call_args.args
    assert receiver == "tester@example.com"
    assert subject == "[TEST] Confirm your email · Your Job Finder"
    assert mail.call_args.kwargs["is_html"] is True
    assert mail.call_args.kwargs["sender"] == WELCOME_SENDER
    assert mail.call_args.kwargs["raise_on_error"] is True
    assert PLACEHOLDER_URL in body
    assert "/confirm/" not in body

    followed = authed_client.get("/backoffice/emails")
    html = _flash_text(followed)
    assert "accepted for sending" in html
    assert "welcome" in html
    assert "tester@example.com" in html


def test_send_found_jobs_test_email(authed_client):
    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email", return_value=True) as mail:
        response = _send(
            authed_client,
            token,
            email="tester@example.com",
            template="found_jobs",
        )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/emails"
    assert mail.call_count == 1
    body, subject, receiver = mail.call_args.args
    assert receiver == "tester@example.com"
    assert subject == "[TEST] 3 new matches for Senior Backend Engineer"
    assert mail.call_args.kwargs["sender"] == NOTIFICATION_SENDER
    assert mail.call_args.kwargs["raise_on_error"] is True

    for text in [
        "Senior Backend Engineer",
        "Backend Engineer (Python)",
        "Platform Engineer",
        "Northwind Labs",
        "Acme Robotics",
        "Contoso Logistics",
        ">01</p>",
        ">02</p>",
        ">03</p>",
        'href="https://yourjobfinder.website/#test-email"',
    ]:
        assert text in body
    assert body.count("example.com") >= 3
    assert "/unsubscribe/process" not in body

    followed = authed_client.get("/backoffice/emails")
    html = _flash_text(followed)
    assert "accepted for sending" in html
    assert "found_jobs" in html
    assert "tester@example.com" in html


@pytest.mark.parametrize(
    "email",
    [
        "",
        "   ",
        "not-an-email",
        "a@b",
        "a@b.com\nBcc: evil@example.com",
        "a@b.com\r\nX-Injected: 1",
        "a@b.com,c@d.com",
        "a@b.com;c@d.com",
        "a b@c.com",
        "a@b.com\x00",
        "a" * 250 + "@example.com",
    ],
)
def test_invalid_recipient_is_not_sent(authed_client, email):
    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email") as mail:
        response = _send(
            authed_client,
            token,
            email=email,
            template="welcome",
        )

    assert response.status_code == 303
    assert response.headers["Location"] == "/backoffice/emails"
    mail.assert_not_called()
    followed = authed_client.get("/backoffice/emails")
    assert "Enter a valid email address" in _flash_text(followed)


@pytest.mark.parametrize("template", ["", "other", "WELCOME", "../base"])
def test_invalid_template_is_not_sent(authed_client, template):
    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email") as mail:
        response = _send(
            authed_client,
            token,
            email="tester@example.com",
            template=template,
        )

    assert response.status_code == 303
    mail.assert_not_called()
    followed = authed_client.get("/backoffice/emails")
    assert "Choose a valid email template" in _flash_text(followed)


def test_cooldown_blocks_immediate_second_send(authed_client):
    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email", return_value=True) as mail:
        first = _send(
            authed_client,
            token,
            email="first@example.com",
            template="welcome",
        )
        second = _send(
            authed_client,
            token,
            email="second@example.com",
            template="found_jobs",
        )

    assert first.status_code == 303
    assert second.status_code == 303
    assert mail.call_count == 1
    followed = authed_client.get("/backoffice/emails")
    assert "Please wait a moment" in _flash_text(followed)


def test_cooldown_uses_injected_monotonic_clock(authed_client, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(backoffice_service, "_monotonic", lambda: now[0])
    backoffice_service.reset_cooldown()
    token = get_authed_csrf(authed_client)

    with patch("notifications.send_email", return_value=True) as mail:
        assert _send(
            authed_client, token, email="a@example.com", template="welcome"
        ).status_code == 303
        now[0] += 1.0
        assert _send(
            authed_client, token, email="b@example.com", template="welcome"
        ).status_code == 303
        assert mail.call_count == 1

        now[0] += 2.5
        assert _send(
            authed_client, token, email="c@example.com", template="welcome"
        ).status_code == 303
        assert mail.call_count == 2


def test_send_exception_surfaces_generic_error_flash(authed_client):
    token = get_authed_csrf(authed_client)
    with patch(
        "notifications.send_email",
        side_effect=RuntimeError("secret smtp detail"),
    ) as mail:
        response = _send(
            authed_client,
            token,
            email="tester@example.com",
            template="welcome",
        )

    assert response.status_code == 303
    assert mail.call_count == 1
    followed = authed_client.get("/backoffice/emails")
    html = _flash_text(followed)
    assert "Could not send the test email" in html
    assert "secret smtp detail" not in html


def test_non_accepted_send_flashes_generic_error(authed_client):
    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email", return_value=False):
        response = _send(
            authed_client,
            token,
            email="tester@example.com",
            template="found_jobs",
        )

    assert response.status_code == 303
    followed = authed_client.get("/backoffice/emails")
    assert "Could not send the test email" in _flash_text(followed)


def test_successful_send_does_not_mutate_database(app, authed_client):
    with app.app_context():
        user = User(
            email="seed@example.com",
            position="Dev",
            location="Berlin",
            job_type="full-time",
            is_confirmed=True,
        )
        db.session.add(user)
        db.session.flush()
        db.session.add(
            SentEmail(
                email="seed@example.com",
                job_url="https://example.com/jobs/1",
                position="Dev",
                location="Berlin",
            )
        )
        db.session.add(
            OrmMatchedJob(
                user_id=user.id,
                title="Seed role",
                company="Seed Co",
                job_url="https://example.com/jobs/1",
            )
        )
        db.session.commit()
        before = (
            db.session.query(User).count(),
            db.session.query(SentEmail).count(),
            db.session.query(OrmMatchedJob).count(),
        )

    token = get_authed_csrf(authed_client)
    with patch("notifications.send_email", return_value=True):
        response = _send(
            authed_client,
            token,
            email="tester@example.com",
            template="found_jobs",
        )
    assert response.status_code == 303

    with app.app_context():
        after = (
            db.session.query(User).count(),
            db.session.query(SentEmail).count(),
            db.session.query(OrmMatchedJob).count(),
        )
    assert after == before == (1, 1, 1)
