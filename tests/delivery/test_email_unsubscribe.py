"""Email unsubscribe target + welcome raise_on_error propagation."""
import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import notifications
from domain.job_posting import JobPostingModel
from email_manager import EmailDeliveryError
from html_render import create_job_card, get_html_template
from infrastructure.app_factory import create_app
from db.database_service import UserManager
from extension import db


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
    return JobPostingModel(**fields)


def test_user_id_emits_sub_query_unsubscribe_link():
    out = get_html_template(
        create_job_card(_job(), index=1), "ada@x.dev", "Dev", "Berlin",
        user_id="u-1",
    )
    assert (
        'href="https://yourjobfinder.website/unsubscribe/process?sub=u-1"'
    ) in out
    assert "email=" not in out


def test_unsubscribe_url_override_wins_over_user_id_and_legacy():
    out = get_html_template(
        create_job_card(_job(), index=1), "ada@x.dev", "Dev", "Berlin",
        unsubscribe_url="https://yourjobfinder.website/#test-email",
        user_id="u-1",
    )
    assert 'href="https://yourjobfinder.website/#test-email"' in out
    assert "/unsubscribe/process" not in out


def test_legacy_triple_still_emitted_without_user_id_or_override():
    out = get_html_template(
        create_job_card(_job(), index=1), "ada@x.dev", "Dev", "Berlin",
    )
    assert (
        "unsubscribe/process?email=ada%40x.dev"
        "&amp;position=Dev"
        "&amp;location=Berlin"
    ) in out


def test_empty_user_id_falls_back_to_legacy_triple():
    out = get_html_template(
        create_job_card(_job(), index=1), "ada@x.dev", "Dev", "Berlin",
        user_id="",
    )
    assert "unsubscribe/process?email=ada%40x.dev" in out


def test_preheader_uses_search_profile_wording_not_alert():
    out = get_html_template(
        create_job_card(_job(), index=1), "ada@x.dev", "", "Berlin",
    )
    assert "your alert" not in out
    assert "your search profile" in out


def test_notify_jobs_passes_user_id_through_and_uses_search_profile_fallback():
    jobs = [_job()]
    with patch.object(notifications, "send_email") as mail:
        notifications.notify_jobs(jobs, "ada@x.dev", "Dev", "Berlin", user_id="u-1")
    body, subject, _to = mail.call_args.args
    assert "unsubscribe/process?sub=u-1" in body
    assert subject == "1 new match for Dev"

    with patch.object(notifications, "send_email") as mail:
        notifications.notify_jobs(jobs, "ada@x.dev", "", "Berlin", user_id="u-1")
    _body, subject, _to = mail.call_args.args
    assert subject == "1 new match for your search profile"


def test_notify_user_passes_user_id_to_notify_jobs_and_records_new_status():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
        user = UserManager().add_user("ada@x.dev", "Dev", "Berlin", "full-time")
        user.is_confirmed = True
        db.session.commit()
        user = UserManager().get_user(user.id)
        with patch.object(notifications, "find_jobs", return_value=[_job()]), \
                patch.object(notifications, "notify_jobs") as notify_jobs:
            notifications.notify_user(user)
        assert notify_jobs.call_count == 1
        assert notify_jobs.call_args.kwargs["user_id"] == user.id
        from infrastructure.job_match_repository import OrmMatchedJob
        match = OrmMatchedJob.query.one()
        assert match.status == "new"


def test_send_welcome_email_passes_raise_on_error_flag():
    user = SimpleNamespace(email="ada@x.dev", confirmation_token="tok")
    with patch.object(notifications, "send_email") as mail:
        notifications.send_welcome_email(user, raise_on_error=True)
    assert mail.call_args.kwargs["raise_on_error"] is True

    with patch.object(notifications, "send_email") as mail:
        notifications.send_welcome_email(user)
    assert mail.call_args.kwargs["raise_on_error"] is False


def test_send_welcome_email_propagates_errors_when_requested():
    user = SimpleNamespace(email="ada@x.dev", confirmation_token="tok")
    with patch.object(notifications, "send_email",
                      side_effect=EmailDeliveryError("bounced")):
        with pytest.raises(EmailDeliveryError):
            notifications.send_welcome_email(user, raise_on_error=True)
