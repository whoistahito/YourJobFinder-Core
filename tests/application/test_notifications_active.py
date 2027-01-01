"""Active-aware digest pipeline: inactive and unconfirmed users are skipped."""
from unittest.mock import patch

from db.database_service import UserManager
from db.models import SentEmail
from domain.job_posting import JobPostingModel
from extension import db
from infrastructure.app_factory import create_app
import notifications


def _app():
    app = create_app(db_uri="sqlite:///:memory:")
    with app.app_context():
        db.create_all()
    return app


def _user(app, email, *, confirmed=True, active=True):
    with app.app_context():
        user = UserManager().add_user(email, "Developer", "Berlin", "full-time", "DE")
        user.is_confirmed = confirmed
        user.is_active = active
        db.session.commit()
        return user.id


def _job(title="Python Dev", link="https://x/1", description=""):
    return JobPostingModel(
        title=title, company="Acme", link=link, location="Berlin",
        date_posted="2026-11-08", description=description,
    )


def test_batch_only_emails_confirmed_active_users():
    app = _app()
    _user(app, "ok@x.dev")
    _user(app, "paused@x.dev", active=False)
    _user(app, "pending@x.dev", confirmed=False)
    _user(app, "both@x.dev", confirmed=False, active=False)
    jobs = [_job()]

    with app.app_context(), \
            patch.object(notifications, "scrape_google", return_value=jobs), \
            patch.object(notifications, "scrape_linkedin", return_value=[]), \
            patch.object(notifications, "match") as matcher, \
            patch.object(notifications, "send_email") as mail:
        notifications.notify_all_confirmed_users()
        sent_rows = [(r.email, r.job_url) for r in SentEmail.query.all()]

    assert mail.call_count == 1
    assert mail.call_args.args[2] == "ok@x.dev"
    assert sent_rows == [("ok@x.dev", "https://x/1")]
    assert matcher.call_count == 0


def test_notify_user_direct_guard_skips_inactive_and_unconfirmed():
    app = _app()
    paused_id = _user(app, "paused@x.dev", active=False)
    pending_id = _user(app, "pending@x.dev", confirmed=False)

    with app.app_context(), \
            patch.object(notifications, "find_jobs") as find_jobs, \
            patch.object(notifications, "notify_jobs") as notify_jobs:
        um = UserManager()
        notifications.notify_user(um.get_user(paused_id))
        notifications.notify_user(um.get_user(pending_id))

        assert find_jobs.call_count == 0
        assert notify_jobs.call_count == 0
        assert SentEmail.query.count() == 0


def test_notify_user_direct_control_active_confirmed_proceeds():
    app = _app()
    uid = _user(app, "ok@x.dev")

    with app.app_context():
        user = UserManager().get_user(uid)
        with patch.object(notifications, "find_jobs", return_value=[_job()]) as find_jobs, \
                patch.object(notifications, "notify_jobs") as notify_jobs:
            notifications.notify_user(user)

            assert find_jobs.call_count == 1
            assert notify_jobs.call_count == 1
            rows = [(r.email, r.job_url) for r in SentEmail.query.all()]
            assert rows == [("ok@x.dev", "https://x/1")]
