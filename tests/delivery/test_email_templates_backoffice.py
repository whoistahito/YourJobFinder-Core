"""Backoffice email template hooks and shared test-email builders."""
import datetime
import inspect
from types import SimpleNamespace
from unittest.mock import patch

import notifications
from html_render import create_job_card, get_html_template, get_welcome_message


def _job(**overrides):
    fields = {
        "title": "Senior Frontend Developer",
        "company": "Northwind Labs",
        "link": "https://jobs.example.com/northwind",
        "location": "Berlin, Germany",
        "date_posted": datetime.date(2026, 12, 30),
        "description": "Build things.",
    }
    fields.update(overrides)
    from domain.job_posting import JobPostingModel

    return JobPostingModel(**fields)


def test_default_unsubscribe_url_is_unchanged():
    card = create_job_card(_job(), index=1)
    default = get_html_template(card, "ada@x.dev", "Dev", "Berlin")
    explicit_none = get_html_template(
        card, "ada@x.dev", "Dev", "Berlin", unsubscribe_url=None
    )

    assert default == explicit_none
    assert (
        "unsubscribe/process?email=ada%40x.dev"
        "&amp;position=Dev"
        "&amp;location=Berlin"
    ) in default
    assert notifications.TEST_EMAIL_PLACEHOLDER_URL not in default


def test_unsubscribe_url_override_replaces_footer_link():
    out = get_html_template(
        create_job_card(_job(), index=1),
        "ada@x.dev",
        "Dev",
        "Berlin",
        unsubscribe_url=notifications.TEST_EMAIL_PLACEHOLDER_URL,
    )

    assert (
        'href="https://yourjobfinder.website/#test-email"' in out
    )
    assert "/unsubscribe/process" not in out


def test_preheader_escapes_position():
    out = get_html_template(
        create_job_card(_job(), index=1),
        "ada@x.dev",
        '<img src=x onerror="alert(1)">',
        "Berlin",
    )

    assert "<img src=x" not in out
    assert "&lt;img src=x" in out
    assert "onerror=&quot;alert(1)&quot;" in out


def test_get_welcome_message_signature_unchanged():
    params = list(inspect.signature(get_welcome_message).parameters)
    assert params == ["confirm_url"]


def test_welcome_subject_constant_used_by_production_welcome():
    user = SimpleNamespace(email="ada@x.dev", confirmation_token="tok123")
    with patch.object(notifications, "send_email") as mail:
        notifications.send_welcome_email(user)

    body, subject, to = mail.call_args.args
    assert subject == notifications.WELCOME_SUBJECT
    assert subject == "Confirm your email · Your Job Finder"
    assert to == "ada@x.dev"
    assert "https://api.yourjobfinder.website/confirm/tok123" in body
    assert mail.call_args.kwargs["sender"] == "welcome@yourjobfinder.website"


def test_send_test_welcome_uses_placeholder_url_and_test_subject():
    with patch.object(notifications, "send_email", return_value=True) as mail:
        result = notifications.send_test_welcome("tester@example.com")

    assert result is True
    body, subject, to = mail.call_args.args
    assert to == "tester@example.com"
    assert subject == "[TEST] Confirm your email · Your Job Finder"
    assert notifications.TEST_EMAIL_PLACEHOLDER_URL in body
    assert "/confirm/" not in body
    assert mail.call_args.kwargs["sender"] == "welcome@yourjobfinder.website"
    assert mail.call_args.kwargs["raise_on_error"] is True


def test_send_test_found_jobs_renders_three_fixed_sample_cards():
    with patch.object(notifications, "send_email", return_value=True) as mail:
        result = notifications.send_test_found_jobs("tester@example.com")

    assert result is True
    body, subject, to = mail.call_args.args
    assert to == "tester@example.com"
    assert subject == "[TEST] 3 new matches for Senior Backend Engineer"
    assert mail.call_args.kwargs["sender"] == "notification@yourjobfinder.website"
    assert mail.call_args.kwargs["raise_on_error"] is True

    for text in [
        "Northwind Labs",
        "Acme Robotics",
        "Contoso Logistics",
        "Senior Backend Engineer",
        "Backend Engineer (Python)",
        "Platform Engineer",
        "Berlin, Germany",
        "Remote",
        "Amsterdam, Netherlands",
        ">01</p>",
        ">02</p>",
        ">03</p>",
    ]:
        assert text in body
    assert body.count("https://example.com/") >= 3
    assert notifications.TEST_EMAIL_PLACEHOLDER_URL in body
    assert "/unsubscribe/process" not in body


def test_sample_jobs_are_three_fictional_postings_with_dates():
    jobs = notifications._sample_test_jobs()

    assert len(jobs) == 3
    assert [j.title for j in jobs] == [
        "Senior Backend Engineer",
        "Backend Engineer (Python)",
        "Platform Engineer",
    ]
    assert [j.company for j in jobs] == [
        "Northwind Labs",
        "Acme Robotics",
        "Contoso Logistics",
    ]
    assert [j.location for j in jobs] == [
        "Berlin, Germany",
        "Remote",
        "Amsterdam, Netherlands",
    ]
    assert all(j.link.startswith("https://example.com/") for j in jobs)
    assert all(isinstance(j.date_posted, datetime.date) for j in jobs)
    today = datetime.date.today()
    assert [j.date_posted for j in jobs] == [
        today - datetime.timedelta(days=1),
        today,
        today - datetime.timedelta(days=2),
    ]


def test_test_email_senders_never_touch_pipeline_or_user_db():
    with patch.object(notifications, "notify_jobs") as notify_jobs, \
         patch.object(notifications, "send_welcome_email") as welcome, \
         patch.object(notifications, "send_email", return_value=True):
        notifications.send_test_welcome("a@example.com")
        notifications.send_test_found_jobs("a@example.com")

    notify_jobs.assert_not_called()
    welcome.assert_not_called()
